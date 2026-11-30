"""
Juez de la vigilancia marcaria con Claude (API de Anthropic).

El motor de similitud (similitud.py) es barato y no se le escapa nada, pero
con reglas fijas no puede juzgar la impresión de conjunto, cuál es el elemento
dominante de cada marca ni qué palabras son descriptivas del rubro. Por eso,
desde el 12/11/2026, cada par que el motor propone (marca del cliente contra
solicitud nueva) lo evalúa Claude como lo haría un examinador del INPI, y la
alerta solo se muestra si el veredicto alcanza la sensibilidad elegida para
esa marca (ficha de la marca → Vigilancia).

Dos pasos para que salga barato sin perder criterio:
  1. Haiku evalúa todos los pares.
  2. Los que Haiku marca como idéntica, confundible o cercana los vuelve a
     mirar Sonnet, y vale el veredicto de Sonnet.

Qué se le manda: solo datos públicos del boletín y del expediente (los dos
nombres, tipo, clases y su relación, cuán comunes son en la clase las
palabras que comparten y, desde el 13/11/2026, la protección/limitación de
productos y servicios de cada una). Nada del cliente (ni su nombre ni sus
datos de contacto).

Variables de entorno:
  ANTHROPIC_API_KEY     la clave (sin ella, la vigilancia funciona igual con
                        las reglas y el panel avisa que el juez está apagado)
  JUEZ_MODELO_RAPIDO    por defecto claude-haiku-5-5
  JUEZ_MODELO_FINO      por defecto claude-sonnet-5-5

Sin FastAPI: lo usan scripts/vigilancia.py, el panel y las pruebas.
"""

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

URL = "https://api.anthropic.com/v1/messages"
VERSION_API = "2023-06-01"
MODELO_RAPIDO = "claude-haiku-5-5"
MODELO_FINO = "claude-sonnet-5-5"
HILOS = 8
TIMEOUT = 60

VEREDICTOS = ("identica", "confundible", "cercana", "no_confundible")
VEREDICTO_LEGIBLE = {"identica": "Idéntica", "confundible": "Confundible", "cercana": "Cercana",
                     "no_confundible": "No confundible"}

# Qué veredictos se muestran como alerta según la sensibilidad de cada marca.
SENSIBILIDADES = {
    "identicas": ("Solo idénticas", ("identica",)),
    "similares": ("Similares", ("identica", "confundible")),
    "amplia": ("Amplia", ("identica", "confundible", "cercana")),
}
SENSIBILIDAD_DEFAULT = "similares"

# Encabezado corto de cada clase de Niza (13.ª ed.), para que el juez sepa de qué rubro hablamos.
NIZA = {
    1: "productos químicos", 2: "pinturas y barnices", 3: "cosméticos, perfumes y productos de limpieza",
    4: "aceites industriales, combustibles y velas", 5: "productos farmacéuticos, veterinarios y suplementos",
    6: "metales y productos metálicos", 7: "máquinas y máquinas herramientas", 8: "herramientas de mano",
    9: "aparatos electrónicos y científicos, software", 10: "aparatos médicos",
    11: "iluminación, calefacción, refrigeración y aire acondicionado", 12: "vehículos y sus repuestos",
    13: "armas de fuego y pirotecnia", 14: "joyería y relojería", 15: "instrumentos musicales",
    16: "papel, imprenta y papelería", 17: "caucho, plásticos y aislantes", 18: "cuero, bolsos, valijas y paraguas",
    19: "materiales de construcción no metálicos", 20: "muebles", 21: "utensilios de cocina y del hogar",
    22: "cuerdas, redes y lonas", 23: "hilos", 24: "tejidos y ropa de cama y mesa", 25: "ropa, calzado y sombrerería",
    26: "mercería y adornos", 27: "alfombras y revestimientos de suelo", 28: "juegos, juguetes y artículos deportivos",
    29: "carne, lácteos, conservas y aceites comestibles", 30: "café, harinas, panadería, golosinas y condimentos",
    31: "productos agrícolas frescos y alimento para animales", 32: "cervezas y bebidas sin alcohol",
    33: "bebidas alcohólicas", 34: "tabaco y artículos para fumadores",
    35: "publicidad, gestión de negocios y venta minorista y mayorista", 36: "seguros, finanzas e inmobiliarias",
    37: "construcción, instalación y reparación", 38: "telecomunicaciones", 39: "transporte, logística y viajes",
    40: "tratamiento de materiales e impresión", 41: "educación, entretenimiento, deportes y cultura",
    42: "servicios tecnológicos y de software", 43: "restaurantes, bares y alojamiento",
    44: "servicios médicos, veterinarios, estética y agricultura", 45: "servicios jurídicos, de seguridad y personales",
}

