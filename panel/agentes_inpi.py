"""
Mapa de agentes (pantalla /agentes): el listado completo de agentes de la propiedad industrial matriculados
en INPI, el mismo que muestra el «Mapa de Agentes» del portal (portaltramites.inpi.gob.ar/InfoPortal/Agentes).

De dónde sale: el mapa del portal pide, por cada provincia que se toca,
    GET /InfoPortal/ListarAgentesPorProvincia?id_provincia=N
y recibe una lista JSON con numeroAgente, matricula, nombre, correoElectronico, telefono, domicilioReal y
localidad. El portal no tiene un listado completo ni buscador: acá se piden las 26 provincias (incluidas Islas
Malvinas y Antártida, que hoy vuelven vacías) y se guardan en la tabla `agentes_inpi`. El 11/12/2026 eran
2.550 agentes (1.378 en CABA, 549 en Buenos Aires, 183 en Córdoba, 131 en Santa Fe…). Igual que el portal, se
saltea el agente con numeroAgente 0.

La matrícula no siempre es el número de agente: 1.403 de 2.550 tienen el formato «A-2033» (número 2033).
Por eso la búsqueda por matrícula acepta «2033», «A-2033» o «a 2033» y compara por los dígitos.

Actualización (`sincronizar`): se piden las provincias de a una, con una pausa entre pedidos. Si alguna
provincia falla o el total baja a menos de la mitad de los vigentes guardados, NO se toca nada (para no dar de
baja a medio padrón por un corte de INPI). Los que dejan de aparecer quedan con `vigente = false` y `baja_en`
(no se borran: se ve cuándo dejaron de figurar). Cada corrida queda en `agentes_inpi_sync`.
La corre el panel solo (hilo de `iniciar`): al arrancar si la tabla está vacía y después una vez por semana,
de noche (23 a 6 hs). También con el botón «Actualizar desde INPI» de la pantalla.

Sin FastAPI: las rutas están en agentes_inpi_api.py.
"""

import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import requests

import inpi_lead

BASE = inpi_lead.BASE
URL_MAPA = f"{BASE}/InfoPortal/Agentes"
URL_LISTA = f"{BASE}/InfoPortal/ListarAgentesPorProvincia"
ART = timezone(timedelta(hours=-3))

# id_provincia del mapa del portal → nombre (los ids y nombres son los del SVG del portal).
PROVINCIAS = {
    1: "Ciudad Autónoma de Buenos Aires", 24: "Buenos Aires", 2: "Catamarca", 3: "Chaco", 4: "Chubut",
    5: "Córdoba", 6: "Corrientes", 7: "Entre Ríos", 8: "Formosa", 9: "Jujuy", 10: "La Pampa", 11: "La Rioja",
    12: "Mendoza", 13: "Misiones", 14: "Neuquén", 15: "Río Negro", 16: "Salta", 17: "San Juan", 18: "San Luis",
    19: "Santa Cruz", 20: "Santa Fe", 25: "Santiago del Estero", 26: "Tierra del Fuego", 23: "Tucumán",
    99: "Islas Malvinas", 98: "Antártida",
}

PAUSA_SEGUNDOS = 1.0
TIMEOUT = (8, 30)
DIAS_ENTRE_ACTUALIZACIONES = 7
LOCK_SYNC = 4711250          # pg_try_advisory_lock: una sola actualización a la vez (aunque haya 2 instancias)

ESQUEMA = """
CREATE TABLE IF NOT EXISTS agentes_inpi (
    numero_agente   INTEGER PRIMARY KEY,
    matricula       TEXT NOT NULL DEFAULT '',
    nombre          TEXT NOT NULL DEFAULT '',
    correo          TEXT NOT NULL DEFAULT '',
    telefono        TEXT NOT NULL DEFAULT '',
    domicilio       TEXT NOT NULL DEFAULT '',
    localidad       TEXT NOT NULL DEFAULT '',
    provincia_id    INTEGER,
    provincia       TEXT NOT NULL DEFAULT '',
    vigente         BOOLEAN NOT NULL DEFAULT true,
    alta_en         TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
    cambiado_en     TIMESTAMPTZ,
    baja_en         TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_agentes_inpi_provincia ON agentes_inpi(provincia_id);
CREATE TABLE IF NOT EXISTS agentes_inpi_sync (
    id        SERIAL PRIMARY KEY,
    inicio    TIMESTAMPTZ NOT NULL DEFAULT now(),
    fin       TIMESTAMPTZ,
    origen    TEXT NOT NULL DEFAULT '',
    ok        BOOLEAN,
    total     INTEGER,
    altas     INTEGER,
    bajas     INTEGER,
    cambios   INTEGER,
    error     TEXT
);
"""

CAMPOS = ("matricula", "nombre", "correo", "telefono", "domicilio", "localidad", "provincia_id", "provincia")


class AgentesError(Exception):
    """Error para mostrar en la pantalla (INPI no responde, respuesta rara, etc.)."""


# ── Texto ──────────────────────────────────────────────────────────────────

