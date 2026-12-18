"""
API de la sección Clientes (cartera + vigilancia marcaria).

Se arma con una fábrica (crear_router) para no importar app.py desde acá
(app.py es quien importa este módulo): app.py le pasa el login, la conexión
y los helpers del CRM que necesita.

Rutas:
  /api/clientes...            clientes y sus marcas
  /api/cartera/...            marcas sueltas, alertas de vigilancia, vencimientos,
                              ajustes, matrículas y "probar un nombre"
"""

import datetime as _dt
import re
from typing import List, Optional

import psycopg2.extras
from fastapi import BackgroundTasks, APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

import cartera
import conceptos_vigilancia
import formularios_api
import formularios_core
import ia_texto
import informes_api
import inpi_lead
import presupuestos
import similitud as sim
import vigilancia_core as vig
import juez_vigilancia as juez

RE_ACTA = re.compile(r"^\d{4,9}$")
DIAS_VENCEN = 180   # «Vencen»: marcas cuyo registro vence dentro de este plazo (tarjeta de Clientes → Marcas)


class ClienteNuevo(BaseModel):
    nombre: str
    cuit: Optional[str] = None
    email: Optional[str] = None
    telefono: Optional[str] = None
    contacto: Optional[str] = None
    notas: Optional[str] = None
    origen: Optional[str] = "cartera"
    vigilancia_contratada: Optional[bool] = False
    tipo_persona: Optional[str] = None
    dni: Optional[str] = None
    sexo: Optional[str] = None
    nacionalidad: Optional[str] = None
    domicilio: Optional[str] = None
    localidad: Optional[str] = None
    provincia: Optional[str] = None
    codigo_postal: Optional[str] = None
    domicilio_comercial: Optional[str] = None
    estado_civil: Optional[str] = None
    conyuge_nombre: Optional[str] = None
    conyuge_dni: Optional[str] = None
    firmante_nombre: Optional[str] = None
    firmante_cargo: Optional[str] = None
    condicion_fiscal: Optional[str] = None
    porcentaje_titularidad: Optional[str] = None  # % del titular 1 si la marca tiene varios titulares
    referido: Optional[str] = None


class ClienteCambios(BaseModel):
    nombre: Optional[str] = None
    cuit: Optional[str] = None
    email: Optional[str] = None
    telefono: Optional[str] = None
    contacto: Optional[str] = None
    notas: Optional[str] = None
    origen: Optional[str] = None
    vigilancia_contratada: Optional[bool] = None
    activo: Optional[bool] = None
    tipo_persona: Optional[str] = None
    dni: Optional[str] = None
    sexo: Optional[str] = None
    nacionalidad: Optional[str] = None
    domicilio: Optional[str] = None
    localidad: Optional[str] = None
    provincia: Optional[str] = None
    codigo_postal: Optional[str] = None
    domicilio_comercial: Optional[str] = None
    estado_civil: Optional[str] = None
    conyuge_nombre: Optional[str] = None
    conyuge_dni: Optional[str] = None
    firmante_nombre: Optional[str] = None
    firmante_cargo: Optional[str] = None
    condicion_fiscal: Optional[str] = None
    porcentaje_titularidad: Optional[str] = None  # % del titular 1 si la marca tiene varios titulares
    referido: Optional[str] = None


class ActaNueva(BaseModel):
    acta: str


class BuscarTitular(BaseModel):
    cuit: Optional[str] = ""
    titular: Optional[str] = ""


class MarcaCambios(BaseModel):
    grupo_marca: Optional[str] = None
    vigilar: Optional[bool] = None
    vigilar_todas_clases: Optional[bool] = None
    vigilancia_paga: Optional[bool] = None
    terminos_vigilancia: Optional[str] = None
    umbral_vigilancia: Optional[int] = None   # 40-100; null = usar el de Ajustes
    conceptos_vigilancia: Optional[str] = None  # traducciones/sinónimos (coma); corregidos a mano
    sensibilidad_vigilancia: Optional[str] = None  # identicas | similares | amplia (juez IA); vale para toda la marca
    notas: Optional[str] = None


class VigilanciaEnBloque(BaseModel):
    campo: str                      # vigilar | vigilancia_paga
    valor: bool
    actas: Optional[list] = None    # vacío = todas las marcas del cliente


class PagosVigilancia(BaseModel):
    anio: int
    actas: list
    pago: bool


class ImportarPagos(BaseModel):
    anio: int
    texto: str
    confirmar: bool = False


class NotaCliente(BaseModel):
    texto: str


class Mover(BaseModel):
    cliente_id: int


class UnirCliente(BaseModel):
    origen_id: int          # el cliente que se borra: todo lo suyo pasa al cliente de la URL
    forzar: bool = False    # seguir aunque los dos tengan CUIT distinto


class AlertaCambios(BaseModel):
    estado: Optional[str] = None
    nota: Optional[str] = None


class AjustesConfig(BaseModel):
    umbral: Optional[int] = None
    nivel_alta: Optional[int] = None
    nivel_media: Optional[int] = None
    meses_universo: Optional[int] = None


class ParClases(BaseModel):
    clase_a: int
    clase_b: int


class Palabra(BaseModel):
    palabra: str


class Probar(BaseModel):
    nombre: str
    clase: Optional[int] = None


class MatriculaNueva(BaseModel):
    matricula: str
    nombre: Optional[str] = None


class Asignar(BaseModel):
    actas: List[str]
    cliente_id: Optional[int] = None
    nuevo_cliente: Optional[ClienteNuevo] = None


class Descartar(BaseModel):
    actas: List[str]


def _solo_digitos(v) -> str:
    return re.sub(r"\D", "", v or "")


def _limpio(v, largo=300):
    v = (v or "").strip()
    if len(v) > largo:
        raise HTTPException(status_code=400, detail="Un campo de texto es demasiado largo")
    return v or None


def _validar_cuit(v) -> Optional[str]:
    d = _solo_digitos(v)
    if not d:
        return None
    if len(d) != 11:
        raise HTTPException(status_code=400, detail="El CUIT tiene que tener 11 dígitos")
    return d


def _validar_acta(a) -> str:
    a = _solo_digitos(a)
    if not RE_ACTA.match(a):
        raise HTTPException(status_code=400, detail=f"Número de acta inválido: {a or '(vacío)'}")
    return a