PROMPT = """Sos un agente de la propiedad industrial de Argentina que hace vigilancia de marcas para un estudio. El sistema del estudio compara cada solicitud nueva publicada (o recién presentada) en el INPI con las marcas de sus clientes y te pasa un par: la MARCA DEL CLIENTE y la SOLICITUD NUEVA de un tercero. Tenés que decidir si vale la pena avisarle al cliente para que evalúe oponerse (art. 13 de la Ley 22.362: 30 días corridos desde la publicación).

Juzgá como un examinador del INPI:
1. Impresión de conjunto: compará las marcas completas, como las vería y oiría un consumidor argentino, no letra por letra.
2. Elemento dominante: identificá la parte distintiva de cada marca. Las palabras descriptivas del rubro (TURISMO o VIAJES en la clase 39, CAFE en la 43, PADEL en deportes, LAB en farmacia), las genéricas o de uso común (TODO, CASA, CLUB, GRUPO, MAS) y las formas societarias no dan exclusividad: si lo único que comparten es una de esas, no son confundibles. El sistema te dice cuántas solicitudes de la clase usaron en los últimos 18 meses cada palabra compartida: muchas apariciones = palabra común.
3. Parecido fonético en castellano rioplatense (C/S/Z, B/V, LL/Y suenan igual; H muda), gráfico y conceptual. Pronunciá cada marca entera: si en su conjunto suenan casi igual (SUSPENSYS / SUSPENCITY, NEXALABS / NOXALAB), son confundibles aunque compartan una raíz descriptiva.
4. Conceptual: una traducción o sinónimo cuenta solo si es evidente para el público argentino y afecta al elemento dominante (NET = RED, SUN = SOL sí). Asociaciones rebuscadas, juegos de palabras forzados o palabras que solo coinciden en otro idioma no cuentan (MANAR contra FLUX, TIMBEROS contra BOIS: no son confundibles).
5. Clases: misma clase pesa más; clase relacionada, algo menos; clase sin relación, solo si las marcas son idénticas o la del cliente es muy conocida.
6. Una marca corta e inventada (de fantasía) se confunde con menos diferencia que una formada por palabras comunes.
7. En marcas mixtas o figurativas solo ves el texto, no el logo: no supongas nada del dibujo.
8. Productos y servicios: si te paso la protección o limitación de cada marca (lo que figura en el expediente), comparalos como el INPI: idénticos, uno incluido en el otro («suplementos nutricionales» dentro de «suplementos alimenticios para personas»), relacionados (mismo canal o mismo público) o distintos. Productos idénticos o incluidos suben el riesgo aunque los nombres no sean idénticos; productos claramente distintos dentro de la misma clase lo bajan, salvo que las marcas sean idénticas o la del cliente sea muy conocida. «Toda la clase» cubre todo. Si falta el dato de alguna, juzgá con la clase. Mencioná los productos en la razón cuando pesen.

Veredictos posibles:
- "identica": mismo elemento distintivo, con diferencias mínimas (espacios, signos, plural, una palabra descriptiva agregada).
- "confundible": riesgo real de confusión del elemento dominante en la misma clase o una relacionada. Vale la pena avisar al cliente.
- "cercana": comparten algo relevante, pero las diferencias son claras; un agente lo miraría, aunque probablemente no se oponga.
- "no_confundible": lo que comparten es descriptivo, genérico o de uso común, el parecido es forzado o no hay parecido real.

Nivel de riesgo para el cliente: "alta", "media" o "baja".

Respondé SOLO con un objeto JSON, sin texto antes ni después:
{"veredicto": "identica|confundible|cercana|no_confundible", "nivel": "alta|media|baja", "dominante_cliente": "...", "dominante_nueva": "...", "razon": "una o dos oraciones cortas en castellano (máximo 50 palabras), concretas, para el equipo del estudio"}"""


class ErrorJuez(Exception):
    pass


def clave() -> str:
    return (os.environ.get("ANTHROPIC_API_KEY") or "").strip()


