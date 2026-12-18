"""
API de la pantalla Seguimientos (/seguimientos): trabajos puntuales de cada cliente.

  GET    /api/trabajos                     tablero (estado=activo|cerrado|todos, q=texto)
  GET    /api/trabajos/{id}                ficha: trabajo + cliente + expediente + bitácora
  POST   /api/trabajos                     nuevo trabajo
  PUT    /api/trabajos/{id}                cambiar datos, etapa, estado, plazos
  DELETE /api/trabajos/{id}                borrar
  POST   /api/trabajos/{id}/bitacora       agregar una nota a la bitácora
  DELETE /api/trabajos/{id}/bitacora/{bid} borrar una nota (y sus menciones)
  GET    /api/trabajos-usuarios            usuarios del panel para arrobar en una nota («@pame»)
  POST   /api/trabajos/{id}/buscar-acta    buscar el acta en la base y, si no, en vivo en el INPI

Vista y oposición (desde el 19/11/2026): la marca ya tiene acta con una vista o una oposición, así que se
buscan las actas de ESE cliente que la tienen (trabajos_core.elegir_actas_conflicto), se cargan todas las
que tienen el mismo nombre (actas_extra si son varias) y, si falta, la fecha de notificación que ya leyó el panel.

Detección del acta: al abrir el tablero (como mucho cada 10 minutos) se buscan en la base las actas
de los trabajos que todavía no tienen (ver trabajos_core.elegir_acta); si una es segura se carga sola,
se anota en la bitácora y, en un registro, la etapa pasa a «Marca publicada» y el acta se suma a la cartera
del cliente (Clientes → Marcas) para que el seguimiento diario la lea en el INPI.

Etapas del registro según el INPI (desde el 19/11/2026): cada vez que se abre el tablero o una ficha, los
registros activos toman la etapa que corresponde a sus actas en la cartera (trabajos_core.etapa_registro: la
más atrasada si la marca tiene varias actas). Solo avanzan, nunca retroceden, y queda anotado en la bitácora.

La lógica (servicios, etapas, vencimientos, alertas, orden) está en trabajos_core.py.
"""

import asyncio
import re
import threading
import time
from typing import Optional

import psycopg2.extras
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

import buscador_inpi as bi
import trabajos_core as tc
import trabajos_documentos as td

RE_ACTA = re.compile(r"^\d{4,9}$")
CADA_DETECCION = 600          # segundos entre detecciones automáticas al abrir el tablero
MATRICULAS_FIJAS = {"2906"}   # matrícula de Pame (además de las de Clientes → Ajustes → Matrículas)
ETAPA_PRESENTADA = tc.ETAPA_REG_PUBLICADA   # «Marca publicada» en Registro de marca (ya tiene acta)
_ultima_deteccion = 0.0
_candado_deteccion = threading.Lock()
# Búsqueda en vivo en el INPI (17/12/2026): el escaneo diario (18 hs) tarda hasta un día en traer una solicitud
# recién presentada, así que los registros sin acta se buscan también en vivo en el INPI, en segundo plano, y
# las actas recién cargadas se leen enseguida (sin esperar el seguimiento diario de la cartera).
CADA_VIVO_PRESENTADA = 3600        # registro ya marcado «Marca presentada» (o después): cada 1 hora
CADA_VIVO_OTROS = 6 * 3600         # registro todavía sin presentar: cada 6 horas
CADA_LECTURA_ACTA = 3600           # acta de la cartera todavía sin leer: reintento cada 1 hora
MAX_VIVO_POR_VUELTA = 6
_ultima_vivo: dict = {}            # trabajo_id → time.time() de la última búsqueda en vivo
_ultima_lectura: dict = {}         # acta → time.time() del último intento de lectura
_candado_vivo = threading.Lock()


class TrabajoNuevo(BaseModel):
    cliente_id: int
    marca: str
    servicio: str
    etapa: Optional[int] = 1
    contratacion: Optional[str] = None
    notificacion: Optional[str] = None
    acta: Optional[str] = None
    carpeta_drive: Optional[str] = None
    comprobante: Optional[str] = None
    notas: Optional[str] = None
    responsable: Optional[str] = None
    sin_cargo: Optional[bool] = None
    informe_sobre: Optional[str] = None
    informe_vistas: Optional[int] = None
    informe_oposiciones: Optional[int] = None
    plazo_vista: Optional[str] = None   # "30c" | "10h" | "" (automático)


class TrabajoCambios(BaseModel):
    cliente_id: Optional[int] = None
    marca: Optional[str] = None
    servicio: Optional[str] = None
    etapa: Optional[int] = None
    estado: Optional[str] = None
    contratacion: Optional[str] = None
    notificacion: Optional[str] = None
    acta: Optional[str] = None
    carpeta_drive: Optional[str] = None
    comprobante: Optional[str] = None
    notas: Optional[str] = None
    responsable: Optional[str] = None
    sin_cargo: Optional[bool] = None
    informe_sobre: Optional[str] = None
    informe_vistas: Optional[int] = None
    informe_oposiciones: Optional[int] = None
    plazo_vista: Optional[str] = None   # "30c" | "10h" | "" (automático)


class AccionOponente(BaseModel):
    accion: str                     # contacto | followup | respondio | sin_respuesta | quitar_followup
    fecha: Optional[str] = None     # AAAA-MM-DD; por defecto, hoy


class OrdenColumnas(BaseModel):
    orden: Optional[list[str]] = None


class NotaBitacora(BaseModel):
    texto: str
    fecha: Optional[str] = None


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _texto(v, largo):
    # 01/12/2026: el texto pegado de un PDF o un Word puede traer caracteres de control (como el NUL, \x00) que
    # la base no acepta: la nota daba «Error 500». Se sacan (quedan los saltos de línea y las tabulaciones).
    v = _CONTROL.sub("", v or "").strip()
    return v[:largo] or None


def _url(v):
    v = _texto(v, 2000)
    if v and not re.match(r"^https?://", v, re.I):
        raise HTTPException(status_code=400, detail="El link tiene que empezar con http:// o https://")
    return v


def _fecha(v, campo):
    if v in (None, ""):
        return None
    f = tc.a_fecha(v)
    if not f:
        raise HTTPException(status_code=400, detail=f"Fecha inválida en {campo}")
    return f


def _acta(v):
    v = re.sub(r"\D", "", v or "")
    if not v:
        return None
    if not RE_ACTA.match(v):
        raise HTTPException(status_code=400, detail="Número de acta inválido")
    return v


def _campos(body, parcial):
    enviados = body.model_fields_set if parcial else set(type(body).model_fields)
    out = {}
    if "cliente_id" in enviados and body.cliente_id is not None:
        out["cliente_id"] = int(body.cliente_id)
    if "marca" in enviados and body.marca is not None:
        m = tc.marca_limpia(body.marca)
        if not m:
            raise HTTPException(status_code=400, detail="Falta el nombre de la marca")
        out["marca"] = m[:200]
    if "servicio" in enviados and body.servicio is not None:
        if not tc.servicio(body.servicio):
            raise HTTPException(status_code=400, detail="Servicio desconocido")
        out["servicio"] = body.servicio
    if "etapa" in enviados and body.etapa is not None:
        out["etapa"] = max(0, min(int(body.etapa), 20))
    if "estado" in enviados and getattr(body, "estado", None) is not None:
        if body.estado not in tc.ESTADOS:
            raise HTTPException(status_code=400, detail="Estado inválido")
        out["estado"] = body.estado
    for k in ("contratacion", "notificacion"):
        if k in enviados:
            out[k] = _fecha(getattr(body, k), k)
    if "acta" in enviados:
        # Se pueden cargar varias actas separadas por coma o espacio (30/11/2026): la primera va a «acta» y las
        # demás a «actas_extra» (por ejemplo, un informe avanzado o una oposición que abarca varias clases).
        actas = list(dict.fromkeys(_acta(a) for a in re.split(r"[,;\s/]+", body.acta or "") if re.sub(r"\D", "", a)))
        out["acta"] = actas[0] if actas else None
        out["actas_extra"] = actas[1:] or None
    for k in ("carpeta_drive", "comprobante"):
        if k in enviados:
            out[k] = _url(getattr(body, k))
    if "notas" in enviados:
        out["notas"] = _texto(body.notas, 4000)
    if "responsable" in enviados:
        out["responsable"] = _texto(body.responsable, 60)
    if "sin_cargo" in enviados and body.sin_cargo is not None:
        out["sin_cargo"] = bool(body.sin_cargo)
    if "informe_sobre" in enviados and body.informe_sobre is not None:
        if body.informe_sobre and body.informe_sobre not in tc.INFORME_SOBRE:
            raise HTTPException(status_code=400, detail="El informe avanzado es por una vista o por una oposición")
        out["informe_sobre"] = body.informe_sobre or None
    if "plazo_vista" in enviados and body.plazo_vista is not None:
        if body.plazo_vista and body.plazo_vista not in tc.PLAZOS_VISTA:
            raise HTTPException(status_code=400, detail="Plazo de vista inválido")
        out["plazo_vista"] = body.plazo_vista or None
    for k in ("informe_vistas", "informe_oposiciones"):
        if k in enviados and getattr(body, k) is not None:
            n = int(getattr(body, k))
            if not 0 <= n <= 50:
                raise HTTPException(status_code=400, detail="Cantidad inválida")
            out[k] = n
    return out


class Convertir(BaseModel):
    servicio: str                    # vista | oposicion | desistimiento | registro
    marca: Optional[str] = None      # para registro: el nombre de la marca nueva


# Acta efectiva: la cargada a mano o, si no hay, la marca de la cartera del mismo cliente con
# el mismo nombre (la más reciente). Así el expediente aparece solo para las marcas que ya
# están en Clientes → Marcas.
SQL_LISTA = """
    SELECT t.*, c.nombre AS cliente, c.cuit AS cliente_cuit, c.contacto AS cliente_contacto, c.email AS cliente_email, c.telefono AS cliente_telefono,
           COALESCE(t.acta, cm.acta) AS acta_efectiva, (t.acta IS NULL AND cm.acta IS NOT NULL) AS acta_auto,
           cm.estado_tramite, cm.ultimo_movimiento, cm.ultimo_movimiento_fecha,
           (SELECT mk.vista_plazo FROM marcas mk WHERE t.servicio = 'vista' AND mk.acta = COALESCE(t.acta, cm.acta)
              AND mk.vista_plazo IS NOT NULL LIMIT 1) AS vista_plazo_inpi,
           (SELECT COUNT(*) FROM informes_viabilidad i
             WHERE i.cliente_id = t.cliente_id AND i.archivado_en IS NULL
               AND upper(btrim(i.marca)) = upper(btrim(t.marca))) AS informes
    FROM trabajos t
    JOIN clientes c ON c.id = t.cliente_id
    LEFT JOIN LATERAL (
        SELECT m.acta, m.estado_tramite, m.ultimo_movimiento, m.ultimo_movimiento_fecha
        FROM cartera_marcas m
        WHERE (t.acta IS NOT NULL AND m.acta = t.acta)
           OR (t.acta IS NULL AND m.cliente_id = t.cliente_id AND upper(m.denominacion) = upper(t.marca))
        ORDER BY (m.acta = t.acta) DESC, m.fecha_presentacion DESC NULLS LAST
        LIMIT 1
    ) cm ON true
"""


