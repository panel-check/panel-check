"""
Rutas de los formularios para clientes (ver formularios_core.py).

Públicas (sin login — son las que abre el cliente):
  GET  /formulario                                                 link único: el cliente elige física o jurídica
  GET  /formulario/persona-fisica | /formulario/persona-juridica   la página
  GET  /api/publico/formulario/{slug}                              definición de campos
  POST /api/publico/formulario/{slug}                              envío (multipart)
  GET  /api/publico/formulario-correccion/{token}                  respuesta a corregir (link personal)
  POST /api/publico/formulario-correccion/{token}                  guarda la corrección (multipart)

Del panel (con login):
  GET    /api/formularios                    links + respuestas recibidas
  GET    /api/formularios/{id}               una respuesta completa
  POST   /api/formularios/{id}/estado        marcar revisada / nueva / archivada
  DELETE /api/formularios/{id}               borrar respuesta y archivos (no el cliente)
  GET    /api/formularios/archivos/{id}      descargar / ver un archivo
  POST   /api/formularios/{id}/link-correccion   crea (o devuelve) el link para que el cliente corrija
  DELETE /api/formularios/{id}/link-correccion   anula ese link
"""

import os
import re
import threading
import datetime as _dt
import json
import time
from typing import Optional
from urllib.parse import quote
from collections import defaultdict, deque
import psycopg2.extras
import requests
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

import auth
import formularios_core as fc
import mails_core
import mails_cola
import poderes
import toma_intervencion as ti
import desistimiento as ds

STATIC = os.path.join(os.path.dirname(__file__), "static")
MAX_ENVIO = 32 * 1024 * 1024  # tope del pedido entero (3 archivos de 10 MB + texto)
ENVIOS_POR_HORA = 10          # por IP, contra spam / robots

# Tipos que el navegador puede mostrar sin riesgo (nunca HTML/SVG).
MIME_VER_EN_LINEA = {"application/pdf", "image/jpeg", "image/png", "image/webp", "image/gif"}


class CambioEstado(BaseModel):
    estado: str


class PedidoLink(BaseModel):
    renovar: bool = False


class DatosPoder(BaseModel):
    tipo_persona: str
    otorgante: str
    lugar: str
    fecha: str
    aclaracion: Optional[str] = ""
    cargo: Optional[str] = ""
    modelo: Optional[str] = ""  # "" = poder amplio del estudio; "simple_marcas" = Poder simple marcas
    genero: Optional[str] = ""  # neutro (El/La), masculino o femenino (en el poder completo, vacío = «El»)
    firmantes: Optional[str] = ""  # poder completo de persona física: cuántos titulares lo firman (1 a 6)


class DatosToma(BaseModel):
    acta: str
    marca: Optional[str] = ""
    clase: Optional[str] = ""
    tipo: Optional[str] = ""
    solicitante: str
    fecha: str


class PedidoTomas(BaseModel):
    items: list[DatosToma]


class DatosDesiste(BaseModel):
    acta: str
    marca: str
    clase: Optional[str] = ""
    tipo: Optional[str] = ""
    titular: str
    identificacion: Optional[str] = ""
    domicilio: Optional[str] = ""
    genero: Optional[str] = ""
    fecha: Optional[str] = ""


class PedidoDesiste(BaseModel):
    items: list[DatosDesiste]


class Apoderado(BaseModel):
    texto: str



def _unir_pdfs(pdfs: list) -> bytes:
    """Varios PDF en uno solo, en el orden dado (04/12/2026: toma de intervención y desiste de varias marcas)."""
    import io
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for b in pdfs:
        for pg in PdfReader(io.BytesIO(b)).pages:
            w.add_page(pg)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()

def leer_apoderado(cur) -> str:
    cur.execute("SELECT valor FROM vigilancia_config WHERE clave = 'poder_apoderado'")
    f = cur.fetchone()
    v = (f["valor"] if isinstance(f, dict) else f[0]) if f else None
    return v or poderes.APODERADO_DEFAULT


def _ip(request: Request) -> str:
    # Misma regla que el login (auth.ip_cliente): la IP real que pone Railway
    # (X-Real-IP / último valor de X-Forwarded-For). El PRIMER valor de
    # X-Forwarded-For lo puede inventar quien manda el pedido, y así se saltearía
    # el límite de envíos por conexión.
    return auth.ip_cliente(request) or "?"


class _CuerpoExcedido(Exception):
    pass


async def _leer_formulario(request: Request):
    """Lee el formulario multipart cortando si el pedido pasa de MAX_ENVIO bytes.
    El chequeo de Content-Length solo sirve si el que manda el pedido lo declara;
    esto cuenta los bytes que realmente llegan (también si viene en pedazos)."""
    total = 0

    async def recibir():
        nonlocal total
        mensaje = await request.receive()
        if mensaje.get("type") == "http.request":
            total += len(mensaje.get("body", b""))
            if total > MAX_ENVIO:
                raise _CuerpoExcedido()
        return mensaje

    return await Request(request.scope, recibir).form(max_files=10, max_fields=60)


_envios = defaultdict(deque)
_envios_lock = threading.Lock()


def _limite_envios(ip: str):
    ahora = time.time()
    with _envios_lock:
        q = _envios[ip]
        while q and ahora - q[0] > 3600:
            q.popleft()
        if len(q) >= ENVIOS_POR_HORA:
            raise HTTPException(status_code=429, detail="Recibimos muchos envíos desde tu conexión. Probá de nuevo en un rato.")
        q.append(ahora)