def configurado() -> bool:
    return bool(clave())


def modelos():
    return ((os.environ.get("JUEZ_MODELO_RAPIDO") or MODELO_RAPIDO).strip(),
            (os.environ.get("JUEZ_MODELO_FINO") or MODELO_FINO).strip())


# Precio por millón de tokens (USD): entrada, salida y lectura de caché (precios publicados en
# platform.claude.com, 13/11/2026; Haiku 5.5 hasta 100.000 tokens por pedido). Escribir la caché
# cuesta 1,25× la entrada. Si Anthropic cambia los precios, se cambian acá («💲 Consumo IA» del panel).
PRECIOS = {"haiku": (0.10, 0.50, 0.01), "sonnet": (2.0, 10.0, 0.10), "opus": (4.0, 20.0, 0.20)}


def precio_de(modelo: str):
    m = (modelo or "").lower()
    for k, v in PRECIOS.items():
        if k in m:
            return v
    return PRECIOS["sonnet"]  # desconocido: el más caro de los dos que usamos


class Uso:
    """Tokens usados en una corrida, por modelo (para el reporte y el costo)."""

    def __init__(self):
        self._l = threading.Lock()
        self.llamadas = 0
        self.entrada = 0
        self.salida = 0
        self.cache = 0
        self.errores = 0
        self.por_modelo = {}

    def sumar(self, u: dict, modelo: str = ""):
        ent = int(u.get("input_tokens") or 0)
        esc = int(u.get("cache_creation_input_tokens") or 0)
        lee = int(u.get("cache_read_input_tokens") or 0)
        sal = int(u.get("output_tokens") or 0)
        with self._l:
            self.llamadas += 1
            self.entrada += ent + esc
            self.cache += lee
            self.salida += sal
            d = self.por_modelo.setdefault(modelo or "?", {"llamadas": 0, "entrada": 0, "cache_escrita": 0,
                                                           "cache_leida": 0, "salida": 0})
            d["llamadas"] += 1
            d["entrada"] += ent
            d["cache_escrita"] += esc
            d["cache_leida"] += lee
            d["salida"] += sal

    def absorber(self, otro: "Uso") -> None:
        """Suma lo de otro Uso (el de un par) a este (el de la corrida)."""
        with self._l:
            self.llamadas += otro.llamadas
            self.entrada += otro.entrada
            self.cache += otro.cache
            self.salida += otro.salida
            self.errores += otro.errores
            if otro.problema and not self.problema:
                self.problema = otro.problema
            for m, d in otro.por_modelo.items():
                t = self.por_modelo.setdefault(m, {k: 0 for k in d})
                for k, v in d.items():
                    t[k] = t.get(k, 0) + v

    def costo(self) -> float:
        """USD de lo usado, con el precio de cada modelo."""
        total = 0.0
        for modelo, d in self.por_modelo.items():
            p_in, p_out, p_cache = precio_de(modelo)
            total += (d["entrada"] * p_in + d["cache_escrita"] * p_in * 1.25 + d["cache_leida"] * p_cache
                      + d["salida"] * p_out) / 1e6
        return round(total, 6)

    def error(self, mensaje: str = ""):
        with self._l:
            self.errores += 1
            p = problema_de(mensaje)
            if p and not getattr(self, "problema", None):
                self.problema = p

    problema = None

    def resumen(self) -> dict:
        return {"llamadas_ia": self.llamadas, "tokens_entrada": self.entrada, "tokens_cache": self.cache,
                "tokens_salida": self.salida, "errores_ia": self.errores}