def comparable(texto) -> str:
    """Mayúsculas, sin tildes y solo letras, números, @ y . («José  Pérez» → «JOSE PEREZ»)."""
    sin = "".join(c for c in unicodedata.normalize("NFKD", str(texto or "")) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^A-Z0-9@. ]", " ", sin.upper()).split())


def digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


def _limpio(v) -> str:
    return " ".join(str(v or "").split())


def normalizar(fila: dict, provincia_id: int):
    """Una fila del JSON de INPI → fila de la tabla. None si no es un agente (numeroAgente 0 o vacío)."""
    try:
        numero = int(str(fila.get("numeroAgente") or "0").strip() or 0)
    except ValueError:
        return None
    if numero <= 0:
        return None
    return {
        "numero_agente": numero,
        "matricula": _limpio(fila.get("matricula")) or str(numero),
        "nombre": _limpio(fila.get("nombre")),
        "correo": _limpio(fila.get("correoElectronico")).lower(),
        "telefono": _limpio(fila.get("telefono")),
        "domicilio": _limpio(fila.get("domicilioReal")),
        "localidad": _limpio(fila.get("localidad")),
        "provincia_id": provincia_id,
        "provincia": PROVINCIAS.get(provincia_id, str(provincia_id)),
    }


# ── INPI ───────────────────────────────────────────────────────────────────

def _bloqueado(texto: str) -> bool:
    return "Web Page Blocked" in texto or "Attack ID" in texto


def descargar(pausa: float = PAUSA_SEGUNDOS, sesion=None) -> list:
    """Todas las provincias de INPI → lista de filas normalizadas (sin repetir número de agente).
    Levanta AgentesError si alguna provincia falla: o se tiene el padrón completo, o nada."""
    s = sesion or requests.Session()
    s.headers.update(inpi_lead.HEADERS)
    try:
        s.get(URL_MAPA, timeout=TIMEOUT)          # cookies de la página, como el navegador
    except requests.RequestException:
        pass                                       # el listado anda igual sin ellas
    por_numero = {}
    for i, pid in enumerate(PROVINCIAS):
        if i and pausa:
            time.sleep(pausa)
        try:
            r = s.get(URL_LISTA, params={"id_provincia": pid}, timeout=TIMEOUT,
                      headers={"Referer": URL_MAPA, "X-Requested-With": "XMLHttpRequest",
                               "Accept": "application/json, text/javascript, */*; q=0.01"})
        except requests.RequestException as e:
            raise AgentesError(f"INPI no respondió al pedir {PROVINCIAS[pid]}: {e.__class__.__name__}")
        if r.status_code != 200 or _bloqueado(r.text):
            raise AgentesError(f"INPI rechazó el pedido de {PROVINCIAS[pid]} (HTTP {r.status_code}).")
        try:
            datos = r.json()
        except ValueError:
            raise AgentesError(f"INPI devolvió algo que no es el listado para {PROVINCIAS[pid]}.")
        if not isinstance(datos, list):
            raise AgentesError(f"INPI devolvió algo que no es el listado para {PROVINCIAS[pid]}.")
        for f in datos:
            n = normalizar(f, pid) if isinstance(f, dict) else None
            if n:
                por_numero.setdefault(n["numero_agente"], n)
    return list(por_numero.values())


# ── Base ───────────────────────────────────────────────────────────────────

_tablas_ok = False


def asegurar_tablas(conn):
    """Crea las tablas si faltan (una vez por proceso)."""
    global _tablas_ok
    if _tablas_ok:
        return
    with conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '5s'")
        cur.execute(ESQUEMA)
    conn.commit()
    _tablas_ok = True


def guardar(conn, filas: list, minimo_proporcion: float = 0.5) -> dict:
    """Upsert del padrón completo. Devuelve {total, altas, bajas, cambios}.
    Si `filas` es mucho más chico que lo vigente guardado, no toca nada (AgentesError)."""
    if not filas:
        raise AgentesError("INPI devolvió el listado vacío: no se actualizó nada.")
    with conn.cursor() as cur:
        cur.execute("SELECT numero_agente, matricula, nombre, correo, telefono, domicilio, localidad, "
                    "provincia_id, provincia, vigente FROM agentes_inpi")
        actuales = {r[0]: dict(zip(("numero_agente",) + CAMPOS + ("vigente",), r)) for r in cur.fetchall()}
        vigentes = sum(1 for a in actuales.values() if a["vigente"])
        if vigentes and len(filas) < vigentes * minimo_proporcion:
            raise AgentesError(f"INPI devolvió {len(filas)} agentes y en el panel hay {vigentes} vigentes: "
                               "parece un corte de INPI, no se actualizó nada.")
        altas = cambios = 0
        vistos = set()
        for f in filas:
            n = f["numero_agente"]
            vistos.add(n)
            a = actuales.get(n)
            if a is None:
                altas += 1
                cur.execute(
                    "INSERT INTO agentes_inpi (numero_agente, matricula, nombre, correo, telefono, domicilio, localidad, "
                    "provincia_id, provincia) VALUES (%(numero_agente)s, %(matricula)s, %(nombre)s, %(correo)s, "
                    "%(telefono)s, %(domicilio)s, %(localidad)s, %(provincia_id)s, %(provincia)s)", f)
                continue
            distinto = any((a[c] or "") != (f[c] or "") for c in CAMPOS) or not a["vigente"]
            if distinto:
                cambios += 1
            cur.execute(
                "UPDATE agentes_inpi SET matricula=%(matricula)s, nombre=%(nombre)s, correo=%(correo)s, "
                "telefono=%(telefono)s, domicilio=%(domicilio)s, localidad=%(localidad)s, provincia_id=%(provincia_id)s, "
                "provincia=%(provincia)s, vigente=true, baja_en=NULL, actualizado_en=now()"
                + (", cambiado_en=now()" if distinto else "") + " WHERE numero_agente=%(numero_agente)s", f)
        bajas_ids = [n for n, a in actuales.items() if a["vigente"] and n not in vistos]
        if bajas_ids:
            cur.execute("UPDATE agentes_inpi SET vigente=false, baja_en=now() WHERE numero_agente = ANY(%s)", (bajas_ids,))
    conn.commit()
    return {"total": len(filas), "altas": altas, "bajas": len(bajas_ids), "cambios": cambios}