def formularios_de_cliente(cur, cliente_id: int) -> list:
    """Formularios de un cliente (01/12/2026, ITERRA): los vinculados a él y también los que llegaron con su
    mismo CUIT o mail pero quedaron en otro cliente (por ejemplo, un duplicado). Esos traen `otro_cliente_id`
    y `otro_cliente_nombre`, para avisar en la ficha."""
    cur.execute("SELECT cuit, email FROM clientes WHERE id = %s", (cliente_id,))
    c = cur.fetchone() or {}
    cuit = re.sub(r"\D", "", c.get("cuit") or "")
    mail = (c.get("email") or "").strip().lower()
    filas = respuestas_de(
        cur,
        "cliente_id = %s OR (%s <> '' AND regexp_replace(coalesce(datos->>'cuit', ''), '\\D', '', 'g') = %s) "
        "OR (%s <> '' AND lower(trim(coalesce(datos->>'email', ''))) = %s)",
        (cliente_id, cuit, cuit, mail, mail))
    otros = {f["cliente_id"] for f in filas if f.get("cliente_id") and f["cliente_id"] != cliente_id}
    nombres = {}
    if otros:
        cur.execute("SELECT id, nombre FROM clientes WHERE id = ANY(%s)", (list(otros),))
        nombres = {r["id"]: r["nombre"] for r in cur.fetchall()}
    for f in filas:
        if f.get("cliente_id") != cliente_id:
            f["otro_cliente_id"] = f.get("cliente_id")
            f["otro_cliente_nombre"] = nombres.get(f.get("cliente_id"))
    return filas


def descripcion_de(datos: dict):
    """Lo que el cliente contó de los servicios o productos de su marca (14/12/2026): el campo de la marca, el de
    la actividad o, en formularios viejos, cualquier campo de descripción. None si no escribió nada."""
    d = datos or {}
    for k in ("marca_descripcion", "actividad_descripcion"):
        if str(d.get(k) or "").strip():
            return str(d[k]).strip()
    for k, v in d.items():
        if "descrip" in str(k).lower() and isinstance(v, str) and v.strip():
            return v.strip()
    return None


def formularios_de_marca(cur, marca: str, excluir: list) -> list:
    """Formularios cuya marca (o empresa) se llama igual que el trabajo, aunque hayan quedado en otro cliente."""
    nombre = " ".join(str(marca or "").upper().split())
    if not nombre:
        return []
    filas = respuestas_de(
        cur,
        "upper(regexp_replace(btrim(coalesce(datos->>'marca_nombre', datos->>'empresa_nombre', '')), '\\s+', ' ', 'g')) = %s"
        " AND NOT (id = ANY(%s))", (nombre, list(excluir) or [0]))
    return filas


def respuestas_de(cur, donde: str, val) -> list:
    """Respuestas con sus archivos (sin el contenido) y las respuestas en orden
    legible. También la usa la ficha del cliente (cartera_api)."""
    cur.execute(f"SELECT * FROM formularios_respuestas WHERE {donde} ORDER BY recibido_en DESC", val)
    filas = cur.fetchall()
    if not filas:
        return []
    cur.execute("SELECT id, respuesta_id, campo, nombre, mime, tamano FROM formularios_archivos "
                "WHERE respuesta_id = ANY(%s) ORDER BY id", ([f["id"] for f in filas],))
    por_resp = {}
    for a in cur.fetchall():
        por_resp.setdefault(a["respuesta_id"], []).append(a)
    cur.execute("SELECT respuesta_id, editado_en, cambios FROM formularios_ediciones WHERE respuesta_id = ANY(%s) "
                "ORDER BY editado_en DESC, id DESC", ([f["id"] for f in filas],))
    ediciones = {}
    for e in cur.fetchall():
        ediciones.setdefault(e["respuesta_id"], []).append({"editado_en": e["editado_en"], "cambios": e["cambios"] or []})
    etiquetas = {s: {c["id"]: c["etiqueta"] for c in f["campos"]} for s, f in fc.FORMULARIOS.items()}
    ahora = _dt.datetime.now(_dt.timezone.utc)
    for f in filas:
        f["correcciones"] = ediciones.get(f["id"], [])
        vigente = f.get("edicion_token") and f.get("edicion_vence_en") and f["edicion_vence_en"] > ahora
        f["link_correccion"] = ({"ruta": ruta_correccion(f["formulario"], f["edicion_token"]), "vence_en": f["edicion_vence_en"],
                                 "creado_por": f.get("edicion_creado_por")} if vigente else None)
        f.pop("edicion_token", None)
        f["archivos"] = por_resp.get(f["id"], [])
        for a in f["archivos"]:
            a["etiqueta"] = etiquetas.get(f["formulario"], {}).get(a["campo"], a["campo"])
        f["respuestas"] = [{"etiqueta": k, "valor": v} for k, v in
                           fc.respuestas_legibles(f["formulario"], f["datos"] or {})]
        f["tipo_legible"] = fc.TIPO_LEGIBLE.get(f["tipo_persona"], f["tipo_persona"])
    return filas


def ruta_correccion(slug: str, token: str) -> str:
    return f"/formulario/{slug}?corregir={quote(token)}"