def pedir(sistema: str, texto: str, modelo: str, max_tokens: int = 1200, uso: Uso = None, cachear: bool = True) -> str:
    """Una llamada a la API de mensajes. Reintenta ante límites o caídas. Levanta ErrorJuez."""
    k = clave()
    if not k:
        raise ErrorJuez("Falta ANTHROPIC_API_KEY")
    # Sin «temperature»: los modelos 5.x no la aceptan (HTTP 400 «temperature is deprecated»).
    cuerpo = {"model": modelo, "max_tokens": max_tokens,
              # La caché solo conviene si llegan varios pedidos con el mismo texto en 5 minutos (el juez, en
              # tandas); para un pedido suelto (conceptos) escribirla cuesta 1,25× y nadie la lee.
              "system": [{"type": "text", "text": sistema, **({"cache_control": {"type": "ephemeral"}} if cachear else {})}],
              "messages": [{"role": "user", "content": texto}]}
    cab = {"x-api-key": k, "anthropic-version": VERSION_API, "content-type": "application/json"}
    ultimo = ""
    for intento in range(4):
        try:
            r = requests.post(URL, headers=cab, json=cuerpo, timeout=TIMEOUT)
        except requests.RequestException as e:
            ultimo = f"sin conexión ({type(e).__name__})"
            time.sleep(2 * (intento + 1))
            continue
        if r.status_code == 200:
            d = r.json()
            if uso:
                uso.sumar(d.get("usage") or {}, modelo)
            if d.get("stop_reason") == "max_tokens":
                # Respuesta cortada: se cobró igual; reintentar con el mismo tope no sirve.
                raise ErrorJuez(f"respuesta cortada al llegar a max_tokens={max_tokens}")
            return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
        try:
            detalle = r.json().get("error", {}).get("message", "")
        except ValueError:
            detalle = r.text[:200]
        ultimo = f"HTTP {r.status_code}: {detalle}"
        if r.status_code in (429, 500, 502, 503, 504, 529):
            time.sleep(min(30, 3 * (intento + 1) ** 2))
            continue
        break
    if uso:
        uso.error(ultimo)
    raise ErrorJuez(ultimo or "La API no respondió")


def _json_de(texto: str):
    """El primer objeto JSON de la respuesta (tolera texto alrededor y saltos de línea dentro de las comillas)."""
    texto = texto or ""
    i = texto.find("{")
    while i != -1:
        try:
            obj, _ = json.JSONDecoder(strict=False).raw_decode(texto[i:])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        i = texto.find("{", i + 1)
    return None


def _clase(c) -> str:
    if c in (None, ""):
        return "sin dato"
    try:
        return f"{int(c)} ({NIZA.get(int(c), '?')})"
    except (TypeError, ValueError):
        return str(c)


TIPOS = {"D": "denominativa", "M": "mixta (con logo)", "F": "figurativa", "T": "tridimensional"}


def texto_par(par: dict) -> str:
    """El mensaje para el juez. `par` trae: marca_cliente, clases_cliente, tipo_cliente, marca_nueva,
    clase_nueva, tipo_nuevo, relacion ('misma'|'relacionada'|'distinta'|'desconocida'),
    motivos (los del motor) y compartidas [(palabra, apariciones en la clase)]."""
    clases_cli = ", ".join(_clase(c) for c in (par.get("clases_cliente") or [])) or "sin dato"
    rel = {"misma": "misma clase", "relacionada": "clases distintas pero relacionadas",
           "distinta": "clases sin relación", "desconocida": "relación de clases sin confirmar"}.get(par.get("relacion"), "")
    lineas = [
        f"MARCA DEL CLIENTE: «{par.get('marca_cliente') or ''}» · {TIPOS.get((par.get('tipo_cliente') or '')[:1].upper(), 'tipo sin dato')} · clase(s) {clases_cli}",
        f"SOLICITUD NUEVA: «{par.get('marca_nueva') or ''}» · {TIPOS.get((par.get('tipo_nuevo') or '')[:1].upper(), 'tipo sin dato')} · clase {_clase(par.get('clase_nueva'))}",
        f"Relación de clases: {rel}.",
    ]
    if par.get("productos_cliente"):
        lineas.append(f"Productos/servicios de la marca del cliente: {par['productos_cliente']}")
    if par.get("productos_nueva"):
        lineas.append(f"Productos/servicios de la solicitud nueva: {par['productos_nueva']}")
    if par.get("otros_nombres"):
        lineas.append(f"El cliente también vigila estos nombres: {par['otros_nombres']}.")
    comp = par.get("compartidas") or []
    if comp:
        lineas.append("Palabras que comparten y cuántas solicitudes de la clase de la solicitud nueva las usaron en los últimos 18 meses: "
                      + ", ".join(f"{p} ({n})" for p, n in comp) + ".")
    if par.get("motivos"):
        lineas.append(f"Por qué la marcó el sistema automático (puede estar equivocado): {par['motivos']}.")
    return "\n".join(lineas)