def crear_router(verificar_login, conexion) -> APIRouter:
    router = APIRouter()

    def rcur(conn):
        return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    def _uno(cur, tid):
        tc.fijar_feriados(cur)   # para los 10 días hábiles de las vistas formales (03/12/2026)
        cur.execute(SQL_LISTA + " WHERE t.id = %s", (tid,))
        t = cur.fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="No existe ese trabajo")
        return tc.completar(dict(t))

    def _matriculas(cur):
        try:
            cur.execute("SELECT matricula FROM cartera_matriculas")
            return MATRICULAS_FIJAS | {str(f["matricula"]) for f in cur.fetchall()}
        except Exception:
            return set(MATRICULAS_FIJAS)

    def _candidatas_db(cur, trabajos):
        """Solicitudes con un nombre parecido en el escaneo diario, en los boletines y en la cartera."""
        patrones = sorted({tc.patron_ilike(t["marca"]) for t in trabajos})
        clientes = sorted({t["cliente_id"] for t in trabajos})
        out = []
        consultas = [
            ("escaneo", """SELECT acta, denominacion, titular, cuit, fecha_presentacion AS fecha,
                                  matricula_agente AS matricula, clase, NULL::int AS cliente_id
                           FROM solicitudes_escaneadas WHERE denominacion ILIKE ANY(%s)""", (patrones,)),
            ("boletin", """SELECT acta, COALESCE(NULLIF(denominacion_inpi, ''), denominacion) AS denominacion, titular, cuit,
                                  fecha_presentacion::date AS fecha, matricula_agente AS matricula, clase, NULL::int AS cliente_id
                           FROM marcas WHERE COALESCE(NULLIF(denominacion_inpi, ''), denominacion) ILIKE ANY(%s)""", (patrones,)),
            ("cartera", """SELECT acta, denominacion, titular, cuit, fecha_presentacion AS fecha,
                                  matricula_agente AS matricula, clase, cliente_id
                           FROM cartera_marcas WHERE cliente_id = ANY(%s)""", (clientes,)),
        ]
        for fuente, sql, val in consultas:
            try:
                cur.execute("SAVEPOINT cand")
                cur.execute(sql, val)
                out += [{**dict(f), "fuente": fuente} for f in cur.fetchall()]
                cur.execute("RELEASE SAVEPOINT cand")
            except Exception as e:   # una tabla que falta no frena las demás
                cur.execute("ROLLBACK TO SAVEPOINT cand")
                print(f"[seguimientos] candidatas de {fuente}: {e}")
        return out

    def _a_cartera(cur, cliente_id, acta, marca, usuario):
        """Suma el acta de un registro a la cartera del cliente (si no está) para que el seguimiento diario
        (scripts/revisar_cartera.py) lea su ubicación y estado en el INPI. Queda pendiente de consultar."""
        try:
            cur.execute("SAVEPOINT a_cartera")
            cur.execute("SELECT 1 FROM cartera_marcas WHERE acta = %s", (acta,))
            if not cur.fetchone():
                import cartera
                cartera.alta_marca_cartera(cur, cliente_id, acta, {"estado_consulta": "pendiente",
                                           "error": "cargada desde Seguimientos, todavía sin consultar"},
                                           usuario, origen_carga="seguimientos")
                cur.execute("UPDATE cartera_marcas SET denominacion = COALESCE(denominacion, %s) WHERE acta = %s",
                            (marca, acta))
            cur.execute("RELEASE SAVEPOINT a_cartera")
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT a_cartera")
            print(f"[seguimientos] acta {acta} a la cartera: {e}")

    def _cartera_de(cur, trabajos):
        clientes = sorted({t["cliente_id"] for t in trabajos})
        actas = sorted({t["acta"] for t in trabajos if t.get("acta")})
        cur.execute(
            """SELECT acta, cliente_id, denominacion, grupo_marca, clase, estado_tramite, fecha_publicacion,
                      ubicacion_actual, ubicacion_fecha, consultado_en
               FROM cartera_marcas WHERE cliente_id = ANY(%s) OR acta = ANY(%s)""", (clientes, actas))
        return cur.fetchall()

    def _sincronizar_registros(cur, solo_id=None):
        """Los registros activos avanzan solos a la etapa que dice el INPI. Nunca retroceden solos, y si alguien
        los vuelve atrás a mano no se los adelanta de nuevo hasta que el INPI muestre una etapa más avanzada
        que la última que aplicó el sistema (etapa_inpi): así no se repite la misma nota en la bitácora."""
        _corregir_boletin(cur)
        _borrar_notas_boletin(cur)
        cond = "servicio = 'registro' AND estado = 'activo'" + (" AND id = %s" if solo_id else "")
        cur.execute(f"SELECT id, cliente_id, marca, acta, etapa, etapa_inpi FROM trabajos WHERE {cond}", (solo_id,) if solo_id else None)
        trabajos = cur.fetchall()
        if not trabajos:
            return
        cartera_filas = _cartera_de(cur, trabajos)
        etapas = tc.POR_ID["registro"]["etapas"]
        for t in trabajos:
            info = tc.etapa_registro(tc.actas_del_trabajo(t, cartera_filas))
            if not (info and info["etapa"]) or info["etapa"] <= (t.get("etapa_inpi") or 0):
                continue
            cur.execute("UPDATE trabajos SET etapa_inpi = %s WHERE id = %s", (info["etapa"], t["id"]))
            if info["etapa"] > (t["etapa"] or 0):
                cur.execute("UPDATE trabajos SET etapa = %s, modificado_en = now(), modificado_por = 'sistema' "
                            "WHERE id = %s AND etapa < %s", (info["etapa"], t["id"], info["etapa"]))
                if cur.rowcount:
                    cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                                (t["id"], tc.hoy_ar(), tc.texto_avance(etapas[info["etapa"] - 1], info)))

    def _sincronizar_tomas(cur, solo_id=None):
        """Vista y oposición: cuando la grilla del expediente muestra que tomamos intervención (desde la
        contratación), la etapa «Toma de intervención» se tilda sola, con una nota. Igual que el registro: no
        retrocede nada y si alguien la vuelve atrás a mano no se vuelve a marcar (etapa_inpi). Las oposiciones
        que presentamos nosotros (alerta_id) no cuentan: ahí el expediente es el de la otra marca."""
        cond = ("servicio = ANY(%s) AND estado = 'activo' AND alerta_id IS NULL "
                "AND COALESCE(etapa, 0) < %s AND COALESCE(etapa_inpi, 0) < %s") + (" AND id = %s" if solo_id else "")
        params = [list(tc.SERVICIOS_TOMA), tc.ETAPA_TOMA, tc.ETAPA_TOMA] + ([solo_id] if solo_id else [])
        cur.execute(f"SELECT id, cliente_id, marca, acta, actas_extra, contratacion FROM trabajos WHERE {cond}", params)
        trabajos = cur.fetchall()
        if not trabajos:
            return
        cartera = _cartera_de(cur, trabajos)
        por_trabajo = {}
        for t in trabajos:
            actas = [a for a in [t.get("acta")] + list(t.get("actas_extra") or []) if a]
            if not actas:   # sin acta cargada: la de la cartera del mismo cliente con el mismo nombre
                actas = [m["acta"] for m in tc.actas_del_trabajo(t, cartera)]
            por_trabajo[t["id"]] = actas
        cur.execute("SELECT acta, grilla_claves FROM cartera_marcas WHERE acta = ANY(%s)",
                    (sorted({a for v in por_trabajo.values() for a in v}),))
        grillas = {r["acta"]: r["grilla_claves"] for r in cur.fetchall()}
        nombre = tc.POR_ID["vista"]["etapas"][tc.ETAPA_TOMA - 1]
        for t in trabajos:
            actas = por_trabajo[t["id"]]
            encontradas = [(f, a) for a in actas for f in [tc.toma_en_grilla(grillas.get(a), t.get("contratacion"))] if f]
            if not encontradas:
                continue
            fecha, acta = min(encontradas)
            cur.execute("UPDATE trabajos SET etapa = %s, etapa_inpi = %s, modificado_en = now(), modificado_por = 'sistema' "
                        "WHERE id = %s AND COALESCE(etapa, 0) < %s", (tc.ETAPA_TOMA, tc.ETAPA_TOMA, t["id"], tc.ETAPA_TOMA))
            if cur.rowcount:
                cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                            (t["id"], tc.hoy_ar(), f"Etapa actualizada sola según el INPI: «{nombre}» (se tomó intervención "
                             f"el {fecha.strftime('%d/%m/%Y')} en el acta {acta})."))

    def _borrar_notas_boletin(cur):
        """Una sola vez (24/11/2026), después de _corregir_boletin: borra las notas automáticas «Etapa actualizada
        sola según el INPI: «Marca en boletín»…» de los registros que NO están en boletín (quedaron del error del
        sector Publicación). Las notas del equipo no se tocan."""
        cur.execute("INSERT INTO trabajos_migraciones (nombre) VALUES ('registro-boletin-notas-2026-11-24') ON CONFLICT DO NOTHING")
        if not cur.rowcount:
            return
        cur.execute("""DELETE FROM trabajos_bitacora b USING trabajos t
                       WHERE b.trabajo_id = t.id AND b.usuario = 'sistema' AND t.servicio = 'registro' AND t.etapa < %s
                         AND b.texto LIKE %s""",
                    (tc.ETAPA_REG_BOLETIN, "Etapa actualizada sola según el INPI: «Marca en boletín»%"))

    def _corregir_boletin(cur):
        """Una sola vez (24/11/2026): hasta ahora el sector «Publicación» del INPI se tomaba como «Marca en
        boletín». Los registros que el sistema pasó a boletín sin que la marca haya salido vuelven a la etapa
        que corresponde, con una nota; y se borran las notas automáticas repetidas (quedó una por cada vez que
        alguien lo volvió atrás a mano y el sistema lo adelantó de nuevo)."""
        cur.execute("INSERT INTO trabajos_migraciones (nombre) VALUES ('registro-boletin-2026-11-24') ON CONFLICT DO NOTHING")
        if not cur.rowcount:
            return
        cur.execute("""DELETE FROM trabajos_bitacora b USING trabajos_bitacora o
                       WHERE b.usuario = 'sistema' AND o.usuario = 'sistema' AND b.trabajo_id = o.trabajo_id
                         AND b.texto = o.texto AND b.texto LIKE 'Etapa actualizada sola según el INPI%%' AND b.id > o.id""")
        cur.execute("SELECT id, cliente_id, marca, acta, etapa FROM trabajos "
                    "WHERE servicio = 'registro' AND estado = 'activo' AND modificado_por = 'sistema' AND etapa = %s",
                    (tc.ETAPA_REG_BOLETIN,))
        trabajos = cur.fetchall()
        if not trabajos:
            return
        cartera_filas = _cartera_de(cur, trabajos)
        etapas = tc.POR_ID["registro"]["etapas"]
        for t in trabajos:
            info = tc.etapa_registro(tc.actas_del_trabajo(t, cartera_filas))
            if info and info["etapa"] and info["etapa"] < t["etapa"]:
                cur.execute("UPDATE trabajos SET etapa = %s, etapa_inpi = %s, modificado_en = now(), modificado_por = 'sistema' "
                            "WHERE id = %s", (info["etapa"], info["etapa"], t["id"]))
                cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                            (t["id"], tc.hoy_ar(), f"Etapa corregida: vuelve a «{etapas[info['etapa'] - 1]}». La marca todavía no "
                             "salió en el boletín según el INPI (estar en el sector Publicación es esperar la publicación, no haber salido)."))

    SQL_PUBLICACION = """(SELECT CASE WHEN m.boletin IS NULL THEN m.fecha_publicacion
                                      ELSE COALESCE(m.fecha_publicacion, b.fecha, b.procesado_en::date) END
                            FROM marcas m LEFT JOIN boletines b ON b.numero = m.boletin WHERE m.acta = %s)"""

    def _sincronizar_oposiciones(cur, solo_id=None):
        """Oposiciones que presentamos nosotros sin plazo todavía: cuando la marca nueva sale en el boletín,
        el plazo para presentarla (30 días corridos) se completa solo y queda en la bitácora."""
        cond = "alerta_id IS NOT NULL AND plazo_presentar IS NULL AND estado = 'activo'" + (" AND id = %s" if solo_id else "")
        cur.execute(f"SELECT id, acta_contraria, contraparte FROM trabajos WHERE {cond}", (solo_id,) if solo_id else None)
        for t in cur.fetchall():
            cur.execute("SELECT " + SQL_PUBLICACION + " AS pub", (t["acta_contraria"],))
            pub = (cur.fetchone() or {}).get("pub")
            plazo = tc.plazo_para_oponerse(pub)
            if plazo:
                cur.execute("UPDATE trabajos SET plazo_presentar = %s, modificado_en = now(), modificado_por = 'sistema' "
                            "WHERE id = %s AND plazo_presentar IS NULL", (plazo, t["id"]))
                cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                            (t["id"], tc.hoy_ar(), f"«{t['contraparte'] or 'La marca'}» salió publicada el "
                             f"{tc.a_fecha(pub).strftime('%d/%m/%Y')}: hay tiempo para presentar la oposición hasta el "
                             f"{plazo.strftime('%d/%m/%Y')}."))

    def _sincronizar_seguro(conn, cur, solo_id=None):
        try:
            cur.execute("SAVEPOINT sinc")
            _sincronizar_registros(cur, solo_id)
            _sincronizar_tomas(cur, solo_id)
            _sincronizar_oposiciones(cur, solo_id)
            cur.execute("RELEASE SAVEPOINT sinc")
            conn.commit()
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT sinc")
            print(f"[seguimientos] etapas según el INPI: {e}")

    def _asignar(cur, t, elegida, evaluadas, origen):
        texto = tc.texto_deteccion(elegida, evaluadas, origen)
        cur.execute(
            "UPDATE trabajos SET acta = %s, etapa = CASE WHEN servicio = 'registro' AND etapa < %s THEN %s ELSE etapa END, "
            "modificado_en = now(), modificado_por = 'sistema' WHERE id = %s AND acta IS NULL",
            (elegida["acta"], ETAPA_PRESENTADA, ETAPA_PRESENTADA, t["id"]))
        if cur.rowcount:
            cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                        (t["id"], tc.hoy_ar(), texto))
            if t.get("servicio") == "registro":
                _a_cartera(cur, t["cliente_id"], elegida["acta"], t["marca"], "sistema")
                _leer_pronto([elegida["acta"]])
        return texto

    def _detectar(cur, solo_id=None):
        """Busca en la base el acta de los trabajos activos sin acta. Devuelve {id: (elegida, evaluadas, texto)}."""
        cond = ("t.acta IS NULL AND t.estado = 'activo' AND t.servicio NOT IN ('vista', 'oposicion', 'desistimiento')"
                + (" AND t.id = %s" if solo_id else ""))
        cur.execute(f"SELECT t.id, t.marca, t.servicio, t.contratacion, t.cliente_id, c.nombre AS cliente_nombre, c.cuit AS cliente_cuit "
                    f"FROM trabajos t JOIN clientes c ON c.id = t.cliente_id WHERE {cond}", (solo_id,) if solo_id else None)
        trabajos = cur.fetchall()
        if not trabajos:
            return {}
        candidatas = _candidatas_db(cur, trabajos)
        matriculas = _matriculas(cur)
        res = {}
        for t in trabajos:
            suyas = [c for c in candidatas if c["fuente"] != "cartera" or c.get("cliente_id") == t["cliente_id"]]
            cliente = {"nombre": t["cliente_nombre"], "cuit": t["cliente_cuit"]}
            elegida, evaluadas = tc.elegir_acta(t, suyas, cliente, matriculas)
            texto = _asignar(cur, t, elegida, evaluadas, "escaneo diario del INPI y base del panel") if elegida else None
            res[t["id"]] = (elegida, evaluadas, texto)
        return res

    def _solicitudes_cliente(cur, cliente):
        """Todas las solicitudes del cliente que conoce el panel, fusionadas por acta: base de leads `marcas`
        (boletines y pre-boletín) y `solicitudes_escaneadas` (todo lo que entra al INPI, con o sin agente)
        por su CUIT o su nombre como titular, y su cartera (Clientes → Marcas)."""
        # Además del CUIT y el nombre de la ficha, se usan el CUIT y el titular tal como figuran en el INPI en
        # las marcas que el cliente ya tiene en la cartera (el INPI suele escribir «APELLIDO NOMBRE»).
        cur.execute("SELECT acta, cuit, titular FROM cartera_marcas WHERE cliente_id = %s", (cliente["id"],))
        cart = cur.fetchall()
        de_cartera = [f["acta"] for f in cart]
        cuits = sorted({re.sub(r"\D", "", c or "") for c in [cliente.get("cuit"), *(f["cuit"] for f in cart)]} - {""})
        nombres = sorted({x for n in [cliente.get("nombre"), *(f["titular"] for f in cart)] if n
                          for x in ((n or "").strip().upper(), tc.comparable(n))} - {""})
        por_titular = """(regexp_replace(COALESCE(cuit, ''), '\\D', '', 'g') = ANY(%s)
                          OR upper(btrim(titular)) = ANY(%s) OR acta = ANY(%s))"""
        val = (cuits, nombres, de_cartera)
        consultas = [
            (f"""SELECT acta, COALESCE(NULLIF(denominacion_inpi, ''), denominacion) AS denominacion, clase, tipo, titular, cuit,
                        tuvo_vista, vista_fecha_notificacion, tuvo_oposicion, oposicion_fecha_notificacion,
                        'boletin' AS fuente
                 FROM marcas WHERE {por_titular}""", val),
            (f"""SELECT acta, denominacion, clase, tipo, titular, cuit, fecha_presentacion, 'escaneo' AS fuente
                 FROM solicitudes_escaneadas WHERE {por_titular}""", val),
            ("""SELECT acta, denominacion, clase, tipo, titular, cuit, fecha_presentacion, estado_tramite, tuvo_oposicion,
                       detalle_oposicion, ultimo_movimiento, ultimo_movimiento_fecha, 'cartera' AS fuente
                FROM cartera_marcas WHERE cliente_id = %s""", (cliente["id"],)),
        ]
        filas = []
        for sql, v in consultas:
            try:
                cur.execute("SAVEPOINT sol")
                cur.execute(sql, v)
                filas += [dict(f) for f in cur.fetchall()]
                cur.execute("RELEASE SAVEPOINT sol")
            except Exception as e:
                cur.execute("ROLLBACK TO SAVEPOINT sol")
                print(f"[seguimientos] solicitudes del cliente: {e}")
        return tc.fusionar_solicitudes(filas)

    def _detectar_conflictos(cur, solo_id=None):
        """Vista y oposición: las actas son las del cliente con vista u oposición. {id: (elegidas, del_tipo, texto)}
        - sin acta: se cargan las de mismo nombre (o la única con ese problema) y la notificación si falta;
        - con acta pero SIN el problema (por ejemplo cargada desde la planilla con otra clase de la marca):
          si otra solicitud del mismo nombre lo tiene, pasa a ser el acta principal y la anterior queda en
          «También»."""
        # (las oposiciones que presentamos nosotros, creadas desde una alerta, no: su acta es la marca del cliente)
        cond = ("t.estado = 'activo' AND t.servicio IN ('vista', 'oposicion', 'informe_avanzado') AND t.alerta_id IS NULL"
                + (" AND t.id = %s" if solo_id else ""))
        cur.execute(f"SELECT t.id, t.marca, t.servicio, t.notificacion, t.acta, t.actas_extra, t.cliente_id, c.nombre, c.cuit "
                    f"FROM trabajos t JOIN clientes c ON c.id = t.cliente_id WHERE {cond}", (solo_id,) if solo_id else None)
        res = {}
        for t in cur.fetchall():
            sol = _solicitudes_cliente(cur, {"id": t["cliente_id"], "nombre": t["nombre"], "cuit": t["cuit"]})
            elegidas, motivo, del_tipo = tc.elegir_actas_conflicto(t, sol)
            texto = None
            prob = sorted({str(c["acta"]) for c in del_tipo})
            cur.execute("UPDATE trabajos SET actas_problema = %s WHERE id = %s AND actas_problema IS DISTINCT FROM %s",
                        (prob or None, t["id"], prob or None))
            if t["acta"]:
                con_problema = {c["acta"] for c in del_tipo}
                if motivo == "mismo nombre de marca" and t["acta"] not in con_problema:
                    otras = [a for a in [t["acta"], *(t["actas_extra"] or [])] if a not in {c["acta"] for c in elegidas}]
                    extra = [c["acta"] for c in elegidas[1:]] + otras
                    notif = tc.notificacion_de(elegidas, t["servicio"])
                    que = tc.que_problema(t["servicio"])
                    texto = (f"Acta principal cambiada sola a {elegidas[0]['acta']}: es la solicitud de «{t['marca']}» con {que}. "
                             f"La {t['acta']} queda entre las otras solicitudes de la marca.")
                    cur.execute("UPDATE trabajos SET acta = %s, actas_extra = %s, notificacion = COALESCE(notificacion, %s), "
                                "modificado_en = now(), modificado_por = 'sistema' WHERE id = %s AND acta = %s",
                                (elegidas[0]["acta"], extra or None, notif, t["id"], t["acta"]))
                    if cur.rowcount:
                        cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                                    (t["id"], tc.hoy_ar(), texto))
                        _a_cartera(cur, t["cliente_id"], elegidas[0]["acta"], t["marca"], "sistema")
                else:
                    # 30/11/2026: las otras solicitudes de la misma marca con el mismo problema se suman solas
                    faltan = tc.actas_faltantes(t, sol)
                    if faltan:
                        extra = list(t["actas_extra"] or []) + [c["acta"] for c in faltan]
                        cur.execute("UPDATE trabajos SET actas_extra = %s, modificado_en = now(), modificado_por = 'sistema' "
                                    "WHERE id = %s AND actas_extra IS NOT DISTINCT FROM %s", (extra, t["id"], t["actas_extra"]))
                        if cur.rowcount:
                            lista = ", ".join(c["acta"] + (f" (cl. {c['clase']})" if c.get("clase") else "") for c in faltan)
                            texto = (f"Acta{'s' if len(faltan) > 1 else ''} {lista} sumada{'s' if len(faltan) > 1 else ''} sola{'s' if len(faltan) > 1 else ''}: "
                                     f"{'son' if len(faltan) > 1 else 'es'} de «{t['marca']}» y también {'tienen' if len(faltan) > 1 else 'tiene'} {tc.que_problema(t['servicio'])}.")
                            cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                                        (t["id"], tc.hoy_ar(), texto))
                            for c in faltan:
                                _a_cartera(cur, t["cliente_id"], c["acta"], t["marca"], "sistema")
                res[t["id"]] = (elegidas, del_tipo, texto)
                continue
            if elegidas:
                notif = tc.notificacion_de(elegidas, t["servicio"])
                texto = tc.texto_conflicto(elegidas, motivo, t["servicio"], notif if not t["notificacion"] else None)
                cur.execute(
                    "UPDATE trabajos SET acta = %s, actas_extra = %s, notificacion = COALESCE(notificacion, %s), "
                    "modificado_en = now(), modificado_por = 'sistema' WHERE id = %s AND acta IS NULL",
                    (elegidas[0]["acta"], [c["acta"] for c in elegidas[1:]] or None, notif, t["id"]))
                if cur.rowcount:
                    cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                                (t["id"], tc.hoy_ar(), texto))
                    _a_cartera(cur, t["cliente_id"], elegidas[0]["acta"], t["marca"], "sistema")
            res[t["id"]] = (elegidas, del_tipo, texto)
        return res

    def _detectar_desistimientos(cur, solo_id=None, en_vivo=False):
        """Desistimiento: la marca ya existe, el acta es una solicitud del cliente. {id: (elegidas, candidatas, texto)}.
        en_vivo: si en la base no aparece, también se busca en el INPI por denominación (botón de la ficha)."""
        cond = ("t.acta IS NULL AND t.estado = 'activo' AND t.servicio = 'desistimiento'"
                + (" AND t.id = %s" if solo_id else ""))
        cur.execute(f"SELECT t.id, t.marca, t.servicio, t.cliente_id, c.nombre, c.cuit "
                    f"FROM trabajos t JOIN clientes c ON c.id = t.cliente_id WHERE {cond}", (solo_id,) if solo_id else None)
        res = {}
        for t in cur.fetchall():
            cliente = {"id": t["cliente_id"], "nombre": t["nombre"], "cuit": t["cuit"]}
            sol = _solicitudes_cliente(cur, cliente)
            elegidas, motivo, cands = tc.elegir_actas_desistimiento(t, sol, cliente)
            if not elegidas and en_vivo:
                r = bi.buscar_avanzada({"denominacion": t["marca"], "limit": 100})   # puede tirar BuscadorError
                inpi = [{"acta": f.get("acta"), "denominacion": f.get("denominacion"), "titular": f.get("titulares"),
                         "cuit": f.get("cuit"), "fecha": f.get("fecha_ingreso"), "clase": f.get("clase"),
                         "estado": f.get("estado"), "fuente": "inpi"} for f in r.get("filas") or []]
                elegidas, motivo, cands = tc.elegir_actas_desistimiento(t, sol, cliente, inpi)
                if not elegidas:
                    nombre = tc.comparable(t["marca"])
                    cands = cands + [c for c in inpi if tc.comparable(c.get("denominacion")) == nombre]
            texto = None
            if elegidas:
                texto = tc.texto_desistimiento(elegidas, motivo)
                cur.execute("UPDATE trabajos SET acta = %s, actas_extra = %s, modificado_en = now(), modificado_por = 'sistema' "
                            "WHERE id = %s AND acta IS NULL",
                            (elegidas[0]["acta"], [c["acta"] for c in elegidas[1:]] or None, t["id"]))
                if cur.rowcount:
                    cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, 'sistema')",
                                (t["id"], tc.hoy_ar(), texto))
                    for c in elegidas:
                        _a_cartera(cur, t["cliente_id"], c["acta"], t["marca"], "sistema")
            res[t["id"]] = (elegidas, cands, texto)
        return res

    def _buscar_registro_en_inpi(cur, t, evaluadas_db=()):
        """Busca en vivo en el INPI (por denominación, desde poco antes de la contratación) la solicitud de un
        registro sin acta. → (elegida, evaluadas, texto). Levanta bi.BuscadorError si el INPI no responde."""
        contr = tc.a_fecha(t.get("contratacion"))
        desde = (contr - tc._dt.timedelta(days=tc.DIAS_ANTES_CONTRATACION)).isoformat() if contr else ""
        r = bi.buscar_avanzada({"denominacion": t["marca"], "ingreso_desde": desde, "limit": 100})
        cand = [{"acta": f.get("acta"), "denominacion": f.get("denominacion"), "titular": f.get("titulares"),
                 "cuit": f.get("cuit"), "fecha": f.get("fecha_ingreso"), "clase": f.get("clase"),
                 "estado": f.get("estado"), "fuente": "inpi"} for f in r.get("filas") or []]
        cur.execute("SELECT nombre, cuit FROM clientes WHERE id = %s", (t["cliente_id"],))
        cliente = cur.fetchone() or {}
        elegida, evaluadas = tc.elegir_acta(t, cand + list(evaluadas_db), cliente, _matriculas(cur))
        texto = _asignar(cur, t, elegida, evaluadas, "búsqueda en el INPI") if elegida else None
        return elegida, evaluadas, texto

    def _leer_acta(acta):
        """Lee ahora el expediente en el INPI y lo guarda en la cartera (lo mismo que «↻ Actualizar INPI»). Si
        el expediente todavía no se puede leer (solicitud de ayer), al menos completa denominación, clase y tipo
        con el webservice, para que las plantillas de mail los tengan."""
        import cartera
        import inpi_lead
        _ultima_lectura[acta] = time.time()
        try:
            info = inpi_lead.consultar_expediente(acta)
        except Exception as e:
            info = {"estado_consulta": "error", "error": str(e)}
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("SELECT denominacion, clase, tipo FROM cartera_marcas WHERE acta = %s", (acta,))
            fila = cur.fetchone()
            if not fila:
                return False
            if info.get("estado_consulta") == "ok":
                cartera.aplicar_expediente(cur, acta, info)
                conn.commit()
                return True
            conn.rollback()
        if fila.get("clase") and fila.get("tipo"):
            return False
        try:
            filas = inpi_lead.consultar_denominacion_ws(fila.get("denominacion") or "")["filas"] if fila.get("denominacion") else []
        except Exception as e:
            print(f"[seguimientos] webservice para el acta {acta}: {e}")
            return False
        r = next((f for f in filas if re.sub(r"\D", "", f.get("Acta") or "") == acta), None)
        if not r:
            return False
        clase = re.sub(r"\D", "", r.get("Clase") or "")
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("""UPDATE cartera_marcas SET denominacion = COALESCE(denominacion, %s),
                               clase = COALESCE(clase, %s), tipo = COALESCE(tipo, %s) WHERE acta = %s""",
                        ((r.get("Denominacion") or "").strip() or None, int(clase) if clase else None,
                         (r.get("Tipo_Marca") or "").strip() or None, acta))
            conn.commit()
        return False

    def _leer_pronto(actas, espera=4):
        """En segundo plano, apenas se confirma lo que cargó la acta (por eso la pequeña espera)."""
        actas = [a for a in dict.fromkeys(actas) if a]
        if not actas:
            return
        def correr():
            time.sleep(espera)
            for a in actas:
                try:
                    _leer_acta(a)
                except Exception as e:
                    print(f"[seguimientos] lectura del acta {a}: {e}")
        threading.Thread(target=correr, daemon=True).start()

    def _inpi_en_vivo():
        """Segundo plano, al abrir el tablero: (1) busca en vivo en el INPI los registros activos sin acta y (2) lee
        las actas de registros activos que siguen «Pendiente de leer en el INPI»."""
        if not _candado_vivo.acquire(blocking=False):
            return
        try:
            ahora = time.time()
            with conexion() as conn, rcur(conn) as cur:
                cur.execute("""SELECT t.id, t.etapa FROM trabajos t
                               WHERE t.servicio = 'registro' AND t.estado = 'activo' AND t.acta IS NULL
                               ORDER BY t.etapa DESC, t.id DESC""")
                sin_acta = [f["id"] for f in cur.fetchall()
                            if ahora - _ultima_vivo.get(f["id"], 0) >= (CADA_VIVO_PRESENTADA if (f["etapa"] or 0) >= tc.ETAPA_REG_PRESENTADA
                                                                       else CADA_VIVO_OTROS)][:MAX_VIVO_POR_VUELTA]
                cur.execute("""SELECT DISTINCT cm.acta FROM cartera_marcas cm JOIN trabajos t
                                 ON t.servicio = 'registro' AND t.estado = 'activo'
                                AND (cm.acta = t.acta OR cm.acta = ANY(COALESCE(t.actas_extra, ARRAY[]::text[])))
                               WHERE cm.consultado_en IS NULL""")
                sin_leer = [f["acta"] for f in cur.fetchall()
                            if ahora - _ultima_lectura.get(f["acta"], 0) >= CADA_LECTURA_ACTA][:MAX_VIVO_POR_VUELTA]
            nuevas = []
            for tid in sin_acta:
                _ultima_vivo[tid] = time.time()
                try:
                    with conexion() as conn, rcur(conn) as cur:
                        t = _uno(cur, tid)
                        if t.get("acta"):
                            continue
                        elegida, _, _ = _buscar_registro_en_inpi(cur, t)
                        conn.commit()
                        if elegida:
                            nuevas.append(elegida["acta"])
                except Exception as e:
                    print(f"[seguimientos] búsqueda en vivo del trabajo {tid}: {e}")
            for a in list(dict.fromkeys(nuevas + sin_leer)):
                try:
                    _leer_acta(a)
                except Exception as e:
                    print(f"[seguimientos] lectura del acta {a}: {e}")
        finally:
            _candado_vivo.release()

    def _deteccion_periodica(conn, cur):
        global _ultima_deteccion
        if time.time() - _ultima_deteccion < CADA_DETECCION or not _candado_deteccion.acquire(blocking=False):
            return
        try:
            _ultima_deteccion = time.time()
            _detectar(cur)
            _detectar_conflictos(cur)
            _detectar_desistimientos(cur)
            conn.commit()
        except Exception as e:
            conn.rollback()
            print(f"[seguimientos] detección de actas: {e}")
        finally:
            _candado_deteccion.release()
        threading.Thread(target=_inpi_en_vivo, daemon=True).start()

    @router.post("/api/trabajos/desde-alerta/{alerta_id}")
    def desde_alerta(alerta_id: int, usuario: str = Depends(verificar_login)):
        """«Hay que oponer» en una alerta de vigilancia: la alerta pasa a «Oponer» y se crea (una sola vez) el
        trabajo en «Oposición + negociación», con la marca del cliente, la marca nueva a la que nos oponemos y el
        plazo para presentar la oposición (30 días corridos desde su publicación)."""
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("SELECT id FROM trabajos WHERE alerta_id = %s", (alerta_id,))
            ya = cur.fetchone()
            cur.execute(
                f"""SELECT a.id, a.cliente_id, a.acta_cliente, a.acta_nueva, a.denominacion_nueva, a.clase_nueva,
                          cm.denominacion AS denominacion_cliente, cm.cliente_id AS cliente_marca,
                          {SQL_PUBLICACION.replace('%s', 'a.acta_nueva')} AS publicacion
                   FROM vigilancia_alertas a LEFT JOIN cartera_marcas cm ON cm.acta = a.acta_cliente
                   WHERE a.id = %s""", (alerta_id,))
            a = cur.fetchone()
            if not a:
                raise HTTPException(status_code=404, detail="No existe esa alerta")
            cur.execute("UPDATE vigilancia_alertas SET estado = 'oponer', decidido_por = %s, decidido_en = now() "
                        "WHERE id = %s AND estado <> 'oponer'", (usuario, alerta_id))
            if ya:
                conn.commit()
                return {"id": ya["id"], "creado": False}
            cliente_id = a["cliente_id"] or a["cliente_marca"]
            if not cliente_id:
                raise HTTPException(status_code=400, detail="La alerta no tiene cliente")
            plazo = tc.plazo_para_oponerse(a["publicacion"])
            marca = a["denominacion_cliente"] or "(marca del cliente)"
            cur.execute(
                """INSERT INTO trabajos (cliente_id, marca, servicio, acta, etapa, estado, contratacion, alerta_id,
                                         acta_contraria, contraparte, plazo_presentar, alta_por, modificado_por)
                   VALUES (%s, %s, 'oposicion', %s, 0, 'activo', %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (cliente_id, marca, a["acta_cliente"], tc.hoy_ar(), alerta_id, a["acta_nueva"],
                 a["denominacion_nueva"], plazo, usuario, usuario))
            tid = cur.fetchone()["id"]
            texto = (f"Creado desde una alerta de vigilancia: nos oponemos a «{a['denominacion_nueva'] or 'marca sin nombre'}» "
                     f"(clase {a['clase_nueva'] if a['clase_nueva'] is not None else '?'}, acta {a['acta_nueva']}). "
                     + (f"Plazo para presentar la oposición: hasta el {plazo.strftime('%d/%m/%Y')}."
                        if plazo else "Todavía no salió publicada: el plazo de 30 días empieza con la publicación."))
            cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, %s)",
                        (tid, tc.hoy_ar(), texto, usuario))
            conn.commit()
        return {"id": tid, "creado": True}

    @router.get("/api/trabajos")
    def listar(estado: str = "activo", q: str = "", usuario: str = Depends(verificar_login)):
        cond, val = [], []
        if estado in tc.ESTADOS:
            cond.append("t.estado = %s"); val.append(estado)
        if q.strip():
            like = f"%{q.strip()}%"
            cond.append("(t.marca ILIKE %s OR c.nombre ILIKE %s OR COALESCE(t.acta, '') = %s OR COALESCE(t.notas, '') ILIKE %s)")
            val += [like, like, q.strip(), like]
        donde = (" WHERE " + " AND ".join(cond)) if cond else ""
        with conexion() as conn, rcur(conn) as cur:
            _deteccion_periodica(conn, cur)
            _sincronizar_seguro(conn, cur)
            tc.fijar_feriados(cur)
            cur.execute(SQL_LISTA + donde, val)
            hoy = tc.hoy_ar()
            filas = tc.ordenar([tc.completar(dict(f), hoy) for f in cur.fetchall()])
            _resultados_inpi(cur, filas)
            cur.execute("SELECT estado, COUNT(*) AS n FROM trabajos GROUP BY estado")
            cuentas = {f["estado"]: f["n"] for f in cur.fetchall()}
            vigilancia = _clientes_con_vigilancia(cur, q)
            orden = _orden_columnas(cur, usuario)
            followups = _followups(cur, q)
        return {"hoy": hoy, "servicios": tc.ordenar_servicios([tc.COLUMNA_FOLLOWUPS] + tc.servicios_publicos(), orden),
                "orden_personal": bool(orden), "trabajos": filas, "followups": followups,
                "cuentas": cuentas, "notion_procesos": tc.NOTION_PROCESOS, "vigilancia": vigilancia}

    # ── Follow ups (30/11/2026): una tarjeta por reunión o llamada del Calendario ─────────────────────────────
    def _followups(cur, q=""):
        try:
            import datetime as _dt
            import calendario_core as cal
            cur.execute("SAVEPOINT fu")
            cur.execute("""CREATE TABLE IF NOT EXISTS seguimiento_followups (
                               evento_id BIGINT PRIMARY KEY REFERENCES calendario_eventos(id) ON DELETE CASCADE,
                               hecho_por TEXT, hecho_en TIMESTAMPTZ NOT NULL DEFAULT now())""")
            ahora = _dt.datetime.now(cal.TZ)
            eventos = cal.listar_eventos(cur, ahora.date() - _dt.timedelta(days=tc.FOLLOWUPS_DIAS_ATRAS),
                                         ahora.date() + _dt.timedelta(days=tc.FOLLOWUPS_DIAS_ADELANTE))
            _tabla_followups_manuales(cur)
            cur.execute("SELECT evento_id FROM seguimiento_followups")
            hechos = {f["evento_id"] for f in cur.fetchall()}
            cur.execute("SELECT evento_id, pospuesto_a FROM seguimiento_followups_pospuestos")
            pospuestos = {f["evento_id"]: f["pospuesto_a"] for f in cur.fetchall()}
            cur.execute("SELECT * FROM seguimiento_followups_manuales WHERE hecho_en IS NULL ORDER BY fecha, id")
            manuales = cur.fetchall()
            cur.execute("RELEASE SAVEPOINT fu")
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT fu")
            print(f"[seguimientos] follow ups: {e}")
            return []
        tarjetas = tc.ordenar_followups(tc.tarjetas_followup(eventos, hechos, ahora, pospuestos)
                                        + tc.tarjetas_followup_manuales(manuales, ahora.date()))
        # Los informes del lead o del cliente de cada reunión (los de esas marcas primero), para tenerlos a mano.
        claves = list({t["clave"] for t in tarjetas if t.get("clave")})
        clientes = list({t["cliente_id"] for t in tarjetas if t.get("cliente_id")})
        if claves or clientes:
            try:
                cur.execute("SAVEPOINT fu_inf")
                cur.execute("""SELECT id, tipo, marca, lead_clave, cliente_id, compartir, generado_en FROM informes_viabilidad
                               WHERE archivado_en IS NULL AND tipo <> 'interno'
                                 AND (lead_clave = ANY(%s) OR cliente_id = ANY(%s))""", (claves, clientes))
                tc.vincular_informes(tarjetas, cur.fetchall())
                cur.execute("RELEASE SAVEPOINT fu_inf")
            except Exception as e:
                cur.execute("ROLLBACK TO SAVEPOINT fu_inf")
                print(f"[seguimientos] informes de follow ups: {e}")
        if q.strip():
            qq = q.strip().lower()
            tarjetas = [t for t in tarjetas if qq in " ".join([t["titulo"], t["quien"], *t["marcas"], *t["actas"]]).lower()]
        return tarjetas

    # ── Follow ups a mano (30/11/2026): una llamada espontánea, creada desde un informe, un lead o un cliente ──
    def _tabla_followups_manuales(cur):
        cur.execute("""CREATE TABLE IF NOT EXISTS seguimiento_followups_manuales (
                           id          BIGSERIAL PRIMARY KEY,
                           informe_id  INTEGER,
                           lead_clave  TEXT,
                           cliente_id  INTEGER,
                           quien       TEXT,
                           marca       TEXT,
                           fecha       DATE NOT NULL,
                           nota        TEXT,
                           creado_por  TEXT,
                           creado_en   TIMESTAMPTZ NOT NULL DEFAULT now(),
                           hecho_por   TEXT,
                           hecho_en    TIMESTAMPTZ)""")
        cur.execute("ALTER TABLE seguimiento_followups_manuales ADD COLUMN IF NOT EXISTS pospuesto_a DATE")
        cur.execute("ALTER TABLE seguimiento_followups_manuales ADD COLUMN IF NOT EXISTS nota_cliente_id BIGINT")
        cur.execute("ALTER TABLE seguimiento_followups_manuales ADD COLUMN IF NOT EXISTS actividad_id BIGINT")
        # Los de las reuniones del Calendario: hecho (con la nota que dejó en el cliente o el lead) y pospuestos.
        cur.execute("""CREATE TABLE IF NOT EXISTS seguimiento_followups (
                           evento_id BIGINT PRIMARY KEY REFERENCES calendario_eventos(id) ON DELETE CASCADE,
                           hecho_por TEXT, hecho_en TIMESTAMPTZ NOT NULL DEFAULT now())""")
        cur.execute("ALTER TABLE seguimiento_followups ADD COLUMN IF NOT EXISTS nota_cliente_id BIGINT")
        cur.execute("ALTER TABLE seguimiento_followups ADD COLUMN IF NOT EXISTS actividad_id BIGINT")
        cur.execute("""CREATE TABLE IF NOT EXISTS seguimiento_followups_pospuestos (
                           evento_id    BIGINT PRIMARY KEY REFERENCES calendario_eventos(id) ON DELETE CASCADE,
                           pospuesto_a  DATE NOT NULL,
                           pospuesto_por TEXT,
                           pospuesto_en TIMESTAMPTZ NOT NULL DEFAULT now())""")

    def _hoy():
        import datetime as _dt
        import calendario_core as cal
        return _dt.datetime.now(cal.TZ).date()

    def _fecha_fu(texto, defecto=None):   # (no pisar el _fecha del módulo: rompía las notas, 01/12/2026)
        import datetime as _dt
        if not texto:
            return defecto
        try:
            return _dt.date.fromisoformat(str(texto)[:10])
        except ValueError:
            raise HTTPException(status_code=400, detail="Fecha inválida")

    def _id_followup(fid: str):
        """«m12» → ("manual", 12); «345» → ("evento", 345)."""
        s = str(fid or "").strip()
        try:
            return ("manual", int(s[1:])) if s.startswith("m") else ("evento", int(s))
        except ValueError:
            raise HTTPException(status_code=400, detail="Follow-up inválido")

    class FollowupManual(BaseModel):
        informe_id: Optional[int] = None
        cliente_id: Optional[int] = None
        lead_clave: Optional[str] = None
        quien: Optional[str] = None     # nombre del lead (si no hay cliente ni informe)
        marca: Optional[str] = None
        fecha: Optional[str] = None     # día de la llamada (por defecto, hoy)
        nota: Optional[str] = None

    @router.post("/api/trabajos-followups")
    def followup_crear(body: FollowupManual, usuario: str = Depends(verificar_login)):
        """Crea un follow-up en la columna Follow ups: desde un informe (la persona y la marca del informe), desde la
        ficha de un cliente o desde la de un lead."""
        fecha = _fecha_fu(body.fecha, _hoy())
        with conexion() as conn, rcur(conn) as cur:
            informe_id, cliente_id, clave = body.informe_id, body.cliente_id, (body.lead_clave or "").strip() or None
            marca, quien = (body.marca or "").strip() or None, (body.quien or "").strip()
            if informe_id:
                cur.execute("SELECT id, marca, cliente_id, lead_clave, lead_nombre FROM informes_viabilidad WHERE id = %s",
                            (informe_id,))
                inf = cur.fetchone()
                if not inf:
                    raise HTTPException(status_code=404, detail="No existe ese informe")
                cliente_id, clave = inf.get("cliente_id"), inf.get("lead_clave")
                marca = marca or inf.get("marca")
                quien = inf.get("lead_nombre") or inf.get("lead_clave") or quien
            if not cliente_id and not clave:
                raise HTTPException(status_code=400, detail="Falta de quién es el follow-up (cliente o lead)")
            if cliente_id:
                cur.execute("SELECT nombre FROM clientes WHERE id = %s", (cliente_id,))
                c = cur.fetchone()
                if not c:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                quien = c["nombre"] or quien
            _tabla_followups_manuales(cur)
            cur.execute("""INSERT INTO seguimiento_followups_manuales
                               (informe_id, lead_clave, cliente_id, quien, marca, fecha, nota, creado_por)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (informe_id, None if cliente_id else clave, cliente_id, quien or clave, marca, fecha,
                         _texto(body.nota, 2000), usuario))
            nuevo = cur.fetchone()["id"]
            conn.commit()
        return {"ok": True, "id": nuevo, "fecha_followup": tc.fecha_followup(fecha).isoformat()}

    @router.get("/api/trabajos-followups/de")
    def followups_de(informe_id: Optional[int] = None, cliente_id: Optional[int] = None, lead_clave: Optional[str] = None,
                     _: str = Depends(verificar_login)):
        """Los follow-ups pendientes creados a mano para un informe, un cliente o un lead (para el botón)."""
        donde, valor = (("informe_id", informe_id) if informe_id else ("cliente_id", cliente_id) if cliente_id
                        else ("lead_clave", lead_clave) if lead_clave else (None, None))
        if not donde:
            return {"followups": []}
        with conexion() as conn, rcur(conn) as cur:
            _tabla_followups_manuales(cur)
            cur.execute(f"""SELECT id, fecha, pospuesto_a FROM seguimiento_followups_manuales
                            WHERE {donde} = %s AND hecho_en IS NULL ORDER BY coalesce(pospuesto_a, fecha) DESC""", (valor,))
            filas = cur.fetchall()
            conn.commit()
        return {"followups": [{"id": f["id"], "fecha": f["fecha"].isoformat(),
                               "fecha_followup": (f["pospuesto_a"] or tc.fecha_followup(f["fecha"])).isoformat()}
                              for f in filas]}

    @router.get("/api/trabajos-followups/informe/{informe_id}")
    def followups_de_informe(informe_id: int, usuario: str = Depends(verificar_login)):
        return followups_de(informe_id=informe_id, _=usuario)

    class FollowupEdicion(BaseModel):
        fecha: Optional[str] = None
        nota: Optional[str] = None
        marca: Optional[str] = None

    @router.put("/api/trabajos-followups/manual/{fid}")
    def followup_manual_editar(fid: int, body: FollowupEdicion, _: str = Depends(verificar_login)):
        """Editar un follow-up creado a mano: día de la llamada (vuelve a contar los 3 días), nota y marca."""
        with conexion() as conn, rcur(conn) as cur:
            _tabla_followups_manuales(cur)
            cur.execute("SELECT * FROM seguimiento_followups_manuales WHERE id = %s", (fid,))
            f = cur.fetchone()
            if not f:
                raise HTTPException(status_code=404, detail="No existe ese follow-up")
            fecha = _fecha_fu(body.fecha, f["fecha"])
            cur.execute("""UPDATE seguimiento_followups_manuales SET fecha = %s, nota = %s, marca = %s,
                               pospuesto_a = CASE WHEN %s <> fecha THEN NULL ELSE pospuesto_a END
                           WHERE id = %s""",
                        (fecha, _texto(body.nota, 2000),
                         ((body.marca if body.marca is not None else f["marca"]) or "").strip() or None, fecha, fid))
            conn.commit()
        return {"ok": True}

    @router.delete("/api/trabajos-followups/manual/{fid}")
    def followup_manual_borrar(fid: int, _: str = Depends(verificar_login)):
        with conexion() as conn, rcur(conn) as cur:
            _tabla_followups_manuales(cur)
            cur.execute("DELETE FROM seguimiento_followups_manuales WHERE id = %s", (fid,))
            conn.commit()
        return {"ok": True}

    class FollowupPosponer(BaseModel):
        id: str
        dias: int
        fecha_followup: Optional[str] = None   # el día que tiene ahora la tarjeta

    @router.post("/api/trabajos-followups/posponer")
    def followup_posponer(body: FollowupPosponer, usuario: str = Depends(verificar_login)):
        """Corre el follow-up 1, 2 o 4 días (desde el día que tenía o desde hoy si ya pasó; fin de semana → lunes)."""
        if body.dias not in tc.POSPONER_DIAS:
            raise HTTPException(status_code=400, detail="Se puede posponer 1, 2 o 4 días")
        tipo, n = _id_followup(body.id)
        hoy = _hoy()
        with conexion() as conn, rcur(conn) as cur:
            _tabla_followups_manuales(cur)
            if tipo == "manual":
                cur.execute("SELECT fecha, pospuesto_a FROM seguimiento_followups_manuales WHERE id = %s", (n,))
                f = cur.fetchone()
                if not f:
                    raise HTTPException(status_code=404, detail="No existe ese follow-up")
                nueva = tc.fecha_pospuesta(f["pospuesto_a"] or tc.fecha_followup(f["fecha"]), hoy, body.dias)
                cur.execute("UPDATE seguimiento_followups_manuales SET pospuesto_a = %s WHERE id = %s", (nueva, n))
            else:
                cur.execute("SELECT pospuesto_a FROM seguimiento_followups_pospuestos WHERE evento_id = %s", (n,))
                p = cur.fetchone()
                actual = (p and p["pospuesto_a"]) or _fecha_fu(body.fecha_followup, hoy)
                nueva = tc.fecha_pospuesta(actual, hoy, body.dias)
                cur.execute("""INSERT INTO seguimiento_followups_pospuestos (evento_id, pospuesto_a, pospuesto_por)
                               VALUES (%s, %s, %s)
                               ON CONFLICT (evento_id) DO UPDATE SET pospuesto_a = EXCLUDED.pospuesto_a,
                                   pospuesto_por = EXCLUDED.pospuesto_por, pospuesto_en = now()""", (n, nueva, usuario))
            conn.commit()
        return {"ok": True, "fecha_followup": nueva.isoformat()}

    class FollowupHecho(BaseModel):
        id: str
        hecho: bool = True
        resultado: Optional[str] = None
        cliente_id: Optional[int] = None    # de la tarjeta (las de reuniones), para dejar la nota
        clave: Optional[str] = None
        marca: Optional[str] = None

    def _nota_resultado(cur, usuario, cliente_id, clave, marca, resultado):
        """Deja «📞 Follow-up hecho» (+ el resultado) en el Historial del cliente o en la actividad del lead.
        Devuelve (nota_cliente_id, actividad_id)."""
        texto = "📞 Follow-up hecho" + (f" ({marca})" if marca else "") + (f": {resultado}" if resultado else ".")
        if cliente_id:
            cur.execute("INSERT INTO clientes_notas (cliente_id, texto, usuario) VALUES (%s, %s, %s) RETURNING id",
                        (cliente_id, texto, usuario))
            return cur.fetchone()["id"], None
        if clave:
            cur.execute("INSERT INTO crm_actividad (clave, autor, tipo, texto) VALUES (%s, %s, 'nota', %s) RETURNING id",
                        (clave, usuario, texto))
            return None, cur.fetchone()["id"]
        return None, None

    def _borrar_nota_resultado(cur, nota_cliente_id, actividad_id):
        if nota_cliente_id:
            cur.execute("DELETE FROM clientes_notas WHERE id = %s", (nota_cliente_id,))
        if actividad_id:
            cur.execute("DELETE FROM crm_actividad WHERE id = %s", (actividad_id,))

    @router.post("/api/trabajos-followups/hecho")
    def followup_marcar(body: FollowupHecho, usuario: str = Depends(verificar_login)):
        """Marca un follow-up como hecho, con una línea de resultado que queda en el Historial del cliente (o en la
        actividad del lead), o lo deshace (vuelve a la columna y se borra esa nota)."""
        tipo, n = _id_followup(body.id)
        resultado = _texto(body.resultado, 2000)
        with conexion() as conn, rcur(conn) as cur:
            _tabla_followups_manuales(cur)
            if tipo == "manual":
                cur.execute("SELECT * FROM seguimiento_followups_manuales WHERE id = %s", (n,))
                f = cur.fetchone()
                if not f:
                    raise HTTPException(status_code=404, detail="No existe ese follow-up")
                if body.hecho and not f["hecho_en"]:
                    nc, act = _nota_resultado(cur, usuario, f["cliente_id"], f["lead_clave"], f["marca"], resultado)
                    cur.execute("""UPDATE seguimiento_followups_manuales SET hecho_en = now(), hecho_por = %s,
                                       nota_cliente_id = %s, actividad_id = %s WHERE id = %s""", (usuario, nc, act, n))
                elif not body.hecho and f["hecho_en"]:
                    _borrar_nota_resultado(cur, f["nota_cliente_id"], f["actividad_id"])
                    cur.execute("""UPDATE seguimiento_followups_manuales SET hecho_en = NULL, hecho_por = NULL,
                                       nota_cliente_id = NULL, actividad_id = NULL WHERE id = %s""", (n,))
            else:
                cur.execute("SELECT * FROM seguimiento_followups WHERE evento_id = %s", (n,))
                f = cur.fetchone()
                if body.hecho and not f:
                    nc, act = _nota_resultado(cur, usuario, body.cliente_id, (body.clave or "").strip() or None,
                                              body.marca, resultado)
                    cur.execute("""INSERT INTO seguimiento_followups (evento_id, hecho_por, nota_cliente_id, actividad_id)
                                   VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""", (n, usuario, nc, act))
                elif not body.hecho and f:
                    _borrar_nota_resultado(cur, f.get("nota_cliente_id"), f.get("actividad_id"))
                    cur.execute("DELETE FROM seguimiento_followups WHERE evento_id = %s", (n,))
            conn.commit()
        return {"ok": True}

    # Rutas viejas (siguen andando: «Follow-up hecho» sin resultado y al crear un trabajo desde la tarjeta).
    @router.post("/api/trabajos-followups/manual/{fid}/hecho")
    def followup_manual_hecho(fid: int, hecho: bool = True, usuario: str = Depends(verificar_login)):
        return followup_marcar(FollowupHecho(id=f"m{fid}", hecho=hecho), usuario)

    @router.post("/api/trabajos-followups/{evento_id}/hecho")
    def followup_hecho(evento_id: int, hecho: bool = True, usuario: str = Depends(verificar_login)):
        return followup_marcar(FollowupHecho(id=str(evento_id), hecho=hecho), usuario)

    def _hallazgos_inpi(cur, actas):
        """{acta: [(fecha ISO o "", texto), …]} con todo lo que el panel guardó del expediente de cada acta: la
        grilla completa (grilla_claves), el último movimiento, la ubicación, el estado del trámite y las novedades
        de dictámenes y resoluciones. Nunca frena."""
        out = {}
        actas = [str(a) for a in actas if a]
        if not actas:
            return out

        def _iso(v):
            if not v:
                return ""
            if hasattr(v, "isoformat"):
                return v.isoformat()[:10]
            m = re.search(r"(\d{2})/(\d{2})/(\d{4})", str(v))
            return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else str(v)[:10]

        try:
            cur.execute("SAVEPOINT res_inpi")
            cur.execute(
                """SELECT acta, grilla_claves, ultimo_movimiento, ultimo_movimiento_fecha, ubicacion_actual,
                          ubicacion_fecha, estado_tramite, consultado_en
                   FROM cartera_marcas WHERE acta = ANY(%s)""", (actas,))
            for m in cur.fetchall():
                h = out.setdefault(str(m["acta"]), [])
                claves = m.get("grilla_claves") or []
                if isinstance(claves, str):
                    import json as _json
                    try:
                        claves = _json.loads(claves)
                    except ValueError:
                        claves = []
                for c in claves:
                    fecha, _, resto = str(c).partition("|")
                    h.append((fecha, resto.replace("|", " ")))
                if m.get("ultimo_movimiento"):
                    h.append((_iso(m.get("ultimo_movimiento_fecha")), m["ultimo_movimiento"]))
                if m.get("ubicacion_actual"):
                    h.append((_iso(m.get("ubicacion_fecha")), m["ubicacion_actual"]))
                if m.get("estado_tramite"):
                    h.append((_iso(m.get("consultado_en")), "Resolución " + m["estado_tramite"]
                              if m["estado_tramite"] in ("Denegada", "Concedida") else m["estado_tramite"]))
            cur.execute(
                """SELECT acta, texto, detectado_en FROM cartera_novedades
                   WHERE acta = ANY(%s) AND (texto ILIKE '%%dictamen%%' OR texto ILIKE '%%resoluci%%'
                                             OR texto ILIKE '%%deneg%%')""", (actas,))
            for f in cur.fetchall():
                out.setdefault(str(f["acta"]), []).append(
                    (_iso(f["texto"]) if re.search(r"\d{2}/\d{2}/\d{4}", f["texto"] or "") else _iso(f["detectado_en"]), f["texto"]))
            cur.execute("RELEASE SAVEPOINT res_inpi")
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT res_inpi")
            print(f"[seguimientos] dictámenes del INPI: {e}")
        return out

    def _resultado_de(hallados, desde_iso=""):
        """El último dictamen o resolución de una lista [(fecha ISO, texto)] (desde una fecha, si se da)."""
        import notificaciones_inpi as ni
        ultimo = None
        for fecha, texto in sorted(hallados, key=lambda h: h[0] or ""):
            res = ni.resultado_inpi(texto)
            if not res or (desde_iso and fecha and fecha < desde_iso):
                continue
            ultimo = {**res, "texto": texto,
                      "fecha": (f"{fecha[8:10]}/{fecha[5:7]}/{fecha[:4]}" if len(fecha or "") == 10 else None)}
        return ultimo

    def _actas_relevantes(t):
        """Las actas del trabajo de las que sale el resultado de la tarjeta (18/12/2026). En vista, oposición e
        informe avanzado, solo las que tienen el problema: la principal y las otras con vista u oposición, no las
        demás clases de la marca (MATEACIDO: la clase 41 concedida no es la de la vista; CAFE SALVA igual)."""
        todas = [str(a) for a in [t.get("acta_efectiva"), *(t.get("actas_extra") or [])] if a]
        if t.get("servicio") in ("vista", "oposicion", "informe_avanzado") and todas:
            prob = {str(a) for a in (t.get("actas_problema") or [])}
            return [todas[0]] + [a for a in todas[1:] if a in prob]
        return todas

    def _resultados_inpi(cur, filas):
        """t["resultado_inpi"]: el último dictamen o resolución del INPI desde la contratación, en las actas
        relevantes del trabajo (ver _actas_relevantes), para marcarlo en la tarjeta y en la ficha (27/11/2026,
        MATEACIDO: «25/11/2026 Dictamen aconseja denegatoria fondo»)."""
        relevantes = {t["id"]: _actas_relevantes(t) for t in filas}
        hallados = _hallazgos_inpi(cur, sorted({a for v in relevantes.values() for a in v}))
        for t in filas:
            desde = tc.a_fecha(t.get("contratacion"))
            desde_iso = desde.isoformat() if desde else ""
            mejor = None
            for a in relevantes[t["id"]]:
                r = _resultado_de(hallados.get(a, []), desde_iso)
                if r and (not mejor or (r.get("fecha") or "")[6:] + (r.get("fecha") or "")[3:5] + (r.get("fecha") or "")[:2]
                          >= (mejor.get("fecha") or "")[6:] + (mejor.get("fecha") or "")[3:5] + (mejor.get("fecha") or "")[:2]):
                    mejor = {**r, "acta": a}
            if mejor:
                t["resultado_inpi"] = mejor

    def _estado_de_acta(m, hallados, sid):
        """Etiqueta corta del resultado de cada acta en el expediente (18/12/2026): el dictamen o la resolución
        si los hay; si no, concedida/denegada, vista u oposición (contestada o no) o «En trámite»."""
        r = _resultado_de(hallados)
        if r:
            return {"texto": r["titulo"].replace("Resolución: ", "").capitalize() if r["titulo"].startswith("Resolución")
                    else r["titulo"], "nivel": r["nivel"], "icono": r["icono"], "fecha": r.get("fecha")}
        est = (m.get("estado_tramite") or "").strip()
        if est == "Concedida":
            return {"texto": "Concedida", "nivel": "verde", "icono": "🏅"}
        if est == "Denegada":
            return {"texto": "Denegada", "nivel": "rojo", "icono": "⛔"}
        textos = " ".join(_t for _, _t in hallados).lower() + " " + str(m.get("detalle_oposicion") or "").lower()
        contestada = re.search(r"contestaci[oó]n de (la )?vista|escrito de contestaci", textos) is not None
        if m.get("tuvo_vista") or (sid == "vista" and m.get("con_problema")):
            return ({"texto": "Vista contestada", "nivel": "ambar", "icono": "✉"} if contestada
                    else {"texto": "Con vista", "nivel": "rojo", "icono": "👁"})
        if m.get("tuvo_oposicion") or (sid in ("oposicion", "informe_avanzado") and m.get("con_problema")):
            return {"texto": "Con oposición", "nivel": "ambar", "icono": "⚠"}
        return {"texto": est or "En trámite", "nivel": "gris", "icono": "⏳"}

    def _clientes_con_vigilancia(cur, q=""):
        """Columna «Vigilancia marcaria» del tablero: los clientes activos que tienen la vigilancia contratada de
        verdad (Clientes → «Vigilancia contratada»), con cuántas marcas se vigilan y las alertas sin revisar."""
        try:
            cur.execute("SAVEPOINT vig")
            cond, val = "", []
            if q.strip():
                cond, val = " AND c.nombre ILIKE %s", [f"%{q.strip()}%"]
            cur.execute(
                f"""SELECT c.id, c.nombre, c.vigilancia_desde,
                          (SELECT COUNT(*) FROM cartera_marcas cm WHERE cm.cliente_id = c.id AND cm.vigilancia_paga) AS marcas,
                          (SELECT COALESCE(json_agg(json_build_object('d', cm.denominacion, 'c', cm.clase)
                                    ORDER BY cm.denominacion, cm.clase), '[]'::json)
                             FROM cartera_marcas cm WHERE cm.cliente_id = c.id AND cm.vigilancia_paga) AS marcas_lista,
                          (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.cliente_id = c.id AND a.estado = 'nueva') AS alertas_nuevas,
                          (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.cliente_id = c.id
                             AND a.estado IN ('monitorear', 'oponer')) AS alertas_en_curso
                   FROM clientes c
                   WHERE c.activo AND c.vigilancia_contratada{cond}
                   ORDER BY (SELECT COUNT(*) FROM vigilancia_alertas a WHERE a.cliente_id = c.id AND a.estado = 'nueva') DESC,
                            c.nombre""", val)
            out = cur.fetchall()
            cur.execute("RELEASE SAVEPOINT vig")
            return out
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT vig")
            print(f"[seguimientos] clientes con vigilancia: {e}")
            return []

    @router.get("/api/trabajos/{tid}")
    def ficha(tid: int, _: str = Depends(verificar_login)):
        with conexion() as conn, rcur(conn) as cur:
            _sincronizar_seguro(conn, cur, tid)
            try:   # vista/oposición: que el acta principal sea la que tiene el problema (al momento, no cada 10 min)
                cur.execute("SAVEPOINT conf_ficha")
                _detectar_conflictos(cur, solo_id=tid)
                _detectar_desistimientos(cur, solo_id=tid)
                cur.execute("RELEASE SAVEPOINT conf_ficha")
                conn.commit()
            except Exception as e:
                cur.execute("ROLLBACK TO SAVEPOINT conf_ficha")
                print(f"[seguimientos] actas con vista/oposición (ficha {tid}): {e}")
            t = _uno(cur, tid)
            _resultados_inpi(cur, [t])
            # Todas las solicitudes de la marca (una por clase), primero la que tiene la vista u oposición
            solicitudes = tc.solicitudes_de_marca(t, _solicitudes_cliente(
                cur, {"id": t["cliente_id"], "nombre": t.get("cliente"), "cuit": t.get("cliente_cuit")}))
            inpi = None
            if t["servicio"] == "registro":
                actas = tc.actas_del_trabajo(t, _cartera_de(cur, [t]))
                inpi = tc.etapa_registro(actas) or {"etapa": None, "nombre": None, "actas": []}
                pend = {m["acta"] for m in actas if not m.get("consultado_en")}
                for d in inpi["actas"]:
                    d["pendiente"] = d["acta"] in pend
            expediente = None
            if t.get("acta_efectiva"):
                cur.execute(
                    """SELECT acta, denominacion, tipo, clase, titular, fecha_presentacion, fecha_publicacion,
                              estado_tramite, fecha_concesion, numero_disposicion, fecha_vencimiento_marca,
                              tuvo_oposicion, detalle_oposicion, ultimo_movimiento, ultimo_movimiento_fecha,
                              consultado_en, agente, grilla_claves
                       FROM cartera_marcas WHERE acta = %s""", (t["acta_efectiva"],))
                marca = cur.fetchone()
                if marca:   # número de boletín de la publicación (30/11/2026)
                    import cartera
                    marca = dict(marca)
                    marca["boletin"] = cartera.boletin_publicacion(marca.pop("grilla_claves", None))
                # Las otras actas del trabajo (30/11/2026, ITERRA: clase 35 y 42), con sus datos del INPI.
                otras_actas = [str(a) for a in (t.get("actas_extra") or []) if a and str(a) != str(t["acta_efectiva"])]
                marcas_extra = []
                if otras_actas:
                    import cartera
                    cur.execute(
                        """SELECT acta, denominacion, tipo, clase, titular, fecha_presentacion, fecha_publicacion,
                                  estado_tramite, fecha_concesion, numero_disposicion, fecha_vencimiento_marca,
                                  tuvo_oposicion, detalle_oposicion, ultimo_movimiento, ultimo_movimiento_fecha,
                                  consultado_en, agente, grilla_claves
                           FROM cartera_marcas WHERE acta = ANY(%s)""", (otras_actas,))
                    leidas = {str(r["acta"]): dict(r) for r in cur.fetchall()}
                    for a in otras_actas:
                        r = leidas.get(a)
                        if r:
                            r["boletin"] = cartera.boletin_publicacion(r.pop("grilla_claves", None))
                            r["en_cartera"] = True
                            r["para_copiar"] = tc.texto_solicitud(t.get("marca") or r.get("denominacion"), r)
                        marcas_extra.append(r or {"acta": a, "en_cartera": False})
                # Las novedades de todas las actas del trabajo (la principal y las extra), con el acta a la vista
                # cuando hay más de una; los dictámenes y resoluciones van resaltados (27/11/2026).
                actas_t = [str(a) for a in [t["acta_efectiva"], *(t.get("actas_extra") or [])] if a]
                cur.execute(
                    """SELECT acta, tipo, texto, detectado_en FROM cartera_novedades
                       WHERE acta = ANY(%s) ORDER BY detectado_en DESC LIMIT 60""", (actas_t,))
                import notificaciones_inpi as ni   # el INPI carga dos veces la toma de intervención y el poder
                novs = []
                todas = cur.fetchall()
                for a in actas_t:
                    for n in ni.novedades_sin_repetir([f for f in todas if str(f["acta"]) == a]):
                        n = dict(n)
                        n["importante"] = ni.resultado_inpi(n["texto"]) if n.get("tipo") == "movimiento" else None
                        n["mostrar_acta"] = len(actas_t) > 1
                        novs.append(n)
                novs.sort(key=lambda n: n["detectado_en"], reverse=True)
                # 18/12/2026: las demás solicitudes de la misma marca del cliente (otras clases) también con su ficha
                # completa, para ver de un vistazo cuántas actas hay y cómo está cada una.
                ya = {str(a) for a in actas_t}
                otras_sol = [m for m in solicitudes if str(m["acta"]) not in ya]
                otras_marcas = []
                if otras_sol:
                    import cartera
                    cur.execute(
                        """SELECT acta, denominacion, tipo, clase, titular, fecha_presentacion, fecha_publicacion,
                                  estado_tramite, fecha_concesion, numero_disposicion, fecha_vencimiento_marca,
                                  tuvo_oposicion, detalle_oposicion, ultimo_movimiento, ultimo_movimiento_fecha,
                                  consultado_en, agente, grilla_claves
                           FROM cartera_marcas WHERE acta = ANY(%s)""", ([str(m["acta"]) for m in otras_sol],))
                    leidas = {str(r["acta"]): dict(r) for r in cur.fetchall()}
                    for m in otras_sol:
                        r = leidas.get(str(m["acta"]))
                        if r:
                            r["boletin"] = cartera.boletin_publicacion(r.pop("grilla_claves", None))
                            r["en_cartera"] = True
                        else:
                            r = {k: m.get(k) for k in ("acta", "denominacion", "tipo", "clase", "titular", "fecha_presentacion",
                                                       "estado_tramite", "ultimo_movimiento", "ultimo_movimiento_fecha")}
                            r["en_cartera"] = False
                        r["para_copiar"] = m.get("para_copiar")
                        r["fuera_del_trabajo"] = True
                        otras_marcas.append(r)
                # Etiqueta del resultado de cada acta (concedida, dictamen, vista contestada…) y cuáles tienen el problema
                info_sol = {str(m["acta"]): m for m in solicitudes}
                todas_actas = actas_t + [str(m["acta"]) for m in otras_marcas]
                hall = _hallazgos_inpi(cur, todas_actas)
                datos_acta = {str(x["acta"]): x for x in [marca or {}, *marcas_extra, *otras_marcas] if x and x.get("acta")}
                estados = {}
                for a in todas_actas:
                    m = {**(info_sol.get(a) or {}), **(datos_acta.get(a) or {})}
                    m["con_problema"] = (info_sol.get(a) or {}).get("con_problema") or a in {str(x) for x in (t.get("actas_problema") or [])}
                    estados[a] = {**_estado_de_acta(m, hall.get(a, []), t["servicio"]), "con_problema": bool(m["con_problema"])}
                expediente = {"acta": t["acta_efectiva"], "automatica": bool(t.get("acta_auto")),
                              "otras_marcas": otras_marcas, "estados": estados,
                              "en_cartera": bool(marca), "marca": marca, "marcas_extra": marcas_extra,
                              "novedades": novs[:40],
                              # «MÁS (clase 36, acta 4790681, MIXTA)», para el botón de copiar al lado del acta
                              "para_copiar": tc.texto_solicitud(t.get("marca") or (marca or {}).get("denominacion"),
                                                                marca) if marca else None}
            cur.execute(
                "SELECT id, fecha, texto, usuario, creado_en FROM trabajos_bitacora "
                "WHERE trabajo_id = %s ORDER BY fecha DESC, id DESC", (tid,))
            bitacora = cur.fetchall()
            try:   # 11/12/2026: los informes que se le hicieron como lead pasan solos al cliente
                import cartera
                cur.execute("SAVEPOINT adoptar")
                if cartera.adoptar_informes(cur, t["cliente_id"]):
                    conn.commit()
                else:
                    cur.execute("RELEASE SAVEPOINT adoptar")
            except Exception as e:
                cur.execute("ROLLBACK TO SAVEPOINT adoptar")
                print(f"[seguimientos] informes del lead: {e}")
            cur.execute(
                "SELECT id, tipo, marca, generado_en, generado_por FROM informes_viabilidad "
                "WHERE cliente_id = %s AND archivado_en IS NULL ORDER BY generado_en DESC LIMIT 50", (t["cliente_id"],))
            informes, otros_informes = tc.separar_informes(t, cur.fetchall())
            documentos = _documentos(cur, tid)
            # Formularios que completó el cliente (01/12/2026, ITERRA): con sus archivos, para verlos desde el trabajo.
            formularios = []
            try:
                import formularios_api
                cur.execute("SAVEPOINT forms")
                propios = formularios_api.formularios_de_cliente(cur, t["cliente_id"])
                # 14/12/2026: también el formulario de esta marca aunque haya quedado en otro cliente
                propios += [dict(f, otro_cliente_id=f.get("cliente_id")) for f in
                            formularios_api.formularios_de_marca(cur, t.get("marca"), [x["id"] for x in propios])
                            if f.get("cliente_id") != t["cliente_id"]]
                for f in propios:
                    d = f.get("datos") or {}
                    formularios.append({
                        "id": f["id"], "recibido_en": f["recibido_en"], "tipo_persona": f.get("tipo_persona"),
                        "estado": f.get("estado"), "marca": d.get("marca_nombre") or d.get("empresa_nombre"),
                        "nombre": d.get("nombre"), "otro_cliente_id": f.get("otro_cliente_id"),
                        # 14/12/2026: lo que hace la marca, clave para los informes
                        "descripcion": formularios_api.descripcion_de(d),
                        "otro_cliente_nombre": f.get("otro_cliente_nombre"),
                        "archivos": [{"id": a["id"], "nombre": a["nombre"]} for a in (f.get("archivos") or [])]})
                cur.execute("RELEASE SAVEPOINT forms")
            except Exception as e:
                cur.execute("ROLLBACK TO SAVEPOINT forms")
                print(f"[seguimientos] formularios del cliente: {e}")
            # Otros trabajos del mismo cliente (27/11/2026): para saltar de uno a otro sin volver al tablero.
            cur.execute("SELECT id, marca, servicio, estado, etapa, sin_cargo FROM trabajos WHERE cliente_id = %s AND id <> %s "
                        "ORDER BY (estado = 'activo') DESC, contratacion DESC NULLS LAST, id DESC LIMIT 20", (t["cliente_id"], tid))
            otros = [{k: f.get(k) for k in ("id", "marca", "servicio", "servicio_nombre", "estado", "etapa_nombre")}
                     for f in (tc.completar(dict(x)) for x in cur.fetchall())]
        return {"otros_trabajos": otros, "trabajo": t, "expediente": expediente, "bitacora": bitacora, "inpi": inpi, "solicitudes": solicitudes,
                "informes": informes, "otros_informes": otros_informes, "documentos": documentos,
                "formularios": formularios, "tipos_documento": td.TIPOS,
                "servicios": tc.servicios_publicos(), "notion_procesos": tc.NOTION_PROCESOS}

    @router.post("/api/trabajos")
    def crear(body: TrabajoNuevo, usuario: str = Depends(verificar_login)):
        campos = _campos(body, parcial=False)
        if not campos.get("marca") or not campos.get("servicio"):
            raise HTTPException(status_code=400, detail="Faltan la marca o el servicio")
        campos.setdefault("contratacion", tc.hoy_ar())
        campos.pop("estado", None)
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("SELECT 1 FROM clientes WHERE id = %s", (campos["cliente_id"],))
            if not cur.fetchone():
                raise HTTPException(status_code=400, detail="No existe ese cliente")
            cols = list(campos)
            cur.execute(
                f"INSERT INTO trabajos ({', '.join(cols)}, alta_por, modificado_por) "
                f"VALUES ({', '.join(['%s'] * len(cols))}, %s, %s) RETURNING id",
                [campos[c] for c in cols] + [usuario, usuario])
            tid = cur.fetchone()["id"]
            conn.commit()
            if campos["servicio"] in tc.SERVICIOS_CON_CONFLICTO:
                try:   # 30/11/2026: al crear, se cargan (o completan) solas las actas con vista u oposición
                    _detectar_conflictos(cur, solo_id=tid)
                    conn.commit()
                except Exception as e:
                    conn.rollback()
                    print(f"[seguimientos] actas del trabajo {tid}: {e}")
            if campos["servicio"] == "desistimiento" and not campos.get("acta"):
                try:   # la marca ya existe: el acta se busca al momento entre las solicitudes del cliente
                    _detectar_desistimientos(cur, solo_id=tid)
                    conn.commit()
                except Exception as e:
                    conn.rollback()
                    print(f"[seguimientos] acta del desistimiento {tid}: {e}")
            return {"trabajo": _uno(cur, tid)}

    @router.post("/api/trabajos/{tid}/convertir")
    def convertir(tid: int, body: Convertir, usuario: str = Depends(verificar_login)):
        """Informe avanzado → el cliente decidió (30/11/2026): se crea el trabajo del servicio que contrata (respuesta
        de vista, negociación de oposición, desistimiento o registro de una marca nueva) para el mismo cliente, con las
        actas y la notificación, y una nota para descontar lo que pagó por el informe. El informe queda en la última
        etapa y cerrado."""
        if body.servicio not in ("vista", "oposicion", "desistimiento", "registro"):
            raise HTTPException(status_code=400, detail="Servicio inválido")
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("SELECT * FROM trabajos WHERE id = %s", (tid,))
            t = cur.fetchone()
            if not t or t["servicio"] != "informe_avanzado":
                raise HTTPException(status_code=404, detail="No es un informe avanzado")
            t = tc.completar(dict(t))
            marca = tc.marca_limpia(body.marca) if body.servicio == "registro" else t["marca"]
            if not marca:
                raise HTTPException(status_code=400, detail="Falta el nombre de la marca nueva")
            nuevo = tc.servicio(body.servicio)
            precio = t.get("informe_precio_texto")
            if body.servicio == "vista" and t.get("informe_oposiciones"):
                precio = tc.precio_texto(t["informe_vistas"] * tc.INFORME_SOBRE["vista"]["precio"]) + " de las vistas" if t.get("informe_vistas") else precio
            elif body.servicio == "oposicion" and t.get("informe_vistas"):
                precio = tc.precio_texto(t["informe_oposiciones"] * tc.INFORME_SOBRE["oposicion"]["precio"]) + " de las oposiciones" if t.get("informe_oposiciones") else precio
            nota = (f"Viene del Informe avanzado de {t['marca']}" + (f" (pagó {precio})" if precio else "")
                    + ": descontar del saldo del servicio.")
            mismo_caso = body.servicio in ("vista", "oposicion", "desistimiento")
            cur.execute("""INSERT INTO trabajos (cliente_id, marca, servicio, etapa, contratacion, notificacion, acta, actas_extra,
                                                 carpeta_drive, viene_de, alta_por, modificado_por)
                           VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (t["cliente_id"], marca, body.servicio, tc.hoy_ar(),
                         t.get("notificacion") if mismo_caso else None, t.get("acta") if mismo_caso else None,
                         t.get("actas_extra") if mismo_caso else None, t.get("carpeta_drive"), tid, usuario, usuario))
            nid = cur.fetchone()["id"]
            cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, %s)",
                        (nid, tc.hoy_ar(), nota, usuario))
            cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, %s)",
                        (tid, tc.hoy_ar(), f"El cliente decidió: {nuevo['nombre']}" + (f" ({marca})" if body.servicio == "registro" else "")
                         + ". Se creó el trabajo en Seguimientos.", usuario))
            cur.execute("UPDATE trabajos SET etapa = %s, estado = 'cerrado', cerrado_en = now(), modificado_en = now(), "
                        "modificado_por = %s WHERE id = %s", (len(tc.servicio("informe_avanzado")["etapas"]), usuario, tid))
            conn.commit()
            return {"id": nid, "trabajo": _uno(cur, nid)}

    @router.post("/api/trabajos/{tid}/oponente")
    def oponente(tid: int, body: AccionOponente, usuario: str = Depends(verificar_login)):
        """Oposición: contacto con el oponente (18/12/2026). contacto = fecha del primer mail (pasa a «Contacto con
        el oponente»); followup = se le mandó otro mail porque no respondió; respondio = respondió (pasa a
        «Negociando»); sin_respuesta = deshace «respondió»; quitar_followup = borra un follow-up cargado por error."""
        f = _fecha(body.fecha, "fecha") if body.fecha else tc.hoy_ar()
        f = tc.a_fecha(f)
        with conexion() as conn, rcur(conn) as cur:
            t = _uno(cur, tid)
            if t.get("servicio") != "oposicion":
                raise HTTPException(status_code=400, detail="Solo para trabajos de oposición")
            ff = f.strftime("%d/%m/%Y")
            if body.accion == "contacto":
                cur.execute("UPDATE trabajos SET oponente_contacto = %s, etapa = GREATEST(COALESCE(etapa, 0), %s), "
                            "modificado_en = now(), modificado_por = %s WHERE id = %s",
                            (f, tc.ETAPA_OPO_CONTACTO, usuario, tid))
                texto = (f"Primer contacto con el oponente: {ff}." if not t.get("oponente_contacto")
                         else f"Fecha del primer contacto con el oponente cambiada a {ff}.")
            elif body.accion == "followup":
                if not t.get("oponente_contacto"):
                    raise HTTPException(status_code=400, detail="Primero cargá la fecha del primer contacto")
                fus = sorted({*(tc.a_fecha(x) for x in (t.get("oponente_followups") or [])), f})
                cur.execute("UPDATE trabajos SET oponente_followups = %s, modificado_en = now(), modificado_por = %s WHERE id = %s",
                            (fus, usuario, tid))
                texto = f"Follow-up {len(fus)} al oponente ({ff}): sin respuesta desde el primer contacto."
            elif body.accion == "quitar_followup":
                fus = [x for x in (tc.a_fecha(x) for x in (t.get("oponente_followups") or [])) if x and x != f]
                cur.execute("UPDATE trabajos SET oponente_followups = %s, modificado_en = now(), modificado_por = %s WHERE id = %s",
                            (fus or None, usuario, tid))
                texto = f"Follow-up al oponente del {ff} borrado."
            elif body.accion == "respondio":
                cur.execute("UPDATE trabajos SET oponente_respondio = %s, etapa = GREATEST(COALESCE(etapa, 0), %s), "
                            "modificado_en = now(), modificado_por = %s WHERE id = %s",
                            (f, tc.ETAPA_OPO_NEGOCIANDO, usuario, tid))
                texto = f"El oponente respondió ({ff})."
            elif body.accion == "sin_respuesta":
                cur.execute("UPDATE trabajos SET oponente_respondio = NULL, modificado_en = now(), modificado_por = %s WHERE id = %s",
                            (usuario, tid))
                texto = "Se deshizo «el oponente respondió»: vuelven los recordatorios."
            else:
                raise HTTPException(status_code=400, detail="Acción desconocida")
            cur.execute("INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, %s)",
                        (tid, tc.hoy_ar(), texto, usuario))
            conn.commit()
            return {"ok": True, "trabajo": _uno(cur, tid)}

    @router.put("/api/trabajos/{tid}")
    def cambiar(tid: int, body: TrabajoCambios, usuario: str = Depends(verificar_login)):
        campos = _campos(body, parcial=True)
        if not campos:
            raise HTTPException(status_code=400, detail="No hay cambios")
        sets = [f"{k} = %s" for k in campos] + ["modificado_en = now()", "modificado_por = %s"]
        extra = []
        if "estado" in campos:
            sets.append("cerrado_en = CASE WHEN %s = 'cerrado' THEN now() ELSE NULL END")
            extra.append(campos["estado"])
        # (si se borra el acta, actas_extra también queda vacía: viene en `campos`)
        if campos.get("acta") and "etapa" not in campos:
            # Se cargó el acta: si era un registro todavía sin presentar, pasa a «Marca publicada».
            sets.append("etapa = CASE WHEN servicio = 'registro' AND etapa < %s THEN %s ELSE etapa END")
            extra += [ETAPA_PRESENTADA, ETAPA_PRESENTADA]
        val = list(campos.values()) + [usuario] + extra
        with conexion() as conn, rcur(conn) as cur:
            if "cliente_id" in campos:
                cur.execute("SELECT 1 FROM clientes WHERE id = %s", (campos["cliente_id"],))
                if not cur.fetchone():
                    raise HTTPException(status_code=400, detail="No existe ese cliente")
            cur.execute(f"UPDATE trabajos SET {', '.join(sets)} WHERE id = %s", val + [tid])
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="No existe ese trabajo")
            if campos.get("sin_cargo"):   # sin seña: la primera etapa queda hecha
                cur.execute("UPDATE trabajos SET etapa = GREATEST(etapa, 1) WHERE id = %s", (tid,))
            if campos.get("acta"):
                cur.execute("SELECT cliente_id, marca, servicio FROM trabajos WHERE id = %s", (tid,))
                t = cur.fetchone()
                if t["servicio"] in ("registro", "vista", "oposicion", "desistimiento"):
                    _a_cartera(cur, t["cliente_id"], campos["acta"], t["marca"], usuario)
            conn.commit()
            if campos.get("acta"):
                _leer_pronto([campos["acta"]], espera=0)
            return {"trabajo": _uno(cur, tid)}

    @router.post("/api/trabajos/{tid}/buscar-acta")
    def buscar_acta(tid: int, usuario: str = Depends(verificar_login)):
        """Primero en la base; si no aparece segura, en vivo en el INPI por denominación. Si tampoco es
        segura, devuelve las candidatas para que se elija una en la ficha."""
        with conexion() as conn, rcur(conn) as cur:
            t = _uno(cur, tid)
            if t.get("acta"):
                return {"asignada": t["acta"], "texto": "El trabajo ya tiene acta.", "candidatas": []}
            if t["servicio"] in tc.SERVICIOS_CON_CONFLICTO:
                elegidas, del_tipo, texto = _detectar_conflictos(cur, solo_id=tid).get(tid, ([], [], None))
                conn.commit()
                que = tc.que_problema(t["servicio"])
                cands = [{"acta": c["acta"], "denominacion": c.get("denominacion"), "titular": c.get("titular"),
                          "clase": c.get("clase"), "estado": f"con {que}", "fuente": c.get("fuente"),
                          "segura": c in elegidas} for c in del_tipo]
                if elegidas:
                    return {"asignada": elegidas[0]["acta"], "texto": texto, "candidatas": cands}
                if not del_tipo:
                    texto = (f"No encontré actas de este cliente con {que} en el panel (se buscan por su CUIT, su "
                             "nombre como titular y sus marcas de Clientes → Marcas). Cargá el acta a mano en Datos.")
                else:
                    texto = f"El cliente tiene {len(del_tipo)} actas con {que} y ninguna con el nombre «{t['marca']}»: elegí la correcta."
                return {"asignada": None, "texto": texto, "candidatas": cands}
            if t["servicio"] == "desistimiento":
                try:
                    elegidas, cands, texto = _detectar_desistimientos(cur, solo_id=tid, en_vivo=True).get(tid, ([], [], None))
                except Exception as e:
                    conn.rollback()
                    return {"asignada": None, "texto": f"El INPI no respondió ({e}). Probá de nuevo en un rato.",
                            "candidatas": [], "error_inpi": True}
                conn.commit()
                pub = [{"acta": c.get("acta"), "denominacion": c.get("denominacion"), "titular": c.get("titular"),
                        "clase": c.get("clase"), "estado": c.get("estado") or ("con oposición" if c.get("tuvo_oposicion") else None),
                        "fuente": c.get("fuente"), "segura": c in elegidas} for c in (elegidas or cands)][:30]
                if elegidas:
                    return {"asignada": elegidas[0]["acta"], "texto": texto, "candidatas": pub}
                texto = (f"No encontré la solicitud «{t['marca']}» del cliente: ni en el panel (por su CUIT, su nombre como "
                         "titular y Clientes → Marcas) ni en el INPI con el cliente como titular. "
                         + ("Elegí la correcta entre estas." if pub else "Cargá el acta a mano en Datos."))
                return {"asignada": None, "texto": texto, "candidatas": pub}
            res = _detectar(cur, solo_id=tid).get(tid)
            conn.commit()
            if res and res[0]:
                return {"asignada": res[0]["acta"], "texto": res[2], "candidatas": _publicas(res[1])}
            evaluadas_db = res[1] if res else []
            contr = tc.a_fecha(t.get("contratacion"))
            desde = (contr - tc._dt.timedelta(days=tc.DIAS_ANTES_CONTRATACION)).isoformat() if contr else ""
            try:
                r = bi.buscar_avanzada({"denominacion": t["marca"], "ingreso_desde": desde, "limit": 100})
            except bi.BuscadorError as e:
                return {"asignada": None, "texto": f"El INPI no respondió: {e}", "candidatas": _publicas(evaluadas_db),
                        "error_inpi": True}
            except Exception as e:
                return {"asignada": None, "texto": f"El INPI no respondió ({e.__class__.__name__}). Probá de nuevo en un rato.",
                        "candidatas": _publicas(evaluadas_db), "error_inpi": True}
            cand = [{"acta": f.get("acta"), "denominacion": f.get("denominacion"), "titular": f.get("titulares"),
                     "cuit": f.get("cuit"), "fecha": f.get("fecha_ingreso"), "clase": f.get("clase"),
                     "estado": f.get("estado"), "fuente": "inpi"} for f in r.get("filas") or []]
            cur.execute("SELECT nombre, cuit FROM clientes WHERE id = %s", (t["cliente_id"],))
            cliente = cur.fetchone() or {}
            elegida, evaluadas = tc.elegir_acta(t, cand + evaluadas_db, cliente, _matriculas(cur))
            if elegida:
                texto = _asignar(cur, t, elegida, evaluadas, "búsqueda en el INPI")
                conn.commit()
                return {"asignada": elegida["acta"], "texto": texto, "candidatas": _publicas(evaluadas)}
            if not evaluadas:
                texto = (f"No hay en el INPI ninguna solicitud «{t['marca']}» presentada desde el "
                         f"{(contr - tc._dt.timedelta(days=tc.DIAS_ANTES_CONTRATACION)).strftime('%d/%m/%Y') if contr else 'principio'}. "
                         "Si se presentó hoy, puede tardar un día en aparecer.")
            else:
                texto = "Hay solicitudes con ese nombre, pero ninguna es seguro que sea la nuestra: elegí la correcta."
            return {"asignada": None, "texto": texto, "candidatas": _publicas(evaluadas)}

    def _publicas(evaluadas):
        return [{k: e.get(k) for k in ("acta", "denominacion", "titular", "fecha", "clase", "estado", "fuente", "segura", "motivos")}
                for e in evaluadas][:30]

    @router.delete("/api/trabajos/{tid}")
    def borrar(tid: int, _: str = Depends(verificar_login)):
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("DELETE FROM trabajos WHERE id = %s", (tid,))
            conn.commit()
            return {"ok": cur.rowcount > 0}

    @router.post("/api/trabajos/{tid}/bitacora")
    def agregar_nota(tid: int, body: NotaBitacora, usuario: str = Depends(verificar_login)):
        texto = _texto(body.texto, 50000)   # notas largas (un escrito, un mail pegado): hasta 50.000 caracteres
        if not texto:
            raise HTTPException(status_code=400, detail="La nota está vacía")
        fecha = _fecha(body.fecha, "fecha") or tc.hoy_ar()
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("SELECT 1 FROM trabajos WHERE id = %s", (tid,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="No existe ese trabajo")
            cur.execute(
                "INSERT INTO trabajos_bitacora (trabajo_id, fecha, texto, usuario) VALUES (%s, %s, %s, %s) "
                "RETURNING id, fecha, texto, usuario, creado_en", (tid, fecha, texto, usuario))
            nota = cur.fetchone()
            # @usuario en la nota → aviso en su campanita 🔔 (26/11/2026)
            cur.execute("SELECT usuario FROM usuarios_panel WHERE activo")
            para = tc.menciones_en(texto, [r["usuario"] for r in cur.fetchall()], autor=usuario)
            for u in para:
                cur.execute("INSERT INTO trabajos_menciones (nota_id, trabajo_id, para, de) VALUES (%s, %s, %s, %s)",
                            (nota["id"], tid, u, usuario))
            cur.execute("UPDATE trabajos SET modificado_en = now(), modificado_por = %s WHERE id = %s", (usuario, tid))
            conn.commit()
            return {"nota": nota, "mencionados": para}

    def _orden_columnas(cur, usuario):
        try:
            cur.execute("SAVEPOINT orden_cols")
            cur.execute("SELECT orden FROM trabajos_orden_columnas WHERE usuario = %s", (usuario,))
            f = cur.fetchone()
            cur.execute("RELEASE SAVEPOINT orden_cols")
            return list(f["orden"]) if f else []
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT orden_cols")
            print(f"[seguimientos] orden de columnas: {e}")
            return []

    @router.put("/api/trabajos-columnas")
    def guardar_orden_columnas(body: OrdenColumnas, usuario: str = Depends(verificar_login)):
        """Orden de las columnas del tablero para este usuario. Vacío = volver al orden de siempre."""
        orden = [sid for sid in dict.fromkeys(body.orden or []) if tc.servicio(sid) or sid == "followups"]
        with conexion() as conn, rcur(conn) as cur:
            if orden:
                cur.execute("INSERT INTO trabajos_orden_columnas (usuario, orden) VALUES (%s, %s) "
                            "ON CONFLICT (usuario) DO UPDATE SET orden = EXCLUDED.orden, modificado_en = now()",
                            (usuario, orden))
            else:
                cur.execute("DELETE FROM trabajos_orden_columnas WHERE usuario = %s", (usuario,))
            conn.commit()
        return {"orden": orden, "servicios": tc.ordenar_servicios([tc.COLUMNA_FOLLOWUPS] + tc.servicios_publicos(), orden)}

    # ── Documentos firmados (27/11/2026): fotos o PDF del poder / toma / desiste firmado → un PDF para el INPI ──
    def _documentos(cur, tid):
        try:
            cur.execute("SAVEPOINT docs")
            cur.execute("SELECT id, tipo, nombre, paginas, bytes, subido_por, subido_en FROM trabajos_documentos "
                        "WHERE trabajo_id = %s ORDER BY subido_en DESC, id DESC", (tid,))
            filas = cur.fetchall()
            cur.execute("RELEASE SAVEPOINT docs")
            return filas
        except Exception as e:
            cur.execute("ROLLBACK TO SAVEPOINT docs")
            print(f"[seguimientos] documentos del trabajo {tid}: {e}")
            return []

    @router.post("/api/trabajos/{tid}/documentos")
    async def subir_documento(tid: int, request: Request, usuario: str = Depends(verificar_login)):
        """multipart: tipo (poder | toma | desiste | otro), escaneo (1/0) y archivos (fotos o PDF, en el orden de
        las páginas). Se guarda un solo PDF."""
        largo = int(request.headers.get("content-length") or 0)
        if largo > td.MAX_BYTES:
            raise HTTPException(status_code=413, detail="Los archivos pesan demasiado (máximo 40 MB entre todos).")
        form = await request.form(max_files=td.MAX_ARCHIVOS + 1, max_fields=10)
        tipo = form.get("tipo") if form.get("tipo") in td.TIPOS else "otro"
        escaneo = str(form.get("escaneo") or "1") != "0"
        archivos = []
        for f in form.getlist("archivos"):
            if hasattr(f, "read"):
                archivos.append((f.filename or "archivo", await f.read()))
        if sum(len(b) for _, b in archivos) > td.MAX_BYTES:
            raise HTTPException(status_code=413, detail="Los archivos pesan demasiado (máximo 40 MB entre todos).")
        try:
            pdf, paginas = await asyncio.to_thread(td.a_pdf, archivos, escaneo)
        except td.ArchivoInvalido as e:
            raise HTTPException(status_code=400, detail=str(e))
        with conexion() as conn, rcur(conn) as cur:
            t = _uno(cur, tid)
            nombre = td.nombre_archivo(t.get("acta_efectiva") or t.get("acta"), t.get("marca"), tipo)
            cur.execute("INSERT INTO trabajos_documentos (trabajo_id, tipo, nombre, pdf, paginas, bytes, subido_por) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                        (tid, tipo, nombre, psycopg2.Binary(pdf), paginas, len(pdf), usuario))
            did = cur.fetchone()["id"]   # sin nota en la bitácora: el PDF ya se ve en «Escritos y firmados»
            conn.commit()
            return {"id": did, "nombre": nombre, "paginas": paginas, "bytes": len(pdf), "documentos": _documentos(cur, tid)}

    @router.get("/api/trabajos/{tid}/documentos/{did}")
    def bajar_documento(tid: int, did: int, ver: bool = False, _: str = Depends(verificar_login)):
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("SELECT nombre, pdf FROM trabajos_documentos WHERE id = %s AND trabajo_id = %s", (did, tid))
            d = cur.fetchone()
        if not d:
            raise HTTPException(status_code=404, detail="No existe ese documento")
        modo = "inline" if ver else "attachment"
        return Response(bytes(d["pdf"]), media_type="application/pdf",
                        headers={"Content-Disposition": f"{modo}; filename=\"documento.pdf\"; filename*=UTF-8''{quote(d['nombre'])}"})

    @router.delete("/api/trabajos/{tid}/documentos/{did}")
    def borrar_documento(tid: int, did: int, _: str = Depends(verificar_login)):
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("DELETE FROM trabajos_documentos WHERE id = %s AND trabajo_id = %s", (did, tid))
            conn.commit()
            return {"ok": cur.rowcount > 0, "documentos": _documentos(cur, tid)}

    @router.get("/api/trabajos-usuarios")
    def usuarios_para_mencionar(usuario: str = Depends(verificar_login)):
        """Para el autocompletar de «@» en las notas: los usuarios activos, menos el que escribe."""
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("SELECT usuario FROM usuarios_panel WHERE activo ORDER BY usuario")
            return {"usuarios": [r["usuario"] for r in cur.fetchall() if r["usuario"] != usuario], "yo": usuario}

    @router.delete("/api/trabajos/{tid}/bitacora/{bid}")
    def borrar_nota(tid: int, bid: int, _: str = Depends(verificar_login)):
        with conexion() as conn, rcur(conn) as cur:
            cur.execute("DELETE FROM trabajos_bitacora WHERE id = %s AND trabajo_id = %s", (bid, tid))
            conn.commit()
            return {"ok": cur.rowcount > 0}

    return router