# ── Captcha (Cloudflare Turnstile) ─────────────────────────────────────────
# Se activa solo si Railway tiene TURNSTILE_SITE_KEY y TURNSTILE_SECRET_KEY.
# Sin esas variables el formulario sigue protegido por el campo trampa y el
# límite de envíos por conexión, pero sin captcha.
def _turnstile_activo() -> bool:
    return bool(os.environ.get("TURNSTILE_SITE_KEY") and os.environ.get("TURNSTILE_SECRET_KEY"))


def _captcha_ok(token: str, ip: str) -> bool:
    if not _turnstile_activo():
        return True
    if not token or len(token) > 2048:
        return False
    try:
        r = requests.post("https://challenges.cloudflare.com/turnstile/v0/siteverify",
                          data={"secret": os.environ["TURNSTILE_SECRET_KEY"], "response": token, "remoteip": ip},
                          timeout=10)
        return bool(r.json().get("success"))
    except Exception as e:  # noqa: BLE001 — si Cloudflare no responde, no se le traba el envío al cliente
        print(f"[formularios] Turnstile no respondió ({e}); se acepta el envío (sigue el límite por conexión)")
        return True


def crear_router(verificar_login, conexion) -> APIRouter:
    router = APIRouter()

    def rcur(conn):
        return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    def _marcas_por_cuit(cliente_id: int):
        """Al llegar un formulario, suma a la ficha del cliente las marcas de INPI con su CUIT (11/12/2026)."""
        try:
            import cartera
            r = cartera.sumar_marcas_por_cuit(conexion, cliente_id, usuario="formulario web")
            print(f"[formularios] cliente {cliente_id}: {len(r['sumadas'])} marca(s) sumada(s) por CUIT")
        except Exception as e:
            print(f"[formularios] marcas por CUIT del cliente {cliente_id}: {e}")

    def _aviso_en_segundo_plano(respuesta_id: int):
        # Cuenta, remitente y destinatarios: los de la pestaña Mails del panel.
        cfg_mail = mails_core.preparar("formularios")
        api_key = cfg_mail["api_key"]
        if not api_key:
            return  # lo manda el respaldo automático (scripts/notificar_formularios.py)
        try:
            with conexion() as conn:
                fc.avisar_respuesta(conn, respuesta_id, api_key, cfg_mail["remitente"],
                                    cfg_mail["destinatarios"], (os.environ.get("PANEL_URL") or fc.DEFAULT_PANEL).rstrip("/"))
        except Exception as e:  # noqa: BLE001 — queda pendiente para el respaldo
            print(f"[formularios] aviso de la respuesta {respuesta_id} no enviado: {e}")

    def _enviar_poder(respuesta_id: int) -> bool:
        """Persona física: arma el PDF del poder completo del estudio (el «Poder simple marcas» se mandó solo
        del 09 al 10/11/2026) con los datos que acaba de completar —de todos los titulares, si son varios— y se lo manda por mail
        (plantilla editable «poder_persona_fisica» de Mails). Nunca rompe el envío del formulario: si falla,
        el motivo queda en poder_error y devuelve False."""
        error = None
        try:
            with conexion() as conn:
                with rcur(conn) as cur:
                    cur.execute("SELECT c.*, r.datos AS datos_form FROM formularios_respuestas r JOIN clientes c ON c.id = r.cliente_id "
                                "WHERE r.id = %s", (respuesta_id,))
                    fila = cur.fetchone()
                    if not fila:
                        return False
                    datos = fila.pop("datos_form") or {}
                    email = (datos.get("email") or "").strip()
                    cur.execute("SELECT COUNT(*) AS n FROM formularios_respuestas WHERE id <> %s AND lower(datos->>'email') = lower(%s) "
                                "AND poder_enviado_en > now() - interval '24 hours'", (respuesta_id, email))
                    previos = cur.fetchone()["n"]
                    cur.execute("SELECT * FROM mails_config WHERE clave = %s", (fc.CLAVE_MAIL_PODER,))
                    guardada = cur.fetchone() or {}
                    apoderado = leer_apoderado(cur)
            if previos >= fc.PODER_MAX_24H:
                error = f"No se mandó: ya se enviaron {previos} poderes a este mail en las últimas 24 hs."
            else:
                hoy = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).date()
                # lo que completó en el formulario manda: titular 1 (sexo → El / La / El/La) y los demás titulares
                for k in ("nombre", "sexo", "dni", "domicilio", "localidad", "provincia"):
                    if datos.get(k):
                        fila[k] = datos[k]
                fila["tipo_persona"] = "fisica"
                d = poderes.propuesta(fila, hoy, fc.cotitulares(datos))
                pdf = poderes.generar_pdf(d, apoderado)
                cfg = mails_core.combinar(fc.CLAVE_MAIL_PODER, guardada)
                cuerpo_mail = fc.agregar_aviso_titulares(cfg["cuerpo"], d["firmantes"])
                asunto, cuerpo_html, texto = mails_core.render_prospecto(
                    cfg["asunto"], cuerpo_mail, fc.datos_mail_poder(datos), cfg.get("encabezado"),
                    simple=mails_core.es_simple(fc.CLAVE_MAIL_PODER))
                r = mails_cola.enviar_o_encolar(
                    conexion, cuenta=cfg["cuenta"], remitente=cfg["remitente"], responder_a=cfg["responder_a"], para=[email],
                    asunto=asunto, html=cuerpo_html, texto=texto,
                    adjuntos=[{"filename": poderes.nombre_archivo(d, "pdf"), "content": pdf}],
                    clave_mail=fc.CLAVE_MAIL_PODER, origen="formulario", al_enviar={"tabla": "formularios_respuestas", "id": respuesta_id})
                if r["en_cola"]:   # cupo de Resend agotado: sale solo después de las 21:00 (ver mails_cola.py)
                    error = mails_cola.AVISO_EN_COLA
                with conexion() as conn:
                    with conn.cursor() as cur:
                        cur.execute("INSERT INTO poderes_generados (cliente_id, datos, apoderado, generado_por) VALUES (%s, %s, %s, %s)",
                                    (fila["id"], json.dumps(d, ensure_ascii=False), apoderado, "formulario web"))
                    conn.commit()
        except Exception as e:  # noqa: BLE001 — el formulario ya está guardado: el aviso al equipo avisa igual
            error = str(e)[:500]
            print(f"[formularios] poder de la respuesta {respuesta_id} no enviado: {e}")
        try:
            with conexion() as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE formularios_respuestas SET poder_enviado_en = CASE WHEN %s IS NULL THEN now() END, "
                                "poder_error = %s WHERE id = %s", (error, error, respuesta_id))
                conn.commit()
        except Exception as e:  # noqa: BLE001
            print(f"[formularios] no se pudo anotar el poder de la respuesta {respuesta_id}: {e}")
        return error is None

    # ── Públicas ──────────────────────────────────────────────────────
    @router.get("/formulario", include_in_schema=False)
    @router.get("/formulario/", include_in_schema=False)
    def pagina_elegir_formulario():
        """Link único: el cliente elige Persona física o Persona jurídica y pasa a ese formulario."""
        r = FileResponse(os.path.join(STATIC, "formulario_elegir.html"))
        r.headers["Cache-Control"] = "no-cache"
        r.headers["X-Robots-Tag"] = "noindex"
        return r

    @router.get("/formulario/{slug}", include_in_schema=False)
    def pagina_formulario(slug: str):
        if slug not in fc.FORMULARIOS:
            raise HTTPException(status_code=404, detail="Formulario inexistente")
        r = FileResponse(os.path.join(STATIC, "formulario.html"))
        r.headers["Cache-Control"] = "no-cache"
        r.headers["X-Robots-Tag"] = "noindex"
        return r

    @router.get("/api/publico/formulario/{slug}")
    def definicion(slug: str):
        f = fc.FORMULARIOS.get(slug)
        if not f:
            raise HTTPException(status_code=404, detail="Formulario inexistente")
        return {"slug": slug, "tipo_persona": f["tipo_persona"], **{k: f[k] for k in ("titulo", "descripcion", "otro")},
                "campos": [{k: v for k, v in c.items() if k != "cliente"} for c in f["campos"]],
                "max_archivo": fc.MAX_ARCHIVO,
                "envia_poder": fc.ENVIAR_PODER_AUTOMATICO and f["tipo_persona"] == "fisica",
                "turnstile_site_key": os.environ.get("TURNSTILE_SITE_KEY") if _turnstile_activo() else None}

    @router.post("/api/publico/formulario/{slug}")
    async def enviar(slug: str, request: Request, background: BackgroundTasks):
        if slug not in fc.FORMULARIOS:
            raise HTTPException(status_code=404, detail="Formulario inexistente")
        try:
            largo = int(request.headers.get("content-length") or 0)
        except ValueError:
            largo = 0
        if largo > MAX_ENVIO:
            raise HTTPException(status_code=413, detail="Los archivos pesan demasiado (máximo 10 MB cada uno).")
        ip = _ip(request)
        _limite_envios(ip)
        try:
            form = await _leer_formulario(request)
        except _CuerpoExcedido:
            raise HTTPException(status_code=413, detail="Los archivos pesan demasiado (máximo 10 MB cada uno).")
        if (form.get("sitio_web") or "").strip():  # campo trampa invisible: solo lo llenan los robots
            return {"ok": True}
        if not _captcha_ok(str(form.get("cf-turnstile-response") or ""), ip):
            return JSONResponse(status_code=400, content={"detail": "No pudimos verificar que no seas un robot. "
                                                          "Esperá a que aparezca el tilde de verificación y volvé a enviar."})
        valores, archivos = {}, {}
        for clave, valor in form.multi_items():
            if hasattr(valor, "read"):
                contenido = await valor.read(fc.MAX_ARCHIVO + 1)
                if contenido:
                    archivos[clave] = (valor.filename or "archivo", valor.content_type or "", contenido)
            else:
                valores[clave] = str(valor)
        try:
            datos, validos = fc.validar(slug, valores, archivos)
        except fc.ErrorFormulario as e:
            return JSONResponse(status_code=400, content={"detail": str(e)})
        with conexion() as conn:
            with rcur(conn) as cur:
                res = fc.guardar_respuesta(cur, slug, datos, validos, ip)
            conn.commit()
        background.add_task(_aviso_en_segundo_plano, res["respuesta_id"])
        background.add_task(_marcas_por_cuit, res["cliente_id"])   # 11/12/2026: sus marcas de INPI a la ficha
        if fc.ENVIAR_PODER_AUTOMATICO and fc.FORMULARIOS[slug]["tipo_persona"] == "fisica":
            return {"ok": True, "poder_enviado": await run_in_threadpool(_enviar_poder, res["respuesta_id"])}
        return {"ok": True}

    # ── Corrección con link personal (público: el token es la llave) ──
    @router.get("/api/publico/formulario-correccion/{token}")
    def ver_correccion(token: str):
        with conexion() as conn:
            with rcur(conn) as cur:
                resp = fc.respuesta_por_token(cur, token)
                if not resp:
                    raise HTTPException(status_code=404, detail="Este link para corregir ya no está disponible: ya se usó o venció. "
                                                                "Pedinos uno nuevo.")
                archivos = fc.archivos_por_campo(cur, resp["id"])
        datos = resp["datos"] or {}
        # por si se equivocó de formulario: lo que ya completó, listo para pasarlo al otro (física ↔ jurídica)
        otros = {s: fc.datos_para_otro_formulario(datos, s) for s in fc.FORMULARIOS if s != resp["formulario"]}
        return {"slug": resp["formulario"], "datos": datos, "archivos": archivos, "datos_otro": otros,
                "recibido_en": resp["recibido_en"], "vence_en": resp["edicion_vence_en"]}

    @router.post("/api/publico/formulario-correccion/{token}")
    async def guardar_correccion(token: str, request: Request, background: BackgroundTasks):
        try:
            largo = int(request.headers.get("content-length") or 0)
        except ValueError:
            largo = 0
        if largo > MAX_ENVIO:
            raise HTTPException(status_code=413, detail="Los archivos pesan demasiado (máximo 10 MB cada uno).")
        ip = _ip(request)
        _limite_envios(ip)
        try:
            form = await _leer_formulario(request)
        except _CuerpoExcedido:
            raise HTTPException(status_code=413, detail="Los archivos pesan demasiado (máximo 10 MB cada uno).")
        if (form.get("sitio_web") or "").strip():  # campo trampa
            return {"ok": True}
        valores, archivos = {}, {}
        for clave, valor in form.multi_items():
            if hasattr(valor, "read"):
                contenido = await valor.read(fc.MAX_ARCHIVO + 1)
                if contenido:
                    archivos[clave] = (valor.filename or "archivo", valor.content_type or "", contenido)
            else:
                valores[clave] = str(valor)
        no_disponible = JSONResponse(status_code=404, content={"detail": "Este link para corregir ya no está disponible: "
                                                                         "ya se usó o venció. Pedinos uno nuevo."})
        with conexion() as conn:
            with rcur(conn) as cur:
                resp = fc.respuesta_por_token(cur, token, bloquear=True)
                if not resp:
                    return no_disponible
                # «cambiar_a»: se había equivocado de formulario y lo pasa al otro tipo (física ↔ jurídica)
                slug = valores.pop("cambiar_a", "") or resp["formulario"]
                if slug not in fc.FORMULARIOS:
                    conn.rollback()
                    return JSONResponse(status_code=400, content={"detail": "Formulario inexistente"})
                try:
                    datos, validos = fc.validar(slug, valores, archivos, existentes=set(fc.archivos_por_campo(cur, resp["id"])))
                except fc.ErrorFormulario as e:
                    conn.rollback()
                    return JSONResponse(status_code=400, content={"detail": str(e)})
                res = fc.aplicar_edicion(cur, resp, datos, validos, ip, slug_nuevo=slug)
            conn.commit()
        background.add_task(_aviso_en_segundo_plano, resp["id"])
        poder = None
        if fc.ENVIAR_PODER_AUTOMATICO and res["reenviar_poder"]:
            poder = await run_in_threadpool(_enviar_poder, resp["id"])
        return {"ok": True, "cambios": len(res["cambios"]), "poder_enviado": poder}

    # ── Del panel ─────────────────────────────────────────────────────
    @router.get("/api/formularios")
    def listar(estado: str = "", _: str = Depends(verificar_login)):
        cond, val = [], []
        if estado in ("nueva", "revisada", "archivada"):
            cond.append("r.estado = %s")
            val.append(estado)
        else:  # «todas» no incluye las archivadas
            cond.append("r.estado <> 'archivada'")
        donde = ("WHERE " + " AND ".join(cond)) if cond else ""
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute(
                    f"""
                    SELECT r.id, r.formulario, r.tipo_persona, r.estado, r.recibido_en, r.cliente_id, r.cliente_nuevo,
                           r.aviso_enviado_en, r.aviso_error, r.revisado_por, r.revisado_en, r.editado_en, r.ediciones,
                           r.datos->>'nombre' AS nombre, r.datos->>'cuit' AS cuit, r.datos->>'email' AS email,
                           COALESCE(NULLIF(r.datos->>'marca_nombre', ''), r.datos->>'empresa_nombre') AS marca, c.nombre AS cliente_nombre,
                           (SELECT COUNT(*) FROM formularios_archivos a WHERE a.respuesta_id = r.id) AS archivos
                    FROM formularios_respuestas r LEFT JOIN clientes c ON c.id = r.cliente_id
                    {donde} ORDER BY r.recibido_en DESC LIMIT 500
                    """,
                    val,
                )
                filas = cur.fetchall()
                cur.execute("SELECT COUNT(*) AS n FROM formularios_respuestas WHERE estado = 'nueva'")
                nuevas = cur.fetchone()["n"]
                cur.execute("SELECT COUNT(*) AS n FROM formularios_respuestas WHERE estado = 'archivada'")
                archivadas = cur.fetchone()["n"]
        return {"respuestas": filas, "nuevas": nuevas, "archivadas": archivadas,
                "formularios": [{"slug": "", "titulo": "El cliente elige: persona física o jurídica",
                                 "tipo": "Link único (recomendado)", "ruta": "/formulario"}]
                + [{"slug": s, "titulo": f["titulo"], "tipo": fc.TIPO_LEGIBLE[f["tipo_persona"]],
                    "ruta": f"/formulario/{s}"} for s, f in fc.FORMULARIOS.items()]}

    @router.get("/api/formularios/{rid}")
    def ver(rid: int, _: str = Depends(verificar_login)):
        with conexion() as conn:
            with rcur(conn) as cur:
                filas = respuestas_de(cur, "id = %s", (rid,))
        if not filas:
            raise HTTPException(status_code=404, detail="No existe esa respuesta")
        return filas[0]

    @router.post("/api/formularios/{rid}/estado")
    def cambiar_estado(rid: int, body: CambioEstado, usuario: str = Depends(verificar_login)):
        if body.estado not in ("nueva", "revisada", "archivada"):
            raise HTTPException(status_code=400, detail="Estado inválido")
        with conexion() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE formularios_respuestas SET estado = %s, revisado_por = %s, revisado_en = now() WHERE id = %s",
                    (body.estado, usuario if body.estado != "nueva" else None, rid),
                )
                if not cur.rowcount:
                    raise HTTPException(status_code=404, detail="No existe esa respuesta")
            conn.commit()
        return {"ok": True}

    @router.post("/api/formularios/{rid}/link-correccion")
    def link_correccion(rid: int, body: PedidoLink = PedidoLink(), usuario: str = Depends(verificar_login)):
        """Link personal para que el cliente corrija esta respuesta. Si ya hay uno vigente lo devuelve
        (salvo renovar=True, que lo reemplaza: el anterior deja de andar)."""
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT id, formulario, edicion_token, edicion_vence_en FROM formularios_respuestas "
                            "WHERE id = %s FOR UPDATE", (rid,))
                f = cur.fetchone()
                if not f:
                    raise HTTPException(status_code=404, detail="No existe esa respuesta")
                vigente = f["edicion_token"] and f["edicion_vence_en"] and f["edicion_vence_en"] > _dt.datetime.now(_dt.timezone.utc)
                if vigente and not body.renovar:
                    token, vence = f["edicion_token"], f["edicion_vence_en"]
                else:
                    token = fc.nuevo_token()
                    cur.execute("UPDATE formularios_respuestas SET edicion_token = %s, edicion_creado_en = now(), "
                                "edicion_vence_en = now() + make_interval(days => %s), edicion_creado_por = %s "
                                "WHERE id = %s RETURNING edicion_vence_en", (token, fc.EDICION_DIAS, usuario, rid))
                    vence = cur.fetchone()["edicion_vence_en"]
            conn.commit()
        return {"ruta": ruta_correccion(f["formulario"], token), "vence_en": vence}

    @router.delete("/api/formularios/{rid}/link-correccion")
    def anular_link_correccion(rid: int, _: str = Depends(verificar_login)):
        with conexion() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE formularios_respuestas SET edicion_token = NULL, edicion_vence_en = NULL WHERE id = %s", (rid,))
                if not cur.rowcount:
                    raise HTTPException(status_code=404, detail="No existe esa respuesta")
            conn.commit()
        return {"ok": True}

    @router.delete("/api/formularios/{rid}")
    def borrar(rid: int, _: str = Depends(verificar_login)):
        with conexion() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM formularios_respuestas WHERE id = %s", (rid,))
                if not cur.rowcount:
                    raise HTTPException(status_code=404, detail="No existe esa respuesta")
            conn.commit()
        return {"ok": True}

    @router.get("/api/formularios/archivos/{aid}")
    def archivo(aid: int, ver: bool = False, _: str = Depends(verificar_login)):
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT nombre, mime, contenido FROM formularios_archivos WHERE id = %s", (aid,))
                a = cur.fetchone()
        if not a:
            raise HTTPException(status_code=404, detail="No existe ese archivo")
        en_linea = ver and a["mime"] in MIME_VER_EN_LINEA
        nombre = a["nombre"].replace('"', "")
        disp = f"{'inline' if en_linea else 'attachment'}; filename*=UTF-8''{quote(nombre)}"
        return Response(content=bytes(a["contenido"]), media_type=a["mime"],
                        headers={"Content-Disposition": disp, "X-Content-Type-Options": "nosniff",
                                 "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"})

    # ── Poder para firmar ─────────────────────────────────────────────
    def _archivo_poder(d: dict, apoderado: str, formato: str) -> Response:
        if poderes.es_simple(d):
            if formato == "docx":
                contenido = poderes.generar_docx_simple(d)
                mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            else:
                formato, contenido, mime = "pdf", poderes.generar_pdf_simple(d), "application/pdf"
            nombre = poderes.nombre_archivo_simple(d, formato)
            return Response(content=contenido, media_type=mime,
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})
        if formato == "docx":
            contenido = poderes.generar_docx(d, apoderado)
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:
            formato, contenido, mime = "pdf", poderes.generar_pdf(d, apoderado), "application/pdf"
        nombre = poderes.nombre_archivo(d, formato)
        return Response(content=contenido, media_type=mime,
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})

    @router.get("/api/clientes/{cliente_id}/poder")
    def propuesta_poder(cliente_id: int, modelo: str = "", _: str = Depends(verificar_login)):
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT * FROM clientes WHERE id = %s", (cliente_id,))
                c = cur.fetchone()
                if not c:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                apoderado = leer_apoderado(cur)
        hoy = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).date()
        if modelo == poderes.MODELO_SIMPLE:
            return {"propuesta": poderes.propuesta_simple(c, hoy), "apoderado": poderes.APODERADO_SIMPLE}
        return {"propuesta": poderes.propuesta(c, hoy), "apoderado": apoderado}

    @router.post("/api/clientes/{cliente_id}/poder")
    def generar_poder(cliente_id: int, body: DatosPoder, formato: str = "pdf", usuario: str = Depends(verificar_login)):
        d = {k: (getattr(body, k) or "").strip() for k in DatosPoder.model_fields}
        if d["modelo"] not in ("", poderes.MODELO_SIMPLE):
            raise HTTPException(status_code=400, detail="Modelo de poder inválido")
        if d["modelo"] == poderes.MODELO_SIMPLE:
            d["tipo_persona"] = "fisica"
            if d["genero"] not in poderes.GENEROS:
                d["genero"] = "neutro"
            d["firmantes"] = poderes.firmantes(d)
        else:
            d.pop("modelo")
            d["genero"] = d["genero"] if d["genero"] in poderes.GENEROS else "masculino"
            d["firmantes"] = poderes.firmantes(d)
        if d["tipo_persona"] not in fc.TIPO_LEGIBLE:
            raise HTTPException(status_code=400, detail="Tipo de persona inválido")
        if not d["otorgante"] or not d["lugar"]:
            raise HTTPException(status_code=400, detail="Faltan los datos del otorgante o el lugar")
        if len(d["otorgante"]) > 3000 or any(len(d[k]) > 200 for k in ("lugar", "aclaracion", "cargo")):
            raise HTTPException(status_code=400, detail="Algún dato es demasiado largo")
        try:
            _dt.date.fromisoformat(d["fecha"])
        except ValueError:
            raise HTTPException(status_code=400, detail="Fecha inválida")
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT id FROM clientes WHERE id = %s", (cliente_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                apoderado = poderes.APODERADO_SIMPLE if poderes.es_simple(d) else leer_apoderado(cur)
                cur.execute("INSERT INTO poderes_generados (cliente_id, datos, apoderado, generado_por) VALUES (%s, %s, %s, %s)",
                            (cliente_id, json.dumps(d, ensure_ascii=False), apoderado, usuario))
            conn.commit()
        return _archivo_poder(d, apoderado, formato)

    @router.get("/api/clientes/{cliente_id}/toma-intervencion")
    def propuesta_toma(cliente_id: int, _: str = Depends(verificar_login)):
        """Marcas del cliente con los datos sugeridos; las que tienen oposición abierta vienen marcadas."""
        hoy = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).date()
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT * FROM clientes WHERE id = %s", (cliente_id,))
                c = cur.fetchone()
                if not c:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                cur.execute("SELECT * FROM cartera_marcas WHERE cliente_id = %s ORDER BY denominacion, acta", (cliente_id,))
                marcas = cur.fetchall()
        out = []
        for m in marcas:
            d = ti.propuesta(m, c, hoy)
            d["con_oposicion"] = bool(m.get("tuvo_oposicion")) and (m.get("estado_tramite") or "") not in ("Concedida", "Denegada")
            d["estado"] = m.get("estado_tramite") or ""
            out.append(d)
        out.sort(key=lambda d: not d["con_oposicion"])
        return {"marcas": out}

    @router.post("/api/clientes/{cliente_id}/toma-intervencion")
    def generar_toma(cliente_id: int, body: PedidoTomas, formato: str = "pdf", _: str = Depends(verificar_login)):
        """Un documento por marca; varias en PDF → un solo PDF (una hoja por marca); varias en Word → ZIP."""
        items = []
        for it in body.items:
            d = {k: (getattr(it, k) or "").strip() for k in DatosToma.model_fields}
            if not d["acta"] or not d["solicitante"]:
                raise HTTPException(status_code=400, detail="Falta el acta o el solicitante")
            if any(len(v) > 300 for v in d.values()):
                raise HTTPException(status_code=400, detail="Algún dato es demasiado largo")
            try:
                _dt.date.fromisoformat(d["fecha"])
            except ValueError:
                raise HTTPException(status_code=400, detail="Fecha inválida")
            items.append(d)
        if not items or len(items) > 50:
            raise HTTPException(status_code=400, detail="Elegí entre 1 y 50 marcas")
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT nombre FROM clientes WHERE id = %s", (cliente_id,))
                cli = cur.fetchone()
                if not cli:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                apoderado = leer_apoderado(cur)
        formato = "docx" if formato == "docx" else "pdf"
        if len(items) == 1:
            gen = ti.generar_docx if formato == "docx" else ti.generar_pdf
            contenido, nombre = gen(items[0], apoderado), ti.nombre_archivo(items[0], formato)
            mime = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document" if formato == "docx"
                    else "application/pdf")
        elif formato == "pdf":   # varias marcas en PDF: un solo archivo, una hoja por marca
            contenido, mime = _unir_pdfs([ti.generar_pdf(d, apoderado) for d in items]), "application/pdf"
            nombre = "Tomas_de_intervencion_" + (re.sub(r"[^A-Za-z0-9]+", "_", cli["nombre"]).strip("_")[:40] or "cliente") + ".pdf"
        else:
            contenido, mime = ti.generar_zip(items, apoderado, formato), "application/zip"
            nombre = "Tomas_de_intervencion_" + (re.sub(r"[^A-Za-z0-9]+", "_", cli["nombre"]).strip("_")[:40] or "cliente") + ".zip"
        return Response(content=contenido, media_type=mime,
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})

    @router.get("/api/clientes/{cliente_id}/desiste")
    def propuesta_desiste(cliente_id: int, _: str = Depends(verificar_login)):
        """Marcas del cliente con los datos sugeridos para el escrito de desistimiento (DESISTE)."""
        hoy = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).date()
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT * FROM clientes WHERE id = %s", (cliente_id,))
                c = cur.fetchone()
                if not c:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                cur.execute("SELECT * FROM cartera_marcas WHERE cliente_id = %s ORDER BY denominacion, acta", (cliente_id,))
                marcas = cur.fetchall()
                apoderado = leer_apoderado(cur)
        out = []
        for m in marcas:
            d = ds.propuesta(m, c, hoy)
            d["estado"] = m.get("estado_tramite") or ""
            out.append(d)
        return {"marcas": out, "apoderada": ds._nombre_apoderada(apoderado), "matricula": ti.matricula(apoderado)}

    @router.post("/api/clientes/{cliente_id}/desiste")
    def generar_desiste(cliente_id: int, body: PedidoDesiste, formato: str = "pdf", _: str = Depends(verificar_login)):
        """Un DESISTE por marca; varias en PDF → un solo PDF; varias en Word → ZIP."""
        items = []
        for it in body.items:
            d = {k: (getattr(it, k) or "").strip() for k in DatosDesiste.model_fields}
            if not d["acta"] or not d["marca"] or not d["titular"]:
                raise HTTPException(status_code=400, detail="Falta el acta, la marca o el titular")
            if any(len(v) > 400 for v in d.values()):
                raise HTTPException(status_code=400, detail="Algún dato es demasiado largo")
            items.append(d)
        if not items or len(items) > 50:
            raise HTTPException(status_code=400, detail="Elegí entre 1 y 50 marcas")
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT nombre FROM clientes WHERE id = %s", (cliente_id,))
                cli = cur.fetchone()
                if not cli:
                    raise HTTPException(status_code=404, detail="No existe ese cliente")
                apoderado = leer_apoderado(cur)
        formato = "docx" if formato == "docx" else "pdf"
        if len(items) == 1:
            gen = ds.generar_docx if formato == "docx" else ds.generar_pdf
            contenido, nombre = gen(items[0], apoderado), ds.nombre_archivo(items[0], formato)
            mime = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document" if formato == "docx"
                    else "application/pdf")
        elif formato == "pdf":   # varias marcas en PDF: un solo archivo, una hoja por marca
            contenido, mime = _unir_pdfs([ds.generar_pdf(d, apoderado) for d in items]), "application/pdf"
            nombre = "Desiste_" + (re.sub(r"[^A-Za-z0-9]+", "_", cli["nombre"]).strip("_")[:40] or "cliente") + ".pdf"
        else:
            contenido, mime = ds.generar_zip(items, apoderado, formato), "application/zip"
            nombre = "Desiste_" + (re.sub(r"[^A-Za-z0-9]+", "_", cli["nombre"]).strip("_")[:40] or "cliente") + ".zip"
        return Response(content=contenido, media_type=mime,
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})

    @router.get("/api/poderes/{pid}")
    def bajar_poder(pid: int, formato: str = "pdf", _: str = Depends(verificar_login)):
        with conexion() as conn:
            with rcur(conn) as cur:
                cur.execute("SELECT datos, apoderado FROM poderes_generados WHERE id = %s", (pid,))
                f = cur.fetchone()
        if not f:
            raise HTTPException(status_code=404, detail="No existe ese poder")
        return _archivo_poder(f["datos"], f["apoderado"], formato)

    @router.delete("/api/poderes/{pid}")
    def borrar_poder(pid: int, _: str = Depends(verificar_login)):
        with conexion() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM poderes_generados WHERE id = %s", (pid,))
            conn.commit()
        return {"ok": True}

    @router.get("/api/poderes-apoderado")
    def ver_apoderado(_: str = Depends(verificar_login)):
        with conexion() as conn:
            with rcur(conn) as cur:
                return {"texto": leer_apoderado(cur), "default": poderes.APODERADO_DEFAULT}

    @router.put("/api/poderes-apoderado")
    def guardar_apoderado(body: Apoderado, _: str = Depends(verificar_login)):
        t = " ".join((body.texto or "").split())
        if len(t) > 600:
            raise HTTPException(status_code=400, detail="El texto es demasiado largo")
        with conexion() as conn:
            with conn.cursor() as cur:
                if t:
                    cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES ('poder_apoderado', %s) "
                                "ON CONFLICT (clave) DO UPDATE SET valor = EXCLUDED.valor", (t,))
                else:  # vacío = volver al texto original
                    cur.execute("DELETE FROM vigilancia_config WHERE clave = 'poder_apoderado'")
            conn.commit()
        return {"ok": True}

    return router