def _normalizar_respuesta(d: dict, modelo: str) -> dict:
    v = str(d.get("veredicto") or "").strip().lower().replace(" ", "_").replace("í", "i")
    if v not in VEREDICTOS:
        raise ErrorJuez(f"veredicto desconocido: {v!r}")
    n = str(d.get("nivel") or "").strip().lower()
    if n not in ("alta", "media", "baja"):
        n = {"identica": "alta", "confundible": "media"}.get(v, "baja")
    razon = " ".join(str(d.get("razon") or "").split())[:600]
    return {"veredicto": v, "nivel": n, "razon": razon, "modelo": modelo,
            "dominante_cliente": str(d.get("dominante_cliente") or "")[:80],
            "dominante_nueva": str(d.get("dominante_nueva") or "")[:80]}


def _evaluar_con(par: dict, modelo: str, uso: Uso = None) -> dict:
    crudo = pedir(PROMPT, texto_par(par), modelo, uso=uso)
    d = _json_de(crudo)
    if d is None or "veredicto" not in d:
        # Un segundo intento antes de darlo por perdido (a veces la respuesta llega cortada).
        crudo = pedir(PROMPT, texto_par(par), modelo, uso=uso)
        d = _json_de(crudo)
    if d is None or "veredicto" not in d:
        raise ErrorJuez(f"La IA devolvió una respuesta que no se entiende ({modelo}): {' '.join((crudo or '').split())[:160]!r}")
    return _normalizar_respuesta(d, modelo)


def evaluar(par: dict, uso: Uso = None) -> dict:
    """Veredicto final de un par: Haiku primero; si ve algo, confirma Sonnet."""
    rapido, fino = modelos()
    r = _evaluar_con(par, rapido, uso)
    if r["veredicto"] != "no_confundible" and fino and fino != rapido:
        try:
            r2 = _evaluar_con(par, fino, uso)
            r2["modelo"] = f"{rapido} + {fino}"
            return r2
        except ErrorJuez:
            r["modelo"] = f"{rapido} (sin confirmar)"
    return r


def evaluar_lote(pares: list, uso: Uso = None, hilos: int = HILOS, log=print, usos_par: list = None) -> list:
    """Evalúa varios pares en paralelo. Devuelve una lista del mismo largo con
    el veredicto o None si ese par falló (queda para la próxima corrida).
    Si se pasa `usos_par` (lista vacía), queda con el Uso de cada par (para el costo por marca)."""
    if not pares:
        return []
    if not configurado():
        return [None] * len(pares)
    resultados = [None] * len(pares)
    cortar = threading.Event()

    def uno(i):
        if cortar.is_set():
            return
        propio = Uso()
        if usos_par is not None:
            usos_par[i] = propio
        try:
            resultados[i] = evaluar(pares[i], propio)
        except ErrorJuez as e:
            # Clave inválida o sin saldo: no tiene sentido seguir intentando.
            if "HTTP 401" in str(e) or "HTTP 403" in str(e) or "credit" in str(e).lower():
                cortar.set()
            log(f"[juez] un par quedó sin evaluar: {e}")

    def uno_y_sumar(i):
        try:
            uno(i)
        finally:
            if uso is not None and usos_par is not None and usos_par[i] is not None:
                uso.absorber(usos_par[i])

    if usos_par is not None:
        usos_par[:] = [None] * len(pares)
        with ThreadPoolExecutor(max_workers=max(1, hilos)) as ex:
            list(ex.map(uno_y_sumar, range(len(pares))))
    else:
        usos_par = [None] * len(pares)
        with ThreadPoolExecutor(max_workers=max(1, hilos)) as ex:
            list(ex.map(uno_y_sumar, range(len(pares))))
    return resultados


def alcanza(veredicto: str, sensibilidad: str) -> bool:
    """¿Este veredicto se muestra como alerta con esta sensibilidad?"""
    return veredicto in SENSIBILIDADES.get(sensibilidad or SENSIBILIDAD_DEFAULT, SENSIBILIDADES[SENSIBILIDAD_DEFAULT])[1]


def probar_conexion() -> dict:
    """Llamada mínima para el chequeo del panel."""
    if not configurado():
        return {"ok": False, "detalle": "Falta la variable ANTHROPIC_API_KEY en el servidor del panel."}
    rapido, fino = modelos()
    try:
        uso = Uso()
        t = pedir("Respondé solo con la palabra OK.", "Prueba de conexión", rapido, max_tokens=5, uso=uso)
        return {"_uso": uso, "ok": True, "detalle": f"La API respondió ({rapido}): {t.strip()[:20]}", "modelos": [rapido, fino]}
    except ErrorJuez as e:
        return {"ok": False, "detalle": str(e), "modelos": [rapido, fino]}