def crear_router(verificar_login, conexion, crm) -> APIRouter:
    """`crm` es un objeto con los helpers del CRM de app.py: asegurar_claves,
    clave_existente, actas_de_clave, aplicar_cambios_crm, usuarios."""
    router = APIRouter()

    def nueva_conexion():
        return conexion()

    def rcur(conn):
        return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    def _referidos(cur):
        """Nombres de referido ya usados (para autocompletar y filtrar), sin repetir por mayúsculas."""
        cur.execute("SELECT referido, COUNT(*) AS clientes FROM clientes WHERE COALESCE(referido, '') <> '' "
                    "GROUP BY referido ORDER BY lower(referido)")
        vistos, out = set(), []
        for f in cur.fetchall():
            if f["referido"].lower() not in vistos:
                vistos.add(f["referido"].lower()); out.append(f["referido"])
        return out

    # ── Todas las marcas de la cartera (vista plana) ──────────────────
    @router.get("/api/cartera/marcas")
    def listar_marcas_cartera(q: str = "", cliente_id: Optional[int] = None, estado: str = "",
                              clase: Optional[int] = None, con_oposicion: bool = False, sin_vigilar: bool = False,
                              alertas: bool = False, vence_dias: Optional[int] = None, referido: str = "", vigiladas: bool = False,
                              _: str = Depends(verificar_login)):
        cond, val = ["c.activo"], []
        if q.strip():
            like = f"%{q.strip()}%"
            cond.append("(cm.acta = %s OR cm.denominacion ILIKE %s OR cm.titular ILIKE %s OR c.nombre ILIKE %s OR cm.terminos_vigilancia ILIKE %s OR c.referido ILIKE %s)")
            val += [q.strip(), like, like, like, like, like]
        if referido == "__sin__":
            cond.append("COALESCE(c.referido, '') = ''")
        elif referido.strip():
            cond.append("lower(c.referido) = lower(%s)"); val.append(referido.strip())
        if cliente_id:
            cond.append("cm.cliente_id = %s"); val.append(cliente_id)
        if clase:
            cond.append("cm.clase = %s"); val.append(clase)
        if estado == "concedida":
            cond.append("cm.estado_tramite = 'Concedida'")
        elif estado == "denegada":
            cond.append("cm.estado_tramite = 'Denegada'")
        elif estado == "publicada":
            # Publicada en el boletín y todavía sin resolución (misma regla que la etiqueta del panel).
            cond.append("cm.consultado_en IS NOT NULL AND cm.fecha_publicacion IS NOT NULL "
                        "AND COALESCE(cm.estado_tramite,'') NOT IN ('Concedida','Denegada')")
        elif estado == "en_tramite":
            # En trámite = todavía no publicada ni resuelta.
            cond.append("cm.consultado_en IS NOT NULL AND cm.fecha_publicacion IS NULL "
                        "AND COALESCE(cm.estado_tramite,'') NOT IN ('Concedida','Denegada')")
        elif estado == "pendiente":
            cond.append("cm.consultado_en IS NULL")
        if con_oposicion:
            cond.append("cm.tuvo_oposicion AND COALESCE(cm.estado_tramite,'') NOT IN ('Concedida','Denegada')")
        if sin_vigilar:
            cond.append("NOT cm.vigilar")
        if vigiladas:
            cond.append("cm.vigilar")
        if alertas:
            cond.append("EXISTS (SELECT 1 FROM vigilancia_alertas a WHERE a.acta_cliente = cm.acta AND a.estado IN ('nueva','monitorear','oponer'))")
        if vence_dias:
            cond.append("cm.fecha_vencimiento_marca BETWEEN current_date AND current_date + %s")
            val.append(int(vence_dias))
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(
                    f"""
                    SELECT cm.acta, cm.cliente_id, c.nombre AS cliente_nombre, c.referido AS cliente_referido, cm.denominacion, cm.tipo, cm.clase, cm.fecha_publicacion, cm.grupo_marca,
                           cm.titular, cm.estado_tramite, cm.fecha_presentacion, cm.fecha_concesion,
                           cm.fecha_vencimiento_marca, cm.tuvo_oposicion, cm.agente, cm.matricula_agente,
                           cm.vigilar, cm.vigilar_todas_clases, cm.terminos_vigilancia, cm.umbral_vigilancia, cm.consultado_en,
                           cm.ultimo_movimiento, cm.ultimo_movimiento_fecha, cm.ubicacion_actual, cm.ubicacion_fecha,
                           {cartera.SQL_BOLETIN_PUBLICACION} AS boletin_publicacion,
                           EXISTS (SELECT 1 FROM analisis_marca am WHERE am.acta = cm.acta AND am.logo IS NOT NULL) AS tiene_logo,
                           (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.acta_cliente = cm.acta
                              AND a.estado IN ('nueva','monitorear','oponer')) AS alertas_abiertas
                    FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id
                    WHERE {' AND '.join(cond)}
                    ORDER BY lower(COALESCE(cm.denominacion, '')), cm.acta
                    LIMIT 3000
                    """,
                    val,
                )
                marcas = cur.fetchall()
                return {"marcas": marcas, "referidos": _referidos(cur)}

    # ── Resumen (chips de arriba) ─────────────────────────────────────
    @router.get("/api/cartera/resumen")
    def resumen(_: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(
                    """
                    SELECT
                      (SELECT COUNT(*) FROM clientes WHERE activo) AS clientes,
                      (SELECT COUNT(*) FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id WHERE c.activo) AS marcas,
                      (SELECT COUNT(*) FROM clientes WHERE activo AND vigilancia_contratada) AS con_vigilancia,
                      (SELECT COUNT(*) FROM vigilancia_alertas WHERE estado IN ('nueva','monitorear','oponer')) AS alertas_abiertas,
                      (SELECT COUNT(*) FROM vigilancia_alertas a LEFT JOIN clientes c ON c.id = a.cliente_id
                        WHERE a.estado = 'nueva' AND a.tipo = 'similitud' AND a.nivel = 'alta') AS alertas_altas_nuevas,
                      (SELECT COUNT(*) FROM vigilancia_alertas a JOIN clientes c ON c.id = a.cliente_id
                        WHERE a.estado IN ('nueva','monitorear','oponer') AND NOT c.vigilancia_contratada) AS alertas_sin_contratar,
                      (SELECT COUNT(*) FROM vigilancia_alertas WHERE estado = 'nueva' AND tipo = 'otro_agente') AS otro_agente_nuevas,
                      (SELECT COUNT(*) FROM cartera_marcas WHERE consultado_en IS NULL) AS sin_consultar,
                      (SELECT COUNT(*) FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id
                        WHERE c.activo AND cm.estado_tramite = 'Concedida') AS marcas_concedidas,
                      (SELECT COUNT(*) FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id
                        WHERE c.activo AND cm.fecha_vencimiento_marca BETWEEN current_date AND current_date + %s) AS marcas_vencen,
                      (SELECT COUNT(*) FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id
                        WHERE c.activo AND cm.vigilar) AS marcas_vigiladas
                    """,
                    (DIAS_VENCEN,)
                )
                fila = cur.fetchone()
                cur.execute("SELECT COUNT(DISTINCT acta) AS n FROM vigilancia_comparadas")
                fila["comparadas"] = cur.fetchone()["n"]
                cur.execute("SELECT max(comparada_en) AS ult FROM vigilancia_comparadas")
                fila["ultima_vigilancia"] = cur.fetchone()["ult"]
                cur.execute("SELECT COUNT(*) AS n FROM cartera_matriculas")
                fila["matriculas"] = cur.fetchone()["n"]
        return fila

    # ── Clientes ──────────────────────────────────────────────────────
    @router.get("/api/clientes")
    def listar_clientes(q: str = "", activos: bool = True, referido: str = "", con_trabajo: bool = False,
                        _: str = Depends(verificar_login)):
        cond, val = [], []
        if con_trabajo:   # solo los que tienen algún trabajo en curso en Seguimientos (27/11/2026)
            cond.append("EXISTS (SELECT 1 FROM trabajos t WHERE t.cliente_id = c.id AND t.estado = 'activo')")
        if activos:
            cond.append("c.activo")
        if q.strip():
            cond.append("(c.nombre ILIKE %s OR c.cuit ILIKE %s OR c.email ILIKE %s OR EXISTS ("
                        "SELECT 1 FROM cartera_marcas m WHERE m.cliente_id = c.id AND (m.acta = %s OR m.denominacion ILIKE %s)))")
            like = f"%{q.strip()}%"
            val += [like, like, like, q.strip(), like]
        if q.strip():
            cond[-1] = cond[-1][:-1] + " OR c.referido ILIKE %s)"
            val.append(like)
        if referido == "__sin__":
            cond.append("COALESCE(c.referido, '') = ''")
        elif referido.strip():
            cond.append("lower(c.referido) = lower(%s)"); val.append(referido.strip())
        donde = ("WHERE " + " AND ".join(cond)) if cond else ""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(
                    f"""
                    SELECT c.*,
                      (SELECT COUNT(*) FROM cartera_marcas m WHERE m.cliente_id = c.id) AS marcas,
                      (SELECT COUNT(*) FROM cartera_marcas m WHERE m.cliente_id = c.id AND m.vigilar) AS marcas_vigiladas,
                      (SELECT COUNT(*) FROM cartera_marcas m WHERE m.cliente_id = c.id AND m.vigilancia_paga) AS marcas_pagas,
                      (SELECT COUNT(*) FROM cartera_marcas m WHERE m.cliente_id = c.id AND m.tuvo_oposicion
                          AND COALESCE(m.estado_tramite,'') NOT IN ('Concedida','Denegada')) AS con_oposicion,
                      (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.cliente_id = c.id
                          AND a.estado IN ('nueva','monitorear','oponer')) AS alertas_abiertas,
                      (SELECT COUNT(*) FROM cartera_marcas m WHERE m.cliente_id = c.id AND m.consultado_en IS NULL) AS sin_consultar,
                      (SELECT min(m.fecha_vencimiento_marca) FROM cartera_marcas m
                          WHERE m.cliente_id = c.id AND m.fecha_vencimiento_marca >= current_date) AS proximo_vencimiento,
                      (SELECT COALESCE(json_agg(json_build_object('s', x.servicio, 'n', x.n) ORDER BY x.n DESC), '[]'::json)
                         FROM (SELECT servicio, COUNT(*) AS n FROM trabajos t WHERE t.cliente_id = c.id AND t.estado = 'activo'
                               GROUP BY servicio) x) AS trabajos_activos
                    FROM clientes c {donde}
                    ORDER BY c.activo DESC, lower(c.nombre)
                    LIMIT 2000
                    """,
                    val,
                )
                clientes = cur.fetchall()
                return {"clientes": clientes, "origenes": cartera.ORIGENES_CLIENTE, "referidos": _referidos(cur),
                        "servicios": _servicios_trabajo()}

    # ── Trabajos de Seguimientos vistos desde Clientes (27/11/2026) ──────────────────────────────────────
    def _servicios_trabajo():
        import trabajos_core as tc
        return {s["id"]: {"nombre": s["nombre"], "corto": s.get("corto") or s["nombre"], "color": s["color"]}
                for s in tc.servicios_publicos()}

    # ── Historial del cliente (27/11/2026): sus notas (con @menciones), las notas de sus trabajos y los movimientos
    # del INPI de sus marcas, todo en una sola línea de tiempo. ──────────────────────────────────────────────────
    def _historial(cur, cliente_id, novedades):
        items = []
        try:
            cur.execute("SAVEPOINT hist")
            cur.execute("SELECT id, texto, usuario, creado_en FROM clientes_notas WHERE cliente_id = %s "
                        "ORDER BY creado_en DESC LIMIT 200", (cliente_id,))
            items += [{"tipo": "nota", "id": f["id"], "texto": f["texto"], "usuario": f["usuario"], "fecha": f["creado_en"]}
                      for f in cur.fetchall()]
            cur.execute("""SELECT b.id, b.texto, b.usuario, b.fecha, b.creado_en, t.id AS trabajo_id, t.marca, t.servicio
                           FROM trabajos_bitacora b JOIN trabajos t ON t.id = b.trabajo_id
                           WHERE t.cliente_id = %s ORDER BY b.creado_en DESC LIMIT 200""", (cliente_id,))
            import trabajos_core as tc
            items += [{"tipo": "trabajo", "id": f["id"], "texto": f["texto"], "usuario": f["usuario"],
                       "fecha": f["creado_en"] or f["fecha"], "trabajo_id": f["trabajo_id"], "marca": f["marca"],
                       "servicio": (tc.POR_ID.get(f["servicio"]) or {}).get("nombre", f["servicio"])} for f in cur.fetchall()]
            cur.execute("RELEASE SAVEPOINT hist")
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT hist")
            print(f"[clientes] historial: {e}")
        items += [{"tipo": "inpi", "id": n["id"], "texto": n["texto"], "acta": n["acta"], "fecha": n["detectado_en"]}
                  for n in novedades]
        items.sort(key=lambda x: str(x.get("fecha") or ""), reverse=True)
        return items[:300]

    @router.post("/api/clientes/{cliente_id}/notas")
    def nota_cliente(cliente_id: int, body: NotaCliente, usuario: str = Depends(verificar_login)):
        import trabajos_core as tc
        import re as _re
        # sin caracteres de control (el NUL de un texto pegado de un PDF daba error 500) y hasta 50.000 caracteres
        texto = _re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", body.texto or "").strip()[:50000]
        if not texto:
            raise HTTPException(status_code=400, detail="La nota está vacía")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT 1 FROM clientes WHERE id = %s", (cliente_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                cur.execute("INSERT INTO clientes_notas (cliente_id, texto, usuario) VALUES (%s, %s, %s) RETURNING id",
                            (cliente_id, texto, usuario))
                nid = cur.fetchone()["id"]
                cur.execute("SELECT usuario FROM usuarios_panel WHERE activo")
                para = tc.menciones_en(texto, [r["usuario"] for r in cur.fetchall()], autor=usuario)
                for u in para:
                    cur.execute("INSERT INTO trabajos_menciones (cliente_nota_id, cliente_id, para, de) VALUES (%s, %s, %s, %s)",
                                (nid, cliente_id, u, usuario))
            conn.commit()
        return {"ok": True, "id": nid, "mencionados": para}

    @router.delete("/api/clientes/{cliente_id}/notas/{nid}")
    def borrar_nota_cliente(cliente_id: int, nid: int, _: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("DELETE FROM clientes_notas WHERE id = %s AND cliente_id = %s", (nid, cliente_id))
                ok = cur.rowcount > 0
            conn.commit()
        return {"ok": ok}

    def _plazos_trabajos(trabajos, hoy, nombres=None):
        """Vencimientos de los trabajos abiertos de Seguimientos, con la misma forma que los plazos de la cartera,
        para mostrarlos juntos (ficha del cliente y Clientes → Vencimientos). 27/11/2026."""
        out = []
        for t in trabajos:
            a = t.get("alerta") or {}
            v = t.get("vencimiento")
            if t.get("estado") != "activo" or not v or a.get("nivel") in ("cumplido", "cerrado", "ninguno"):
                continue
            v = cartera._a_fecha(v)
            if not v:
                continue
            dias = (v - hoy).days
            out.append({"acta": t.get("acta"), "marca": t.get("marca"), "clase": None,
                        "cliente_id": t.get("cliente_id"), "cliente": (nombres or {}).get(t.get("cliente_id")),
                        "tipo": "trabajo", "trabajo_id": t["id"],
                        "titulo": f"{t.get('servicio_nombre')}: vence el plazo",
                        "detalle": f"Trabajo en Seguimientos · {t.get('etapa_nombre') or ''}".strip(" ·"),
                        "fecha": v, "dias": dias, "urgencia": cartera.urgencia(dias)})
        return out

    def _trabajos_de(cur, cliente_id=None, actas=None, activos_todos=False):
        """Los trabajos de Seguimientos de un cliente (o de unas actas), con etapa y vencimiento calculados.
        Primero los activos; nunca frena la ficha."""
        import trabajos_core as tc
        try:
            cur.execute("SAVEPOINT trab")
            if activos_todos:
                cur.execute("SELECT t.* FROM trabajos t JOIN clientes c ON c.id = t.cliente_id "
                            "WHERE t.estado = 'activo' AND c.activo")
            elif actas:
                cur.execute("SELECT * FROM trabajos WHERE acta = ANY(%s) OR actas_extra && %s::text[] "
                            "ORDER BY (estado = 'activo') DESC, contratacion DESC NULLS LAST, id DESC", (list(actas), list(actas)))
            else:
                cur.execute("SELECT * FROM trabajos WHERE cliente_id = %s "
                            "ORDER BY (estado = 'activo') DESC, contratacion DESC NULLS LAST, id DESC", (cliente_id,))
            filas = [tc.completar(dict(f)) for f in cur.fetchall()]
            cur.execute("RELEASE SAVEPOINT trab")
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT trab")
            print(f"[clientes] trabajos: {e}")
            return []
        campos = ("id", "cliente_id", "marca", "servicio", "servicio_nombre", "estado", "etapa", "etapas_total", "etapa_nombre",
                  "proxima_etapa", "alerta", "vencimiento", "acta", "actas_extra", "contratacion", "notificacion", "sin_cargo")
        return [{k: f.get(k) for k in campos} for f in filas]

    def _campos_cliente(body, parcial=False):
        enviados = body.model_fields_set if parcial else None
        out = {}

        def hay(k):
            return (k in enviados) if parcial else True

        if hay("nombre"):
            nombre = _limpio(body.nombre, 200)
            if not nombre:
                raise HTTPException(status_code=400, detail="El cliente necesita un nombre")
            out["nombre"] = nombre
        if hay("cuit"):
            out["cuit"] = _validar_cuit(body.cuit)
        if hay("email"):
            email = _limpio(body.email, 200)
            if email and "@" not in email:
                raise HTTPException(status_code=400, detail="El email no parece válido")
            out["email"] = email
        for k, largo in (("telefono", 60), ("contacto", 200), ("notas", 4000), ("referido", 120)) + tuple(
                (c, 300) for c in formularios_core.COLUMNAS_CLIENTE_NUEVAS if c != "tipo_persona"):
            # solo las columnas que se editan a mano (cotitulares viene únicamente del formulario)
            if k in type(body).model_fields and hay(k):
                out[k] = _limpio(getattr(body, k), largo)
        if hay("tipo_persona"):
            tp = (body.tipo_persona or "").strip() or None
            if tp and tp not in formularios_core.TIPO_LEGIBLE:
                raise HTTPException(status_code=400, detail="Tipo de persona inválido")
            out["tipo_persona"] = tp
        if hay("origen") and body.origen is not None:
            if body.origen not in cartera.ORIGENES_CLIENTE:
                raise HTTPException(status_code=400, detail=f"Origen desconocido: {body.origen}")
            out["origen"] = body.origen
        # vigilancia_contratada ya no se edita a mano (27/11/2026): sale de las marcas con vigilancia paga
        # (solapa Vigilancia de la ficha; cartera.sincronizar_contratada).
        if hay("activo") and getattr(body, "activo", None) is not None:
            out["activo"] = bool(body.activo)
        return out

    def _insertar_cliente(cur, campos, usuario):
        if campos.get("cuit"):
            cur.execute("SELECT id, nombre FROM clientes WHERE cuit = %s AND activo LIMIT 1", (campos["cuit"],))
            ya = cur.fetchone()
            if ya:
                raise HTTPException(status_code=409, detail=f"Ya hay un cliente con ese CUIT: {ya['nombre']}")
        cols = list(campos.keys())
        if campos.get("vigilancia_contratada"):
            cols.append("vigilancia_desde")
            campos = {**campos, "vigilancia_desde": cartera.hoy_ar()}
        cur.execute(
            f"INSERT INTO clientes ({', '.join(cols)}, alta_por, modificado_por) "
            f"VALUES ({', '.join(['%s'] * len(cols))}, %s, %s) RETURNING *",
            [campos[c] for c in cols] + [usuario, usuario],
        )
        return cur.fetchone()

    @router.post("/api/clientes")
    def crear_cliente(body: ClienteNuevo, usuario: str = Depends(verificar_login)):
        campos = _campos_cliente(body)
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                fila = _insertar_cliente(cur, campos, usuario)
            conn.commit()
        return {"ok": True, "cliente": fila}

    @router.post("/api/clientes/desde-lead")
    def cliente_desde_lead(clave: str = Query(...), usuario: str = Depends(verificar_login)):
        """Convierte un lead del CRM en cliente: copia sus marcas (las que son
        leads: no las que ya venían con agente) a la cartera y pasa la etapa
        del CRM a "cliente"."""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                crm.asegurar_claves(cur)
                conn.commit()
                real = crm.clave_existente(cur, clave)
                cur.execute("SELECT * FROM clientes WHERE clave_crm = %s", (real,))
                ya = cur.fetchone()
                if ya:
                    _pasar_informes_del_lead(cur, real, ya["id"])
                    conn.commit()
                    return {"ok": True, "cliente": ya, "ya_existia": True, "marcas_sumadas": 0}
                actas = crm.actas_de_clave(cur, real)
                cur.execute(
                    "SELECT * FROM marcas WHERE acta = ANY(%s) AND es_lead IS NOT FALSE "
                    "ORDER BY fecha_presentacion DESC NULLS LAST",
                    (actas,),
                )
                marcas = cur.fetchall()
                if not marcas:
                    raise HTTPException(status_code=400, detail="Ese titular no tiene marcas propias para pasar a la cartera")
                cur.execute("SELECT telefono FROM crm_leads WHERE clave = %s", (real,))
                crm_fila = cur.fetchone() or {}
                nombres = [m["titular"] for m in marcas if (m.get("titular") or "").strip()]
                nombre = max(set(nombres), key=nombres.count) if nombres else real
                cuit = next((_solo_digitos(m["cuit"]) for m in marcas if len(_solo_digitos(m.get("cuit"))) == 11), None)
                email = next((m["email"] for m in marcas if m.get("email")), None) or \
                        next((m["email_apoderado"] for m in marcas if m.get("email_apoderado")), None)
                cliente = None
                if cuit:
                    cur.execute("SELECT * FROM clientes WHERE cuit = %s AND activo ORDER BY id LIMIT 1", (cuit,))
                    cliente = cur.fetchone()
                if cliente:
                    cur.execute(
                        "UPDATE clientes SET clave_crm = COALESCE(clave_crm, %s), convertido_en = COALESCE(convertido_en, now()), "
                        "modificado_en = now(), modificado_por = %s WHERE id = %s RETURNING *",
                        (real, usuario, cliente["id"]),
                    )
                    cliente = cur.fetchone()
                else:
                    cur.execute(
                        "INSERT INTO clientes (nombre, cuit, email, telefono, origen, clave_crm, convertido_en, alta_por, modificado_por) "
                        "VALUES (%s, %s, %s, %s, 'sistema', %s, now(), %s, %s) RETURNING *",
                        (nombre.strip(), cuit, email, crm_fila.get("telefono"), real, usuario, usuario),
                    )
                    cliente = cur.fetchone()
                sumadas = 0
                for m in marcas:
                    if cartera.alta_marca_desde_fila(cur, cliente["id"], m, usuario, "lead"):
                        sumadas += 1
                _pasar_informes_del_lead(cur, real, cliente["id"])
                crm.aplicar_cambios_crm(cur, real, {"etapa": "cliente"}, usuario, "se convirtió en cliente")
            conn.commit()
        return {"ok": True, "cliente": cliente, "ya_existia": False, "marcas_sumadas": sumadas}

    @router.get("/api/clientes/{cliente_id}")
    def ficha_cliente(cliente_id: int, _: str = Depends(verificar_login)):
        hoy = cartera.hoy_ar()
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT * FROM clientes WHERE id = %s", (cliente_id,))
                cliente = cur.fetchone()
                if not cliente:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                try:   # 11/12/2026: los informes que se le hicieron como lead pasan solos a su ficha
                    cur.execute("SAVEPOINT adoptar")
                    if cartera.adoptar_informes(cur, cliente_id):
                        conn.commit()
                    else:
                        cur.execute("RELEASE SAVEPOINT adoptar")
                except Exception as e:
                    cur.execute("ROLLBACK TO SAVEPOINT adoptar")
                    print(f"[clientes] informes del lead: {e}")
                cur.execute(
                    "SELECT cm.*, (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.acta_cliente = cm.acta "
                    "AND a.estado IN ('nueva','monitorear','oponer')) AS alertas_abiertas, "
                    "EXISTS (SELECT 1 FROM analisis_marca am WHERE am.acta = cm.acta AND am.logo IS NOT NULL) AS tiene_logo "
                    "FROM cartera_marcas cm WHERE cm.cliente_id = %s "
                    "ORDER BY cm.fecha_presentacion DESC NULLS LAST, cm.acta DESC",
                    (cliente_id,),
                )
                marcas = cur.fetchall()
                for m in marcas:   # número de boletín de la publicación (30/11/2026)
                    m["boletin_publicacion"] = cartera.boletin_publicacion(m.get("grilla_claves"))
                cur.execute(
                    "SELECT id, acta, tipo, texto, detectado_en FROM cartera_novedades WHERE cliente_id = %s "
                    "ORDER BY detectado_en DESC LIMIT 60",
                    (cliente_id,),
                )
                novedades = cur.fetchall()
                alertas = _alertas(cur, {"cliente_id": cliente_id}, limite=200)
                referidos = _referidos(cur)
                formularios = formularios_api.formularios_de_cliente(cur, cliente_id)
                try:   # 03/12/2026: otros clientes que parecen el mismo (para unirlos)
                    cur.execute("SAVEPOINT dups")
                    duplicados = cartera.posibles_duplicados(cur, cliente_id)
                    cur.execute("RELEASE SAVEPOINT dups")
                except Exception as e:
                    cur.execute("ROLLBACK TO SAVEPOINT dups")
                    print(f"[clientes] duplicados: {e}")
                    duplicados = []
                cur.execute("SELECT id, datos, generado_por, generado_en FROM poderes_generados WHERE cliente_id = %s "
                            "ORDER BY generado_en DESC LIMIT 20", (cliente_id,))
                poderes_cli = cur.fetchall()
                informes = informes_api.listar_informes(cur, cliente_id)
        plazos = []
        for m in marcas:
            m["cliente_nombre"] = cliente["nombre"]
            plazos += cartera.plazos_marca_cartera(m, hoy)
        plazos += [p for p in (cartera.plazo_oposicion_alerta(a, hoy) for a in alertas
                               if a["estado"] in cartera.ESTADOS_ALERTA_ABIERTOS and a["tipo"] == "similitud") if p]
        plazos.sort(key=lambda p: p["fecha"])
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                trabajos = _trabajos_de(cur, cliente_id=cliente_id)
                historial = _historial(cur, cliente_id, novedades)
                cur.execute("SELECT usuario FROM usuarios_panel WHERE activo ORDER BY usuario")
                usuarios = [r["usuario"] for r in cur.fetchall()]
        plazos = sorted(plazos + _plazos_trabajos(trabajos, hoy, {cliente_id: cliente["nombre"]}), key=lambda p: p["fecha"])
        return {"cliente": cliente, "marcas": marcas, "novedades": novedades, "alertas": alertas,
                "trabajos": trabajos, "servicios_trabajo": _servicios_trabajo(), "historial": historial, "usuarios": usuarios,
                "plazos": plazos, "formularios": formularios, "duplicados": duplicados, "poderes": poderes_cli, "informes": informes, "tipos_persona": formularios_core.TIPO_LEGIBLE,
                "origenes": cartera.ORIGENES_CLIENTE, "estados_alerta": cartera.ESTADOS_ALERTA, "referidos": referidos}

    @router.post("/api/clientes/{cliente_id}/unir")
    def unir_cliente(cliente_id: int, body: UnirCliente, usuario: str = Depends(verificar_login)):
        """Trae a este cliente todo lo de otro cliente (que es la misma persona) y borra el otro."""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                try:
                    res = cartera.unir_clientes(cur, body.origen_id, cliente_id, forzar=body.forzar,
                                                usuario=usuario)
                except cartera.UnionError as e:
                    raise HTTPException(status_code=409, detail=str(e))
            conn.commit()
        return {"ok": True, "marcas": res["movidas"].get("cartera_marcas", 0)}

    @router.put("/api/clientes/{cliente_id}")
    def actualizar_cliente(cliente_id: int, body: ClienteCambios, usuario: str = Depends(verificar_login)):
        campos = _campos_cliente(body, parcial=True)
        if not campos:
            raise HTTPException(status_code=400, detail="No hay cambios para guardar")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT * FROM clientes WHERE id = %s FOR UPDATE", (cliente_id,))
                actual = cur.fetchone()
                if not actual:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                if campos.get("cuit") and campos["cuit"] != actual["cuit"]:
                    cur.execute("SELECT nombre FROM clientes WHERE cuit = %s AND activo AND id <> %s LIMIT 1",
                                (campos["cuit"], cliente_id))
                    otro = cur.fetchone()
                    if otro:
                        raise HTTPException(status_code=409, detail=f"Ya hay un cliente con ese CUIT: {otro['nombre']}")
                if campos.get("vigilancia_contratada") and not actual["vigilancia_contratada"]:
                    campos["vigilancia_desde"] = cartera.hoy_ar()
                sets = [f"{k} = %s" for k in campos] + ["modificado_en = now()", "modificado_por = %s"]
                cur.execute(f"UPDATE clientes SET {', '.join(sets)} WHERE id = %s RETURNING *",
                            list(campos.values()) + [usuario, cliente_id])
                fila = cur.fetchone()
            conn.commit()
        return {"ok": True, "cliente": fila}

    @router.delete("/api/clientes/{cliente_id}")
    def borrar_cliente(cliente_id: int, _: str = Depends(verificar_login)):
        """Borra el cliente y sus marcas de la cartera (las alertas quedan en
        el historial, sin cliente)."""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("DELETE FROM clientes WHERE id = %s RETURNING id", (cliente_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                cur.execute("UPDATE vigilancia_alertas SET estado = 'descartada', nota = COALESCE(nota, 'cliente borrado') "
                            "WHERE cliente_id = %s AND estado IN ('nueva','monitorear','oponer')", (cliente_id,))
            conn.commit()
        return {"ok": True}

    # ── Marcas de un cliente ──────────────────────────────────────────
    @router.post("/api/clientes/{cliente_id}/marcas")
    def sumar_marca(cliente_id: int, body: ActaNueva, usuario: str = Depends(verificar_login)):
        """Suma un acta a la cartera del cliente consultando INPI. Si INPI
        bloquea o falla, la marca se guarda igual como pendiente y el
        seguimiento automático la completa. Si el acta no existe, no guarda."""
        acta = _validar_acta(body.acta)
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT id FROM clientes WHERE id = %s", (cliente_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                cur.execute("SELECT cm.cliente_id, c.nombre FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id "
                            "WHERE cm.acta = %s", (acta,))
                ya = cur.fetchone()
                if ya:
                    if ya["cliente_id"] == cliente_id:
                        raise HTTPException(status_code=409, detail=f"El acta {acta} ya está en este cliente")
                    raise HTTPException(status_code=409, detail=f"El acta {acta} ya está cargada en el cliente {ya['nombre']}")
        info = inpi_lead.consultar_expediente(acta)
        estado = info.get("estado_consulta")
        if estado == "no_existe":
            raise HTTPException(status_code=404, detail=f"INPI no devuelve el acta {acta}: revisá el número")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cartera.alta_marca_cartera(cur, cliente_id, acta, info, usuario, "acta")
                cur.execute("UPDATE clientes SET modificado_en = now(), modificado_por = %s WHERE id = %s", (usuario, cliente_id))
                cur.execute("SELECT * FROM cartera_marcas WHERE acta = %s", (acta,))
                fila = cur.fetchone()
                _cliente_sin_cuit_hereda(cur, cliente_id, fila)
            conn.commit()
        return {"ok": True, "estado_consulta": estado, "marca": fila,
                "aviso": None if estado == "ok" else "INPI no respondió: el acta quedó cargada y se completa sola en la próxima revisión"}

    def _cliente_sin_cuit_hereda(cur, cliente_id, marca):
        """Un cliente cargado solo con el nombre toma el CUIT de su primera marca."""
        cuit = _solo_digitos(marca.get("cuit")) if marca else ""
        if len(cuit) == 11:
            cur.execute("UPDATE clientes SET cuit = %s WHERE id = %s AND cuit IS NULL "
                        "AND NOT EXISTS (SELECT 1 FROM clientes x WHERE x.cuit = %s)", (cuit, cliente_id, cuit))

    @router.post("/api/clientes/{cliente_id}/sumar-por-cuit")
    def sumar_por_cuit(cliente_id: int, background: BackgroundTasks, usuario: str = Depends(verificar_login)):
        """Suma de una las marcas de INPI con el CUIT del cliente (o el de su formulario) que no están en la
        cartera de nadie. Quedan con nombre y clase al toque; el resto del expediente se completa por detrás."""
        r = cartera.sumar_marcas_por_cuit(nueva_conexion, cliente_id, usuario=usuario, completar=False)
        if r["sumadas"]:
            background.add_task(_completar_actas, cliente_id, r["sumadas"], usuario)
        return r

    def _completar_actas(cliente_id, actas, usuario):
        for a in actas:
            try:
                info = inpi_lead.consultar_expediente(a)
                if info.get("estado_consulta") == "ok":
                    with nueva_conexion() as conn:
                        with rcur(conn) as cur:
                            cartera.alta_marca_cartera(cur, cliente_id, a, info, usuario, "cuit")
                        conn.commit()
            except Exception as e:
                print(f"[clientes] completar {a}: {e}")

    @router.post("/api/clientes/{cliente_id}/buscar-titular")
    def buscar_titular(cliente_id: int, body: BuscarTitular, _: str = Depends(verificar_login)):
        """Busca en INPI (webservice) las marcas de un CUIT o un nombre de
        titular, para sumarlas de a varias. Marca cuáles ya están en la cartera."""
        cuit = _solo_digitos(body.cuit)
        titular = (body.titular or "").strip()
        if not cuit and len(titular) < 4:
            raise HTTPException(status_code=400, detail="Poné un CUIT (11 dígitos) o al menos 4 letras del titular")
        resultados = inpi_lead.consultar_titular_ws(cuit=cuit, titular=titular)
        actas = [str(r.get("Acta") or "").strip() for r in resultados if r.get("Acta")]
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT cm.acta, cm.cliente_id, c.nombre FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id "
                            "WHERE cm.acta = ANY(%s)", (actas,))
                en = {r["acta"]: r for r in cur.fetchall()}
        out = []
        for r in resultados:
            acta = str(r.get("Acta") or "").strip()
            if not acta:
                continue
            dueño = en.get(acta)
            out.append({
                "acta": acta, "denominacion": r.get("Denominacion"), "clase": r.get("Clase"), "tipo": r.get("Tipo_Marca"),
                "titulares": r.get("Titulares"), "fecha_ingreso": r.get("Fecha_Ingreso"),
                "en_cartera": bool(dueño), "cliente_id": dueño["cliente_id"] if dueño else None,
                "cliente": dueño["nombre"] if dueño else None,
            })
        return {"resultados": out, "total": len(out)}

    # ── Una marca de la cartera ───────────────────────────────────────
    @router.put("/api/cartera/marcas/{acta}")
    def editar_marca(acta: str, body: MarcaCambios, usuario: str = Depends(verificar_login)):
        enviados = body.model_fields_set
        sets, val = [], []
        if "vigilar" in enviados and body.vigilar is not None:
            sets.append("vigilar = %s"); val.append(bool(body.vigilar))
        if "vigilar_todas_clases" in enviados and body.vigilar_todas_clases is not None:
            sets.append("vigilar_todas_clases = %s"); val.append(bool(body.vigilar_todas_clases))
        paga = body.vigilancia_paga if "vigilancia_paga" in enviados else None   # = pagó el año en curso
        if paga is not None:
            sets.append("acta = acta")   # el pago va a cartera_vigilancia_pagos (abajo)
        if "terminos_vigilancia" in enviados:
            t = _limpio(body.terminos_vigilancia, 500)
            sets.append("terminos_vigilancia = %s"); val.append(t)
        if "umbral_vigilancia" in enviados:
            u = body.umbral_vigilancia
            if u is not None and not 40 <= int(u) <= 100:
                raise HTTPException(status_code=400, detail="El umbral va de 40 a 100 (vacío = usar el de Ajustes)")
            sets.append("umbral_vigilancia = %s"); val.append(int(u) if u is not None else None)
        if "conceptos_vigilancia" in enviados:
            # Corregida a mano: queda marcada como hecha para el nombre actual (la IA no la pisa).
            lista = conceptos_vigilancia.limpiar(sim.separar_conceptos(body.conceptos_vigilancia))
            sets.append("conceptos_vigilancia = %s"); val.append(", ".join(lista) or None)
            sets.append("conceptos_para = upper(regexp_replace(trim(COALESCE(denominacion, '')), '\\s+', ' ', 'g'))")
            sets.append("conceptos_en = now()")
            sets.append("conceptos_origen = 'manual'")
        sens_nueva = None
        if "sensibilidad_vigilancia" in enviados:
            sens_nueva = (body.sensibilidad_vigilancia or juez.SENSIBILIDAD_DEFAULT).strip().lower()
            if sens_nueva not in juez.SENSIBILIDADES:
                raise HTTPException(status_code=400, detail="Sensibilidad: identicas, similares o amplia")
            sets.append("sensibilidad_vigilancia = %s"); val.append(sens_nueva)
        if "notas" in enviados:
            sets.append("notas = %s"); val.append(_limpio(body.notas, 2000))
        if "grupo_marca" in enviados:
            sets.append("grupo_marca = %s"); val.append(_limpio(body.grupo_marca, 120))
        if not sets:
            raise HTTPException(status_code=400, detail="No hay cambios para guardar")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(f"UPDATE cartera_marcas SET {', '.join(sets)} WHERE acta = %s RETURNING *", val + [acta])
                fila = cur.fetchone()
                if not fila:
                    raise HTTPException(status_code=404, detail="Esa marca no está en la cartera")
                if sens_nueva:
                    # La sensibilidad es de la marca: se aplica a todas sus actas (mismo cliente y grupo)
                    # y las alertas ya juzgadas se muestran u ocultan según su veredicto.
                    cur.execute("SELECT acta, cliente_id, denominacion, grupo_marca FROM cartera_marcas WHERE cliente_id = %s",
                                (fila["cliente_id"],))
                    g = vig.clave_grupo(fila)
                    actas = [r["acta"] for r in cur.fetchall() if vig.clave_grupo(r) == g]
                    cur.execute("UPDATE cartera_marcas SET sensibilidad_vigilancia = %s WHERE acta = ANY(%s)", (sens_nueva, actas))
                    vig.reaplicar_sensibilidad(cur, actas)
                if paga is not None:
                    cartera.marcar_pagos(cur, [acta], cartera.hoy_ar().year, bool(paga), usuario)
            conn.commit()
        return {"ok": True, "marca": fila}

    @router.put("/api/clientes/{cliente_id}/vigilancia")
    def vigilancia_en_bloque(cliente_id: int, body: VigilanciaEnBloque, usuario: str = Depends(verificar_login)):
        """Solapa Vigilancia de la ficha del cliente: «Vigilar todas / ninguna» y «Pagan todas / ninguna»."""
        if body.campo not in ("vigilar", "vigilancia_paga"):
            raise HTTPException(status_code=400, detail="Campo: vigilar o vigilancia_paga")
        actas = [str(a).strip() for a in (body.actas or []) if str(a).strip()]
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                if body.campo == "vigilancia_paga":
                    cur.execute("SELECT acta FROM cartera_marcas WHERE cliente_id = %s" + (" AND acta = ANY(%s)" if actas else ""),
                                [cliente_id] + ([actas] if actas else []))
                    n = cartera.marcar_pagos(cur, [f["acta"] for f in cur.fetchall()], cartera.hoy_ar().year, bool(body.valor), usuario)
                else:
                    cur.execute("UPDATE cartera_marcas SET vigilar = %s WHERE cliente_id = %s"
                                + (" AND acta = ANY(%s)" if actas else ""),
                                [bool(body.valor), cliente_id] + ([actas] if actas else []))
                    n = cur.rowcount
                cartera.sincronizar_contratada(cur, [cliente_id])
                cur.execute("SELECT vigilancia_contratada FROM clientes WHERE id = %s", (cliente_id,))
                c = cur.fetchone()
            conn.commit()
        return {"ok": True, "cambiadas": n, "vigilancia_contratada": bool(c and c["vigilancia_contratada"])}

    @router.post("/api/cartera/marcas/{acta}/conceptos")
    def rearmar_conceptos(acta: str, _: str = Depends(verificar_login)):
        """Vuelve a pedirle a la IA la lista de conceptos de esta marca (reemplaza la que tenga)."""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT denominacion FROM cartera_marcas WHERE acta = %s", (acta,))
                fila = cur.fetchone()
                if not fila:
                    raise HTTPException(status_code=404, detail="Esa marca no está en la cartera")
                if not (fila["denominacion"] or "").strip():
                    raise HTTPException(status_code=400, detail="La marca todavía no tiene nombre: no hay conceptos que buscar")
                try:
                    lista = conceptos_vigilancia.armar(cur, acta, fila["denominacion"], reusar=False)
                except ia_texto.ErrorIA as e:
                    raise HTTPException(status_code=424, detail=str(e))
            conn.commit()
        return {"ok": True, "conceptos_vigilancia": ", ".join(lista)}

    # ── Vigilancia paga por año (27/11/2026): Clientes → Vigilancia → «Vigilancia paga por año» ──────────────
    @router.get("/api/cartera/vigilancia-pagos")
    def pagos_vigilancia(anio: int = 0, _: str = Depends(verificar_login)):
        anio = anio or cartera.hoy_ar().year
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cartera.sincronizar_pagas(cur)   # por si cambió el año
                cur.execute("""SELECT cm.acta, cm.denominacion, cm.clase, cm.tipo, cm.vigilar, cm.estado_tramite,
                                      c.id AS cliente_id, c.nombre AS cliente,
                                      EXISTS (SELECT 1 FROM cartera_vigilancia_pagos p WHERE p.acta = cm.acta AND p.anio = %s) AS pago,
                                      (SELECT COALESCE(array_agg(p.anio ORDER BY p.anio), '{}') FROM cartera_vigilancia_pagos p
                                        WHERE p.acta = cm.acta) AS anios
                               FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id
                               WHERE c.activo
                               ORDER BY upper(COALESCE(NULLIF(cm.grupo_marca, ''), cm.denominacion, '')), cm.clase, cm.acta""", (anio,))
                filas = cur.fetchall()
                cur.execute("SELECT DISTINCT anio FROM cartera_vigilancia_pagos ORDER BY anio")
                anios = [f["anio"] for f in cur.fetchall()]
            conn.commit()
        hoy = cartera.hoy_ar().year
        return {"anio": anio, "anios": sorted(set(anios) | {hoy, hoy + 1}), "marcas": filas}

    @router.put("/api/cartera/vigilancia-pagos")
    def marcar_pagos_vigilancia(body: PagosVigilancia, usuario: str = Depends(verificar_login)):
        if not 2000 <= body.anio <= 2100:
            raise HTTPException(status_code=400, detail="Año inválido")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                n = cartera.marcar_pagos(cur, body.actas, body.anio, body.pago, usuario)
            conn.commit()
        return {"ok": True, "cambiadas": n}

    @router.post("/api/cartera/vigilancia-pagos/importar")
    def importar_pagos_vigilancia(body: ImportarPagos, usuario: str = Depends(verificar_login)):
        """Pegar filas de la planilla (MARCA, CLASE, TIPO). Sin `confirmar` solo muestra qué se encontró."""
        if not 2000 <= body.anio <= 2100:
            raise HTTPException(status_code=400, detail="Año inválido")
        filas = cartera.parsear_pagos(body.texto[:200000])
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("""SELECT cm.acta, cm.denominacion, cm.clase, cm.tipo, c.nombre AS cliente
                               FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id""")
                r = cartera.emparejar_pagos(filas, cur.fetchall())
                if body.confirmar:
                    r["marcadas"] = cartera.marcar_pagos(cur, [m["acta"] for m in r["encontradas"]], body.anio, True, usuario)
            conn.commit()
        return r

    @router.delete("/api/cartera/marcas/{acta}")
    def sacar_marca(acta: str, _: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("DELETE FROM cartera_marcas WHERE acta = %s RETURNING acta, cliente_id", (acta,))
                fila = cur.fetchone()
                if not fila:
                    raise HTTPException(status_code=404, detail="Esa marca no está en la cartera")
                cartera.sincronizar_contratada(cur, [fila["cliente_id"]])
            conn.commit()
        return {"ok": True}

    @router.post("/api/cartera/marcas/{acta}/mover")
    def mover_marca(acta: str, body: Mover, usuario: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT id FROM clientes WHERE id = %s", (body.cliente_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="No existe el cliente de destino")
                cur.execute("SELECT cliente_id FROM cartera_marcas WHERE acta = %s", (acta,))
                antes = cur.fetchone()
                cur.execute("UPDATE cartera_marcas SET cliente_id = %s WHERE acta = %s RETURNING acta", (body.cliente_id, acta))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Esa marca no está en la cartera")
                cartera.sincronizar_contratada(cur, [body.cliente_id, antes and antes["cliente_id"]])
                cur.execute("UPDATE vigilancia_alertas SET cliente_id = %s WHERE acta_cliente = %s", (body.cliente_id, acta))
                cur.execute("UPDATE cartera_novedades SET cliente_id = %s WHERE acta = %s", (body.cliente_id, acta))
            conn.commit()
        return {"ok": True}

    @router.post("/api/cartera/marcas/{acta}/actualizar")
    def actualizar_marca(acta: str, _: str = Depends(verificar_login)):
        """Vuelve a consultar el expediente en INPI ahora mismo."""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT acta FROM cartera_marcas WHERE acta = %s", (acta,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Esa marca no está en la cartera")
        info = inpi_lead.consultar_expediente(acta)
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                novedades = cartera.aplicar_expediente(cur, acta, info)
                cur.execute("SELECT * FROM cartera_marcas WHERE acta = %s", (acta,))
                fila = cur.fetchone()
            conn.commit()
        return {"ok": info.get("estado_consulta") == "ok", "estado_consulta": info.get("estado_consulta"),
                "novedades": [t for _, t in novedades], "marca": fila,
                "aviso": None if info.get("estado_consulta") == "ok" else "INPI no respondió bien: probá de nuevo en unos minutos"}

    # ── Alertas de vigilancia ─────────────────────────────────────────
    # Cuándo la vio el sistema: el escaneo diario de actas o la alerta, lo primero.
    SQL_DETECTADA = "LEAST(a.creada_en, (SELECT s.creado_en FROM solicitudes_escaneadas s WHERE s.acta = a.acta_nueva))"
    # Filtro «Cuándo» de la pestaña Vigilancia: (desde, hasta) en días atrás, contados en hora de Argentina.
    # hasta None = sin límite hacia atrás.
    PERIODOS_ALERTA = {
        "hoy": ("Hoy", 0, 0), "ayer": ("Ayer", 1, 1), "semana": ("Últimos 7 días", 0, 6),
        "semana_pasada": ("La semana pasada (hace 7 a 13 días)", 7, 13),
        "mas_2_semanas": ("Hace más de dos semanas", 14, None), "mas_1_mes": ("Hace más de un mes", 30, None),
    }

    def _cond_periodo(periodo: str, segun: str, hoy):
        """Condición SQL para «Cuándo» según la fecha de detección o la del análisis de la IA."""
        if periodo not in PERIODOS_ALERTA:
            return None, []
        _, desde, hasta = PERIODOS_ALERTA[periodo]
        col = "a.ia_en" if segun == "ia" else SQL_DETECTADA
        dia = f"(({col}) AT TIME ZONE 'America/Argentina/Buenos_Aires')::date"
        cond, val = [f"{dia} <= %s"], [hoy - _dt.timedelta(days=desde)]
        if hasta is not None:
            cond.append(f"{dia} >= %s"); val.append(hoy - _dt.timedelta(days=hasta))
        return " AND ".join(cond), val

    def _alertas(cur, filtros: dict, limite=500):
        cond, val = [], []
        c_per, v_per = _cond_periodo(filtros.get("periodo") or "", filtros.get("segun") or "", cartera.hoy_ar())
        if c_per:
            cond.append(c_per); val += v_per
        if filtros.get("estado") == "abiertas":
            cond.append("a.estado IN ('nueva','monitorear','oponer')")
        elif filtros.get("estado"):
            cond.append("a.estado = %s"); val.append(filtros["estado"])
        else:
            # Lo que la IA todavía no revisó no se muestra (salvo que se filtre a propósito por ese estado).
            cond.append("a.estado <> 'pendiente_ia'")
        if filtros.get("cliente_id"):
            cond.append("a.cliente_id = %s"); val.append(filtros["cliente_id"])
        if filtros.get("nivel"):
            cond.append("a.nivel = %s"); val.append(filtros["nivel"])
        if filtros.get("tipo"):
            cond.append("a.tipo = %s"); val.append(filtros["tipo"])
        if filtros.get("sin_contratar"):
            cond.append("NOT COALESCE(c.vigilancia_contratada, false)")
        if filtros.get("actas"):
            cond.append("a.acta_cliente = ANY(%s)"); val.append(list(filtros["actas"]))
        donde = ("WHERE " + " AND ".join(cond)) if cond else ""
        cur.execute(
            f"""
            SELECT a.*, c.nombre AS cliente_nombre, COALESCE(c.vigilancia_contratada, false) AS vigilancia_contratada,
                   cm.denominacion AS denominacion_cliente, cm.clase AS clase_cliente,
                   -- fecha de publicación de la marca nueva: se calcula al momento (puede haberse publicado después)
                   (SELECT CASE WHEN m.boletin IS NULL THEN m.fecha_publicacion
                                ELSE COALESCE(m.fecha_publicacion, b.fecha, b.procesado_en::date) END
                      FROM marcas m LEFT JOIN boletines b ON b.numero = m.boletin WHERE m.acta = a.acta_nueva) AS publicacion_nueva,
                   -- cuándo se enteró el sistema de la solicitud nueva: el escaneo diario de actas o la alerta, lo primero
                   {SQL_DETECTADA} AS detectada_en
            FROM vigilancia_alertas a
            LEFT JOIN clientes c ON c.id = a.cliente_id
            LEFT JOIN cartera_marcas cm ON cm.acta = a.acta_cliente
            {donde}
            ORDER BY (a.estado IN ('nueva','monitorear','oponer')) DESC,
                     CASE a.nivel WHEN 'alta' THEN 0 WHEN 'media' THEN 1 ELSE 2 END, a.creada_en DESC
            LIMIT {int(limite)}
            """,
            val,
        )
        filas = cur.fetchall()
        hoy = cartera.hoy_ar()
        cur.execute("SELECT clase_a, clase_b FROM vigilancia_clases_relacionadas")
        pares = {(r["clase_a"], r["clase_b"]) for r in cur.fetchall()}
        for f in filas:
            # misma / relacionada / distinta: se calcula al leer con la tabla de clases relacionadas de Ajustes
            f["relacion_clases"] = sim.relacion_clases(f.get("clase_cliente"), f.get("clase_nueva"), pares) if f["tipo"] == "similitud" else None
            p = cartera.plazo_oposicion_alerta(f, hoy) if f["tipo"] == "similitud" else None
            f["plazo_oposicion"] = p["fecha"] if p else None
            f["dias_oposicion"] = p["dias"] if p else None
            f["urgencia"] = p["urgencia"] if p else None
            d = cartera.dias_deteccion(f.get("detectada_en"), f.get("publicacion_nueva"), hoy) if f["tipo"] == "similitud" else {}
            f["dias_antes_publicacion"] = d.get("antes")
            f["dias_desde_deteccion"] = d.get("desde")
        return filas

    @router.get("/api/cartera/alertas")
    def listar_alertas(estado: str = "abiertas", cliente_id: Optional[int] = None, nivel: str = "", tipo: str = "",
                       sin_contratar: bool = False, periodo: str = "", segun: str = "deteccion",
                       _: str = Depends(verificar_login)):
        if estado and estado != "abiertas" and estado not in cartera.ESTADOS_ALERTA:
            raise HTTPException(status_code=400, detail=f"Estado desconocido: {estado}")
        if periodo and periodo not in PERIODOS_ALERTA:
            raise HTTPException(status_code=400, detail=f"Período desconocido: {periodo}")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                filas = _alertas(cur, {"estado": estado, "cliente_id": cliente_id, "nivel": nivel, "tipo": tipo,
                                       "sin_contratar": sin_contratar, "periodo": periodo, "segun": segun})
        return {"alertas": filas, "estados": cartera.ESTADOS_ALERTA,
                "periodos": {k: v[0] for k, v in PERIODOS_ALERTA.items()}}

    @router.post("/api/cartera/alertas/{alerta_id}")
    def decidir_alerta(alerta_id: int, body: AlertaCambios, usuario: str = Depends(verificar_login)):
        enviados = body.model_fields_set
        sets, val = [], []
        if "estado" in enviados:
            if body.estado not in cartera.ESTADOS_ALERTA:
                raise HTTPException(status_code=400, detail=f"Estado desconocido: {body.estado}")
            # Sacar una alerta de «Descartada por IA» = no estar de acuerdo con el juez (queda marcado para calibrar).
            sets += ["ia_desacuerdo = CASE WHEN estado = 'descartada_ia' AND %s <> 'descartada_ia' THEN true ELSE ia_desacuerdo END",
                     "estado = %s", "decidido_por = %s", "decidido_en = now()"]
            val += [body.estado, body.estado, usuario]
        if "nota" in enviados:
            sets.append("nota = %s"); val.append(_limpio(body.nota, 1000))
        if not sets:
            raise HTTPException(status_code=400, detail="No hay cambios para guardar")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(f"UPDATE vigilancia_alertas SET {', '.join(sets)} WHERE id = %s RETURNING id", val + [alerta_id])
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="No existe esa alerta")
            conn.commit()
        return {"ok": True}

    # ── Ficha de una marca (carpeta): todo lo de sus expedientes junto ─
    @router.get("/api/cartera/ficha-marca")
    def ficha_marca(actas: str = Query(..., description="Actas de la marca, separadas por coma"),
                    _: str = Depends(verificar_login)):
        lista = list(dict.fromkeys(a.strip() for a in actas.split(",") if a.strip()))
        if not lista or len(lista) > 60 or any(len(a) > 20 for a in lista):
            raise HTTPException(status_code=400, detail="Pasá entre 1 y 60 números de acta")
        hoy = cartera.hoy_ar()
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(
                    "SELECT cm.*, (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.acta_cliente = cm.acta "
                    "AND a.estado IN ('nueva','monitorear','oponer')) AS alertas_abiertas, "
                    "EXISTS (SELECT 1 FROM analisis_marca am WHERE am.acta = cm.acta AND am.logo IS NOT NULL) AS tiene_logo "
                    "FROM cartera_marcas cm WHERE cm.acta = ANY(%s) "
                    "ORDER BY cm.fecha_presentacion DESC NULLS LAST, cm.acta DESC", (lista,))
                marcas = cur.fetchall()
                for m in marcas:   # número de boletín de la publicación (30/11/2026)
                    m["boletin_publicacion"] = cartera.boletin_publicacion(m.get("grilla_claves"))
                if not marcas:
                    raise HTTPException(status_code=404, detail="Esas marcas no están en la cartera")
                cur.execute("SELECT id, nombre, referido, vigilancia_contratada, activo FROM clientes WHERE id = %s",
                            (marcas[0]["cliente_id"],))
                cliente = cur.fetchone()
                cur.execute("SELECT id, acta, tipo, texto, detectado_en FROM cartera_novedades WHERE acta = ANY(%s) "
                            "ORDER BY detectado_en DESC LIMIT 100", (lista,))
                novedades = cur.fetchall()
                alertas = _alertas(cur, {"actas": lista}, limite=200)
                trabajos = _trabajos_de(cur, actas=lista)
                tasa = presupuestos.leer_config(cur, "registro_marca")
                conf = cartera.leer_config(cur)
        plazos = []
        for m in marcas:
            m["cliente_nombre"] = cliente["nombre"] if cliente else ""
            plazos += cartera.plazos_marca_cartera(m, hoy)
        plazos += [p for p in (cartera.plazo_oposicion_alerta(a, hoy) for a in alertas
                               if a["estado"] in cartera.ESTADOS_ALERTA_ABIERTOS and a["tipo"] == "similitud") if p]
        plazos.sort(key=lambda p: p["fecha"])
        return {"cliente": cliente, "marcas": marcas, "novedades": novedades, "alertas": alertas, "plazos": plazos,
                "trabajos": trabajos, "servicios_trabajo": _servicios_trabajo(),
                "estados_alerta": cartera.ESTADOS_ALERTA, "umbral_general": conf["umbral"],
                # Tasa de INPI por clase: es la misma que se carga en Mails → plantilla «Presupuesto de registro de marca»
                "arancel": {"tasa_clase": tasa["tasas"], "mes": tasa.get("valores_mes") or ""}}

    # ── Qué se vigila y con qué sensibilidad (tabla de Vigilancia) ────
    @router.get("/api/cartera/vigilancia/marcas")
    def vigilancia_marcas(_: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(
                    """
                    SELECT cm.acta, cm.cliente_id, c.nombre AS cliente_nombre, cm.denominacion, cm.clase,
                           cm.vigilar_todas_clases, cm.terminos_vigilancia, cm.umbral_vigilancia, cm.conceptos_vigilancia,
                           cm.sensibilidad_vigilancia, cm.conceptos_origen,
                           (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.acta_cliente = cm.acta
                              AND a.estado IN ('nueva','monitorear','oponer')) AS alertas_abiertas
                    FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id
                    WHERE c.activo AND cm.vigilar
                    ORDER BY lower(COALESCE(cm.denominacion, '')), cm.acta
                    LIMIT 3000
                    """)
                marcas = cur.fetchall()
                conf = cartera.leer_config(cur)
                cur.execute("SELECT max(comparada_en) AS ult FROM vigilancia_comparadas")
                ultima = cur.fetchone()["ult"]
                sin_conceptos = conceptos_vigilancia.contar_pendientes(cur)
        return {"marcas": marcas, "umbral_general": conf["umbral"], "ultima_vigilancia": ultima,
                "conceptos_pendientes": sin_conceptos, "ia_disponible": conceptos_vigilancia.disponible(),
                "juez_activo": juez.configurado(),
                "sensibilidades": {k: v[0] for k, v in juez.SENSIBILIDADES.items()},
                "sensibilidad_default": juez.SENSIBILIDAD_DEFAULT}

    @router.get("/api/cartera/vigilancia/juez")
    def estado_juez(_: str = Depends(verificar_login)):
        """Chequeo del juez con IA: si la clave está cargada en el servidor y la API responde."""
        r = juez.probar_conexion()
        uso = r.pop("_uso", None)
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                juez.registrar_consumo(cur, "prueba", uso, "Probar conexión")
                conn.commit()
                cur.execute("""SELECT COUNT(*) FILTER (WHERE ia_veredicto IS NOT NULL) AS juzgadas,
                                      COUNT(*) FILTER (WHERE estado = 'descartada_ia') AS descartadas_ia,
                                      COUNT(*) FILTER (WHERE COALESCE(ia_desacuerdo, false)) AS desacuerdos,
                                      COUNT(*) FILTER (WHERE estado IN ('nueva', 'pendiente_ia') AND ia_veredicto IS NULL AND tipo = 'similitud') AS sin_juzgar
                               FROM vigilancia_alertas""")
                r["totales"] = cur.fetchone()
        return r

    @router.get("/api/cartera/vigilancia/consumo-ia")
    def consumo_ia(_: str = Depends(verificar_login)):
        """Lo que se va gastando en la API de Claude: este mes, el anterior, histórico, por origen,
        por mes, por día (últimos 45) y las últimas corridas."""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                juez.importar_corridas_viejas(cur)
                conn.commit()
                cur.execute("""SELECT
                        COALESCE(SUM(costo_usd) FILTER (WHERE fecha >= date_trunc('month', now() AT TIME ZONE 'America/Argentina/Buenos_Aires') AT TIME ZONE 'America/Argentina/Buenos_Aires'), 0) AS mes,
                        COALESCE(SUM(costo_usd) FILTER (WHERE fecha >= (date_trunc('month', now() AT TIME ZONE 'America/Argentina/Buenos_Aires') - interval '1 month') AT TIME ZONE 'America/Argentina/Buenos_Aires'
                                                          AND fecha < date_trunc('month', now() AT TIME ZONE 'America/Argentina/Buenos_Aires') AT TIME ZONE 'America/Argentina/Buenos_Aires'), 0) AS mes_anterior,
                        COALESCE(SUM(costo_usd) FILTER (WHERE fecha >= now() - interval '1 day'), 0) AS ultimas_24h,
                        COALESCE(SUM(costo_usd), 0) AS total,
                        COALESCE(SUM(llamadas), 0) AS llamadas,
                        COALESCE(SUM(costo_usd) FILTER (WHERE estimado), 0) AS total_estimado,
                        MIN(fecha) AS desde
                    FROM ia_consumo""")
                tot = cur.fetchone()
                cur.execute("""SELECT origen, SUM(costo_usd) AS usd, SUM(llamadas) AS llamadas FROM ia_consumo
                               GROUP BY origen ORDER BY usd DESC""")
                por_origen = cur.fetchall()
                cur.execute("""SELECT to_char(fecha AT TIME ZONE 'America/Argentina/Buenos_Aires', 'YYYY-MM') AS mes,
                                      SUM(costo_usd) AS usd, SUM(llamadas) AS llamadas
                               FROM ia_consumo GROUP BY 1 ORDER BY 1 DESC LIMIT 24""")
                por_mes = cur.fetchall()
                cur.execute("""SELECT (fecha AT TIME ZONE 'America/Argentina/Buenos_Aires')::date AS dia,
                                      SUM(costo_usd) AS usd, SUM(llamadas) AS llamadas,
                                      SUM(costo_usd) FILTER (WHERE origen = 'vigilancia') AS vigilancia,
                                      SUM(costo_usd) FILTER (WHERE origen = 'conceptos') AS conceptos
                               FROM ia_consumo WHERE fecha >= now() - interval '45 days'
                               GROUP BY 1 ORDER BY 1 DESC""")
                por_dia = cur.fetchall()
                cur.execute("""SELECT fecha, origen, detalle, llamadas, errores, costo_usd, estimado FROM ia_consumo
                               WHERE origen = 'vigilancia' ORDER BY fecha DESC LIMIT 15""")
                corridas = cur.fetchall()
                problema = juez.leer_problema(cur)
        num = lambda v: float(v or 0)  # noqa: E731
        for lista in (por_origen, por_mes, por_dia, corridas):
            for f in lista:
                for k in ("usd", "vigilancia", "conceptos", "costo_usd"):
                    if k in f:
                        f[k] = num(f[k])
        return {"mes": num(tot["mes"]), "mes_anterior": num(tot["mes_anterior"]), "ultimas_24h": num(tot["ultimas_24h"]),
                "total": num(tot["total"]), "total_estimado": num(tot["total_estimado"]), "llamadas": int(tot["llamadas"] or 0),
                "desde": tot["desde"], "por_origen": por_origen, "por_mes": por_mes, "por_dia": por_dia,
                "corridas": corridas, "precios": juez.PRECIOS, "problema": problema}

    @router.get("/api/cartera/vigilancia/costo-marcas")
    def costo_por_marca(dias: int = 30, _: str = Depends(verificar_login)):
        """Lo que costó la IA por marca y por cliente en los últimos `dias` (desde que se mide, 30/11/2026),
        con la proyección a un mes: base para el precio del servicio de vigilancia por cliente."""
        dias = max(1, min(int(dias or 30), 365))
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(juez.SQL_TABLA_CONSUMO_MARCA)
                conn.commit()
                cur.execute("""SELECT MIN(dia) AS desde, MAX(dia) AS hasta FROM ia_consumo_marca
                               WHERE dia >= (now() AT TIME ZONE 'America/Argentina/Buenos_Aires')::date - %s""", (dias - 1,))
                rango = cur.fetchone()
                cur.execute("""
                    SELECT cm.acta, cm.denominacion, cm.clase, cm.cliente_id, c.nombre AS cliente_nombre,
                           COALESCE(c.vigilancia_contratada, false) AS contratada,
                           COALESCE(SUM(x.costo_usd) FILTER (WHERE x.origen = 'juez'), 0) AS juez_usd,
                           COALESCE(SUM(x.costo_usd) FILTER (WHERE x.origen = 'conceptos'), 0) AS conceptos_usd,
                           COALESCE(SUM(x.pares) FILTER (WHERE x.origen = 'juez'), 0) AS pares,
                           COALESCE(SUM(x.llamadas), 0) AS llamadas
                    FROM cartera_marcas cm
                    JOIN clientes c ON c.id = cm.cliente_id
                    LEFT JOIN ia_consumo_marca x ON x.acta = cm.acta
                         AND x.dia >= (now() AT TIME ZONE 'America/Argentina/Buenos_Aires')::date - %s
                    WHERE cm.vigilar AND c.activo
                    GROUP BY cm.acta, cm.denominacion, cm.clase, cm.cliente_id, c.nombre, c.vigilancia_contratada
                    ORDER BY juez_usd DESC, cm.denominacion""", (dias - 1,))
                marcas = cur.fetchall()
        desde, hasta = (rango or {}).get("desde"), (rango or {}).get("hasta")
        medidos = ((hasta - desde).days + 1) if desde and hasta else 0
        factor = (30 / medidos) if medidos else 0
        clientes = {}
        for m in marcas:
            for k in ("juez_usd", "conceptos_usd"):
                m[k] = float(m[k] or 0)
            m["mes_usd"] = round(m["juez_usd"] * factor, 6)
            c = clientes.setdefault(m["cliente_id"], {"cliente_id": m["cliente_id"], "cliente_nombre": m["cliente_nombre"],
                                                      "contratada": m["contratada"], "marcas": 0, "juez_usd": 0.0,
                                                      "conceptos_usd": 0.0, "pares": 0, "mes_usd": 0.0})
            c["marcas"] += 1
            for k in ("juez_usd", "conceptos_usd", "mes_usd"):
                c[k] += m[k]
            c["pares"] += int(m["pares"] or 0)
        total_mes = sum(m["mes_usd"] for m in marcas)
        return {"dias_medidos": medidos, "desde": desde, "hasta": hasta, "marcas": marcas,
                "clientes": sorted(clientes.values(), key=lambda c: -c["mes_usd"]),
                "total_mes_usd": total_mes, "marcas_vigiladas": len(marcas),
                "promedio_marca_mes_usd": (total_mes / len(marcas)) if marcas else 0}

    class AjusteConsumo(BaseModel):
        total_usd: float

    @router.post("/api/cartera/vigilancia/consumo-ia/ajuste")
    def ajustar_consumo_ia(body: AjusteConsumo, _: str = Depends(verificar_login)):
        """Iguala el histórico del panel con el total que muestra la Consola de Claude para la clave del panel."""
        if body.total_usd < 0 or body.total_usd > 100000:
            raise HTTPException(status_code=400, detail="El total tiene que ser un monto en dólares (por ejemplo 1.12)")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                r = juez.ajustar_con_consola(cur, body.total_usd)
            conn.commit()
        return r

    # ── Vencimientos y plazos de toda la cartera ──────────────────────
    @router.get("/api/cartera/agenda")
    def agenda(_: str = Depends(verificar_login)):
        hoy = cartera.hoy_ar()
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(
                    "SELECT cm.*, c.nombre AS cliente_nombre FROM cartera_marcas cm JOIN clientes c ON c.id = cm.cliente_id "
                    "WHERE c.activo"
                )
                marcas = cur.fetchall()
                alertas = _alertas(cur, {"estado": "abiertas", "tipo": "similitud"}, limite=1000)
                trabajos = _trabajos_de(cur, activos_todos=True)
                cur.execute("SELECT id, nombre FROM clientes WHERE activo")
                nombres = {f["id"]: f["nombre"] for f in cur.fetchall()}
        plazos = _plazos_trabajos(trabajos, hoy, nombres)
        for m in marcas:
            plazos += cartera.plazos_marca_cartera(m, hoy)
        plazos += [p for p in (cartera.plazo_oposicion_alerta(a, hoy) for a in alertas) if p]
        plazos = [p for p in plazos if p["dias"] <= 400]
        plazos.sort(key=lambda p: (p["fecha"], p["acta"] or ""))
        return {"plazos": plazos, "hoy": hoy}

    # ── Ajustes de la vigilancia ──────────────────────────────────────
    @router.get("/api/cartera/ajustes")
    def ver_ajustes(_: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                conf = cartera.leer_config(cur)
                cur.execute("SELECT clase_a, clase_b FROM vigilancia_clases_relacionadas ORDER BY clase_a, clase_b")
                pares = cur.fetchall()
                cur.execute("SELECT palabra FROM vigilancia_palabras_genericas ORDER BY palabra")
                palabras = [r["palabra"] for r in cur.fetchall()]
        return {"config": conf, "clases_relacionadas": pares, "palabras_genericas": palabras}

    @router.put("/api/cartera/ajustes")
    def guardar_ajustes(body: AjustesConfig, _: str = Depends(verificar_login)):
        valores = {k: getattr(body, k) for k in body.model_fields_set if getattr(body, k) is not None}
        if not valores:
            raise HTTPException(status_code=400, detail="No hay cambios para guardar")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                conf = cartera.leer_config(cur)
                conf.update({k: int(v) for k, v in valores.items()})
                u, a, m, meses = (int(conf["umbral"]), int(conf["nivel_alta"]), int(conf["nivel_media"]), int(conf["meses_universo"]))
                if not (40 <= u <= 100 and 40 <= m <= 100 and 40 <= a <= 100):
                    raise HTTPException(status_code=400, detail="Los puntajes van de 40 a 100")
                if not (u <= m <= a):
                    raise HTTPException(status_code=400, detail="Tiene que cumplirse: umbral ≤ nivel medio ≤ nivel alto")
                if not (1 <= meses <= 60):
                    raise HTTPException(status_code=400, detail="La antigüedad va de 1 a 60 meses")
                for k, v in valores.items():
                    cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES (%s, %s) "
                                "ON CONFLICT (clave) DO UPDATE SET valor = EXCLUDED.valor", (k, str(int(v))))
            conn.commit()
        return {"ok": True}

    @router.post("/api/cartera/ajustes/clases")
    def agregar_par(body: ParClases, _: str = Depends(verificar_login)):
        a, b = sorted((body.clase_a, body.clase_b))
        if a == b or not (1 <= a <= 45 and 1 <= b <= 45):
            raise HTTPException(status_code=400, detail="Dos clases distintas entre 1 y 45")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("INSERT INTO vigilancia_clases_relacionadas (clase_a, clase_b) VALUES (%s, %s) ON CONFLICT DO NOTHING", (a, b))
            conn.commit()
        return {"ok": True}

    @router.delete("/api/cartera/ajustes/clases")
    def quitar_par(clase_a: int, clase_b: int, _: str = Depends(verificar_login)):
        a, b = sorted((clase_a, clase_b))
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("DELETE FROM vigilancia_clases_relacionadas WHERE clase_a = %s AND clase_b = %s", (a, b))
            conn.commit()
        return {"ok": True}

    @router.post("/api/cartera/ajustes/palabras")
    def agregar_palabra(body: Palabra, _: str = Depends(verificar_login)):
        p = (body.palabra or "").strip().upper()
        if not p or len(p) > 40 or " " in p:
            raise HTTPException(status_code=400, detail="Una sola palabra (hasta 40 letras)")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("INSERT INTO vigilancia_palabras_genericas (palabra) VALUES (%s) ON CONFLICT DO NOTHING", (p,))
            conn.commit()
        return {"ok": True}

    @router.delete("/api/cartera/ajustes/palabras")
    def quitar_palabra(palabra: str, _: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("DELETE FROM vigilancia_palabras_genericas WHERE palabra = %s", (palabra.strip().upper(),))
            conn.commit()
        return {"ok": True}

    @router.post("/api/cartera/probar")
    def probar_nombre(body: Probar, _: str = Depends(verificar_login)):
        """Qué solicitudes conocidas se parecen a un nombre (para probar una
        marca nueva antes de presentarla, o entender cómo puntúa el sistema)."""
        nombre = (body.nombre or "").strip()
        if len(nombre) < 2:
            raise HTTPException(status_code=400, detail="Escribí un nombre")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                filas = vig.buscar_parecidas(cur, nombre, body.clase)
        return {"resultados": filas, "total": len(filas)}

    # ── Matrículas del estudio y propuestas ───────────────────────────
    @router.get("/api/cartera/matriculas")
    def listar_matriculas(_: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT matricula, nombre, alta_en FROM cartera_matriculas ORDER BY matricula")
                return {"matriculas": cur.fetchall()}

    @router.post("/api/cartera/matriculas")
    def agregar_matricula(body: MatriculaNueva, _: str = Depends(verificar_login)):
        mat = re.sub(r"\s+", "", body.matricula or "")
        if not re.match(r"^\d{1,8}$", mat):
            raise HTTPException(status_code=400, detail="La matrícula es un número")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("INSERT INTO cartera_matriculas (matricula, nombre) VALUES (%s, %s) "
                            "ON CONFLICT (matricula) DO UPDATE SET nombre = COALESCE(EXCLUDED.nombre, cartera_matriculas.nombre)",
                            (mat, _limpio(body.nombre, 100)))
            conn.commit()
        return {"ok": True}

    @router.delete("/api/cartera/matriculas/{matricula}")
    def borrar_matricula(matricula: str, _: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("DELETE FROM cartera_matriculas WHERE matricula = %s", (matricula,))
            conn.commit()
        return {"ok": True}

    @router.get("/api/cartera/por-matricula")
    def por_matricula(_: str = Depends(verificar_login)):
        """Solicitudes presentadas con una matrícula del estudio que todavía no
        están en la cartera, agrupadas por titular (CUIT o nombre)."""
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                mats = vig.cargar_ajustes(cur)["matriculas"]
                filas = vig.candidatas_por_matricula(cur, mats)
                mapa = vig._cuits_clientes(cur)
                cur.execute("SELECT id, nombre FROM clientes WHERE activo")
                nombres = {r["id"]: r["nombre"] for r in cur.fetchall()}
        grupos = {}
        for f in filas:
            cuit = _solo_digitos(f.get("cuit"))
            clave = cuit or ("N:" + re.sub(r"\s+", " ", (f.get("titular") or "").strip().upper()))
            g = grupos.setdefault(clave, {"clave": clave, "cuit": cuit or None, "titular": f.get("titular"), "marcas": [],
                                          "clientes_posibles": []})
            g["marcas"].append({k: f.get(k) for k in ("acta", "denominacion_inpi", "clase", "tipo", "matricula_agente",
                                                      "fecha_presentacion", "fecha_publicacion", "estado_tramite", "boletin", "fuente")})
            if cuit and mapa.get(cuit):
                g["clientes_posibles"] = [{"id": i, "nombre": nombres.get(i)} for i in sorted(mapa[cuit])]
        lista = sorted(grupos.values(), key=lambda g: (-len(g["marcas"]), g["titular"] or ""))
        return {"grupos": lista, "matriculas": sorted(mats), "total_marcas": len(filas)}

    @router.post("/api/cartera/por-matricula/asignar")
    def asignar_por_matricula(body: Asignar, usuario: str = Depends(verificar_login)):
        actas = [_validar_acta(a) for a in body.actas][:500]
        if not actas:
            raise HTTPException(status_code=400, detail="No hay actas para sumar")
        if bool(body.cliente_id) == bool(body.nuevo_cliente):
            raise HTTPException(status_code=400, detail="Elegí un cliente existente o cargá uno nuevo")
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                if body.nuevo_cliente:
                    cliente = _insertar_cliente(cur, _campos_cliente(body.nuevo_cliente), usuario)
                else:
                    cur.execute("SELECT * FROM clientes WHERE id = %s", (body.cliente_id,))
                    cliente = cur.fetchone()
                    if not cliente:
                        raise HTTPException(status_code=404, detail="No existe ese cliente")
                mats = vig.cargar_ajustes(cur)["matriculas"]
                candidatas = {f["acta"]: f for f in vig.candidatas_por_matricula(cur, mats)}
                sumadas = 0
                for a in actas:
                    fila = candidatas.get(a)
                    if fila and cartera.alta_marca_desde_fila(cur, cliente["id"], fila, usuario, "matricula"):
                        sumadas += 1
                cur.execute("SELECT cuit FROM cartera_marcas WHERE cliente_id = %s AND cuit IS NOT NULL LIMIT 1", (cliente["id"],))
                primera = cur.fetchone()
                if primera:
                    _cliente_sin_cuit_hereda(cur, cliente["id"], primera)
            conn.commit()
        return {"ok": True, "cliente": cliente, "sumadas": sumadas}

    @router.post("/api/cartera/por-matricula/descartar")
    def descartar_por_matricula(body: Descartar, usuario: str = Depends(verificar_login)):
        actas = [_validar_acta(a) for a in body.actas][:1000]
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                for a in actas:
                    cur.execute("INSERT INTO cartera_descartes (acta, descartado_por) VALUES (%s, %s) ON CONFLICT DO NOTHING", (a, usuario))
            conn.commit()
        return {"ok": True, "descartadas": len(actas)}

    # ── Para la ficha del CRM ─────────────────────────────────────────
    @router.get("/api/cartera/de-lead")
    def cliente_de_lead(clave: str = Query(...), _: str = Depends(verificar_login)):
        with nueva_conexion() as conn:
            with rcur(conn) as cur:
                return {"cliente": cliente_por_clave(cur, clave)}

    return router


def _pasar_informes_del_lead(cur, clave: str, cliente_id: int):
    """Los informes preliminares que se le hicieron al lead (sin ser cliente) pasan a su ficha de cliente."""
    cur.execute("UPDATE informes_viabilidad SET cliente_id = %s WHERE lead_clave = %s AND cliente_id IS NULL",
                (cliente_id, clave))


def cliente_por_clave(cur, clave: str):
    """El cliente ligado a una clave del CRM (por conversión del lead o porque
    el CUIT coincide), o None. Lo usa la ficha del CRM."""
    cur.execute("SELECT id, nombre, vigilancia_contratada FROM clientes WHERE clave_crm = %s", (clave,))
    fila = cur.fetchone()
    if not fila and re.match(r"^\d{11}$", clave or ""):
        cur.execute("SELECT id, nombre, vigilancia_contratada FROM clientes WHERE cuit = %s AND activo ORDER BY id LIMIT 1", (clave,))
        fila = cur.fetchone()
    return dict(fila) if fila else None