_en_curso = threading.Lock()


def sincronizar(conexion, origen: str = "manual", pausa: float = PAUSA_SEGUNDOS) -> dict:
    """Baja el padrón de INPI y lo guarda. Devuelve el resumen (o {'ocupado': True} si ya hay una corriendo)."""
    if not _en_curso.acquire(blocking=False):
        return {"ocupado": True}
    try:
        with conexion() as conn:
            asegurar_tablas(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_SYNC,))
                if not cur.fetchone()[0]:
                    return {"ocupado": True}
                cur.execute("INSERT INTO agentes_inpi_sync (origen) VALUES (%s) RETURNING id", (origen,))
                sid = cur.fetchone()[0]
            conn.commit()
            try:
                filas = descargar(pausa=pausa)
                res = guardar(conn, filas)
                with conn.cursor() as cur:
                    cur.execute("UPDATE agentes_inpi_sync SET fin=now(), ok=true, total=%s, altas=%s, bajas=%s, cambios=%s "
                                "WHERE id=%s", (res["total"], res["altas"], res["bajas"], res["cambios"], sid))
                conn.commit()
                print(f"[agentes] actualizado ({origen}): {res}")
                return {"ok": True, **res}
            except Exception as e:  # noqa: BLE001
                conn.rollback()
                msg = str(e) if isinstance(e, AgentesError) else f"Error inesperado: {e.__class__.__name__}: {e}"
                with conn.cursor() as cur:
                    cur.execute("UPDATE agentes_inpi_sync SET fin=now(), ok=false, error=%s WHERE id=%s", (msg[:500], sid))
                conn.commit()
                print(f"[agentes] falló la actualización ({origen}): {msg}")
                return {"ok": False, "error": msg}
            finally:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (LOCK_SYNC,))
                conn.commit()
    finally:
        _en_curso.release()


def en_curso() -> bool:
    if _en_curso.acquire(blocking=False):
        _en_curso.release()
        return False
    return True


def toca_actualizar(ultima_ok, cantidad: int, ahora: datetime) -> bool:
    """Tabla vacía → ya. Si no, una vez por semana y solo de noche (23 a 6 hs de Argentina)."""
    if not cantidad:
        return True
    local = ahora.astimezone(ART)
    if not (local.hour >= 23 or local.hour < 6):
        return False
    return ultima_ok is None or ahora - ultima_ok >= timedelta(days=DIAS_ENTRE_ACTUALIZACIONES)


def iniciar(conexion):
    """Hilo del panel: revisa cada 30 minutos si toca actualizar el padrón."""
    def bucle():
        time.sleep(90)
        while True:
            try:
                with conexion() as conn:
                    asegurar_tablas(conn)
                    with conn.cursor() as cur:
                        cur.execute("SELECT count(*) FROM agentes_inpi")
                        cantidad = cur.fetchone()[0]
                        cur.execute("SELECT max(inicio) FROM agentes_inpi_sync WHERE ok")
                        ultima = cur.fetchone()[0]
                        # Tras un fallo, no reintentar enseguida (cada 6 horas como mucho).
                        cur.execute("SELECT max(inicio) FROM agentes_inpi_sync WHERE ok IS NOT TRUE")
                        ultimo_fallo = cur.fetchone()[0]
                ahora = datetime.now(timezone.utc)
                reciente_fallo = ultimo_fallo and (ultima is None or ultimo_fallo > ultima) \
                    and ahora - ultimo_fallo < timedelta(hours=6)
                if not reciente_fallo and toca_actualizar(ultima, cantidad, ahora):
                    sincronizar(conexion, origen="automática")
            except Exception as e:  # noqa: BLE001
                print(f"[agentes] falló la revisión del padrón: {e}")
            time.sleep(1800)

    hilo = threading.Thread(target=bucle, name="agentes-inpi", daemon=True)
    hilo.start()
    return hilo