def costo_estimado(uso: Uso) -> float:
    """USD de la corrida, con el precio de cada modelo (desde el 13/11/2026; antes era una cota
    superior a precio de Sonnet)."""
    return round(uso.costo(), 4)


def problema_de(mensaje: str):
    """Errores de la API que frenan todo el juez hasta que alguien haga algo (no se arreglan reintentando)."""
    m = (mensaje or "").lower()
    if "credit" in m or "billing" in m or "saldo" in m:
        return "sin_credito"
    if "http 401" in m or "http 403" in m:
        return "clave"
    return None


PROBLEMAS = {
    "sin_credito": "La cuenta de Claude se quedó sin créditos: el juez no puede revisar las alertas (quedan ocultas como «Pendiente de IA»). Cargar saldo en platform.claude.com → Facturación.",
    "clave": "La clave de la API de Claude no funciona (rechazada): el juez no puede revisar las alertas. Revisar ANTHROPIC_API_KEY en Railway y en GitHub.",
}


def guardar_problema(cur, uso) -> str:
    """Deja anotado en vigilancia_config si la última corrida chocó con «sin créditos» o «clave»; lo borra si anduvo."""
    p = getattr(uso, "problema", None)
    if p:
        cur.execute("""INSERT INTO vigilancia_config (clave, valor) VALUES ('ia_problema', %s)
                       ON CONFLICT (clave) DO UPDATE SET valor = EXCLUDED.valor""",
                    (json.dumps({"tipo": p, "desde": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 "texto": PROBLEMAS[p]}),))
    elif uso and uso.llamadas:
        cur.execute("DELETE FROM vigilancia_config WHERE clave = 'ia_problema'")
    return p


def leer_problema(cur):
    cur.execute("SELECT valor FROM vigilancia_config WHERE clave = 'ia_problema'")
    r = cur.fetchone()
    if not r:
        return None
    v = r["valor"] if isinstance(r, dict) else r[0]
    try:
        return json.loads(v)
    except ValueError:
        return None


# ── Consumo de IA guardado (Vigilancia → «💲 Consumo IA») ──────────────
SQL_TABLA_CONSUMO = """
    CREATE TABLE IF NOT EXISTS ia_consumo (
        id BIGSERIAL PRIMARY KEY,
        fecha TIMESTAMPTZ NOT NULL DEFAULT now(),
        origen TEXT NOT NULL,           -- vigilancia | conceptos | prueba | ...
        detalle TEXT,
        llamadas INT NOT NULL DEFAULT 0,
        errores INT NOT NULL DEFAULT 0,
        tokens_entrada BIGINT NOT NULL DEFAULT 0,
        tokens_cache BIGINT NOT NULL DEFAULT 0,
        tokens_salida BIGINT NOT NULL DEFAULT 0,
        costo_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
        por_modelo JSONB,
        estimado BOOLEAN NOT NULL DEFAULT false   -- true: reconstruido de corridas viejas (cota máxima)
    );
    CREATE INDEX IF NOT EXISTS ia_consumo_fecha ON ia_consumo (fecha);
"""


def crear_tabla_consumo(cur) -> None:
    cur.execute(SQL_TABLA_CONSUMO)


def registrar_consumo(cur, origen: str, uso: "Uso", detalle: str = None) -> None:
    """Guarda lo que gastó una corrida o una llamada suelta. No hace nada si no hubo llamadas."""
    if not uso or not (uso.llamadas or uso.errores):
        return
    crear_tabla_consumo(cur)
    cur.execute(
        """INSERT INTO ia_consumo (origen, detalle, llamadas, errores, tokens_entrada, tokens_cache, tokens_salida,
                                   costo_usd, por_modelo)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (origen, detalle, uso.llamadas, uso.errores, uso.entrada, uso.cache, uso.salida, uso.costo(),
         json.dumps(uso.por_modelo)))


def ajustar_con_consola(cur, total_consola: float) -> dict:
    """La persona copia el total que muestra la Consola de Claude para la clave del panel: se borran las
    estimaciones viejas y se guarda un ajuste por la diferencia, así el histórico del panel coincide.
    De ahí en adelante cada llamada se cuenta sola (la Consola tarda un rato en actualizarse)."""
    crear_tabla_consumo(cur)
    cur.execute("DELETE FROM ia_consumo WHERE estimado")
    cur.execute("SELECT COALESCE(SUM(costo_usd), 0), MIN(fecha) FROM ia_consumo")
    r = cur.fetchone()
    contado, primera = (r[0], r[1]) if not isinstance(r, dict) else tuple(r.values())
    diferencia = round(float(total_consola) - float(contado or 0), 6)
    cur.execute("""INSERT INTO ia_consumo (fecha, origen, detalle, costo_usd, estimado)
                   VALUES (COALESCE(%s - interval '1 minute', now()), 'ajuste', %s, %s, true)""",
                (primera, f"Ajuste con la Consola de Claude (total informado USD {float(total_consola):.2f}): "
                          "lo gastado antes de que el panel contara cada llamada", diferencia))
    return {"contado": float(contado or 0), "ajuste": diferencia}


# ── Costo por marca (para armar el precio del servicio por cliente) ────────
SQL_TABLA_CONSUMO_MARCA = """
    CREATE TABLE IF NOT EXISTS ia_consumo_marca (
        dia DATE NOT NULL,
        acta TEXT NOT NULL,              -- marca de la cartera (acta del cliente)
        cliente_id BIGINT,
        origen TEXT NOT NULL,            -- juez | conceptos
        llamadas INT NOT NULL DEFAULT 0,
        pares INT NOT NULL DEFAULT 0,    -- solicitudes juzgadas contra esa marca
        costo_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
        PRIMARY KEY (dia, acta, origen)
    );
"""


def registrar_consumo_marca(cur, acta: str, cliente_id, origen: str, uso: "Uso", pares: int = 0) -> None:
    """Suma al día (hora de Argentina) lo que costó una marca. No hace nada si no hubo llamadas."""
    if not acta or not uso or not (uso.llamadas or pares):
        return
    cur.execute(SQL_TABLA_CONSUMO_MARCA)
    cur.execute(
        """INSERT INTO ia_consumo_marca (dia, acta, cliente_id, origen, llamadas, pares, costo_usd)
           VALUES ((now() AT TIME ZONE 'America/Argentina/Buenos_Aires')::date, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (dia, acta, origen) DO UPDATE SET
             llamadas = ia_consumo_marca.llamadas + EXCLUDED.llamadas,
             pares = ia_consumo_marca.pares + EXCLUDED.pares,
             costo_usd = ia_consumo_marca.costo_usd + EXCLUDED.costo_usd,
             cliente_id = COALESCE(EXCLUDED.cliente_id, ia_consumo_marca.cliente_id)""",
        (acta, cliente_id, origen, uso.llamadas, pares, uso.costo()))


def importar_corridas_viejas(cur) -> int:
    """Una sola vez: el costo de las corridas de vigilancia anteriores a este registro (del registro de
    corridas, «costo máx.», a precio de Sonnet), marcado como estimado."""
    crear_tabla_consumo(cur)
    cur.execute("SELECT 1 FROM vigilancia_config WHERE clave = 'consumo_ia_importado'")
    if cur.fetchone():
        return 0
    cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES ('consumo_ia_importado', now()::text) "
                "ON CONFLICT (clave) DO NOTHING")
    cur.execute("SELECT to_regclass('registro_corridas') IS NOT NULL")
    r = cur.fetchone()
    if not (r[0] if not isinstance(r, dict) else list(r.values())[0]):
        return 0
    cur.execute("""INSERT INTO ia_consumo (fecha, origen, detalle, llamadas, errores, costo_usd, estimado)
                   SELECT creado_en, 'vigilancia', 'corrida anterior al registro de consumo (costo máximo estimado)',
                          COALESCE((metricas->>'llamadas_ia')::int, 0), COALESCE((metricas->>'errores_ia')::int, 0),
                          (metricas->>'costo_ia_usd_max')::numeric, true
                   FROM registro_corridas
                   WHERE proceso = 'vigilancia.yml' AND COALESCE((metricas->>'costo_ia_usd_max')::numeric, 0) > 0
                     AND creado_en < COALESCE((SELECT MIN(fecha) FROM ia_consumo WHERE NOT estimado), now())""")
    return cur.rowcount
