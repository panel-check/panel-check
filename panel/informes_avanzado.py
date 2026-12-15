"""
Informes avanzados de oposición y de vista: los que se entregan cuando el cliente ya pagó el informe
y completó el formulario del negocio. Los arman las skills «revisador-de-oposiciones-avanzado» y
«respondervistas-avanzado», que los guardan solas en el panel (POST /api/informes/cargar).

A diferencia de los Informes Oposición IA y Vista IA (análisis interno), estos son el documento para el
cliente, con el formato del informe de Pame (caso CAFE SALVA, 14/12/2026): el panel los muestra como
página y desde ahí se baja el Word (GET /api/informes/{id}/word), editable, con el encabezado y el pie de
Smarties. Se guardan en informes_viabilidad con tipo 'oposicion_avanzado' o 'vista_avanzado'.

Esquema (versión 1). Todos los textos en español; las fechas como «DD/MM/AAAA».
{
  "tipo": "informe_oposicion_avanzado",        # o "informe_vista_avanzado"
  "version": 1,
  "marca": "CAFE SALVA",                       # obligatorio
  "titulo": "INFORME DE OPOSICIÓN MARCARIA",   # opcional (por defecto según el tipo)
  "fecha_informe": "14/12/2026",
  "cliente": "Salvador Carlos Luquez",
  "resumen_panel": {                           # lo que se ve en las listas sin abrir el informe
    "actas": ["4801567"], "oponentes": ["SANCHEZ ARANGUREN, ENDER ARGENIS"],   # oposición
    "articulos": ["art. 2 inc. a Ley 22.362"],                                # vista
    "chances": "bajas", "vencimiento": "25/02/2027", "camino": "..."
  },
  "secciones": [                               # obligatorio: se numeran solas (1. DATOS GENERALES …)
    {"titulo": "DATOS GENERALES", "bloques": [
      {"dato": "Solicitud de marca", "valor": "CAFE SALVA"},         # «Solicitud de marca: CAFE SALVA»
      "Párrafo con **negrita** entre dobles asteriscos.",
      {"subtitulo": "Factores de riesgo"},
      {"vinietas": ["**Proximidad gráfica y fonética:** …", "…"]},
      {"numerada": ["**Negociación (3 meses):** …", "…"]},
      {"tabla": {"columnas": ["Acta", "Marca", "Clase", "Presentada", "Situación"],
                 "filas": [["4800389", "CAFE SALVA", "30 (productos: café)", "02/10/2026", "Concedida"]],
                 "primera_columna_negrita": false}},
      {"aclaracion": "el registro marcario confiere protección en todo el territorio nacional …"},
      {"imagen": "data:image/jpeg;base64,…", "pie": "Logo de SALMA (acta 4156369)", "ancho_cm": 4}
    ]}
  ],
  "notas_pame": ["..."],                       # solo en el panel: no van al Word
  "firma": {"nombre": "...", "lineas": ["..."]}  # opcional: el informe de Pame no lleva firma
}
Los textos pendientes van como «[completar …]» o «[verificar …]»: el panel los cuenta y el Word los resalta.

Logos (15/12/2026): las marcas mixtas llevan su logo, sacado del INPI (en /MarcasConsultas/Resultado viene
como <img src="data:image/jpg;base64,…"> dentro de div#logo). Va como bloque {"imagen": "<data URI>", "pie",
"ancho_cm"} o en el dato «Logo»: {"dato": "Logo", "valor": "", "imagen": "<data URI>"}. PNG, JPG o GIF, hasta 2 MB.

Probabilidades (15/12/2026): el texto del informe no habla de chances, probabilidades ni porcentajes; si
aparecen en las secciones, el panel no lo guarda. La única excepción es el bloque «opciones» (pedido de KOM,
15/12/2026): cada opción de salida (acuerdo de coexistencia, carta compromiso, limitación de la solicitud…)
lleva su probabilidad, con nivel, porcentaje y fundamento, sacada de las protecciones textuales de las actas
del oponente y de la actividad real del cliente (formulario y web). Sale en el Word como última columna:
  {"opciones": [{"opcion": "A. Acuerdo de coexistencia", "consiste": "…", "ventajas": "…",
                 "consideraciones": "…",
                 "probabilidad": {"nivel": "media", "porcentaje": "40-60 %", "fundamento": "…"}}]}
La probabilidad es opcional por opción (por ejemplo, cambiar de nombre no la lleva). Las chances generales
siguen yendo solo en resumen_panel (para las listas internas, no salen en el Word).
"""

import base64
import binascii
import datetime as _dt
import io
import os
import re

TIPOS_JSON = {"informe_oposicion_avanzado": "oposicion_avanzado", "informe_vista_avanzado": "vista_avanzado"}
TITULO = {"oposicion_avanzado": "INFORME DE OPOSICIÓN MARCARIA", "vista_avanzado": "INFORME DE VISTA MARCARIA"}
NOMBRE = {"oposicion_avanzado": "Informe de oposición avanzado", "vista_avanzado": "Informe de vista avanzado"}
NIVELES = ["muy bajas", "bajas", "bajas a medias", "medias", "medias a altas", "altas", "muy altas"]
PENDIENTE = re.compile(r"\[(?:completar|verificar)[^\]]*\]", re.I)
PLANTILLA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recursos", "plantilla-informe-avanzado.docx")


class AvanzadoInvalido(ValueError):
    pass


def _txt(v, largo=400) -> str:
    if v is None:
        return ""
    return " ".join(str(v).replace("\r", "").split())[:largo]


def tipo_de(d: dict) -> str:
    """'oposicion_avanzado', 'vista_avanzado' o '' si el JSON no es de un informe avanzado."""
    return TIPOS_JSON.get(d.get("tipo") or "", "")


def es_avanzado(d: dict) -> bool:
    return bool(tipo_de(d))


def marca(d: dict) -> str:
    return _txt(d.get("marca"), 200)


def nivel_chances(v) -> str:
    t = _txt(v, 60).lower().replace("_", " ").replace("-", " ")
    t = re.sub(r"\bmedia\b", "medias", re.sub(r"\balta\b", "altas", re.sub(r"\bbaja\b", "bajas", t)))
    t = " ".join(t.split())
    return t if t in NIVELES else ""


BLOQUES = ("dato", "subtitulo", "vinietas", "numerada", "tabla", "aclaracion", "texto", "imagen", "opciones")
NIVELES_OPCION = ["muy baja", "baja", "media", "alta", "muy alta"]
PORCENTAJE = re.compile(r"^\d{1,3}(?:\s*[-–]\s*\d{1,3})?\s*%$")
COLUMNAS_OPCIONES = ["Opción", "En qué consiste", "Ventajas", "Consideraciones", "Probabilidad"]
IMAGEN = re.compile(r"^data:image/(png|jpe?g|gif);base64,([A-Za-z0-9+/=\s]+)$", re.I)
IMAGEN_MAX = 2 * 1024 * 1024
# Lo que no puede aparecer en el texto que va al cliente: chances, probabilidades ni porcentajes.
PROBABILIDAD = re.compile(r"\bchances?\b|\bprobabilidad(?:es)?\b|\bposibilidades? de (?:éxito|exito|ganar|prosperar)|"
                          r"\d+(?:[.,]\d+)?\s*%|\bpor ciento\b|\b(?:im)?probables?\b|"
                          r"\briesgo (?:muy )?(?:alto|bajo|medio|elevado|considerable|importante) de "
                          r"(?:resoluci|rechaz|deneg|perder|que)", re.I)


def imagen_bytes(uri: str) -> bytes:
    """Los bytes de una imagen data URI (PNG, JPG o GIF); AvanzadoInvalido si no sirve."""
    m = IMAGEN.match(str(uri or "").strip())
    if not m:
        raise AvanzadoInvalido("La imagen tiene que ser un data URI PNG, JPG o GIF («data:image/jpeg;base64,…»).")
    try:
        datos = base64.b64decode(re.sub(r"\s+", "", m.group(2)), validate=True)
    except (binascii.Error, ValueError):
        raise AvanzadoInvalido("La imagen no se pudo decodificar (base64 inválido).")
    if not datos or len(datos) > IMAGEN_MAX:
        raise AvanzadoInvalido("La imagen está vacía o pesa más de 2 MB.")
    return datos


def _textos(v):
    """Todo el texto de las secciones (sin las imágenes), para los controles."""
    if isinstance(v, str):
        if not v.startswith("data:image/"):
            yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            if k not in ("imagen", "probabilidad"):  # la probabilidad de cada opción es la excepción permitida
                yield from _textos(x)
    elif isinstance(v, list):
        for x in v:
            yield from _textos(x)


def _control_bloque(b, donde: str):
    if isinstance(b, str):
        return
    if not isinstance(b, dict) or not any(k in b for k in BLOQUES):
        raise AvanzadoInvalido(f"{donde}: bloque no reconocido (se espera un texto o uno de: {', '.join(BLOQUES)}).")
    for k in ("vinietas", "numerada"):
        if k in b and (not isinstance(b[k], list) or not all(isinstance(x, str) for x in b[k])):
            raise AvanzadoInvalido(f"{donde}: «{k}» tiene que ser una lista de textos.")
    if "tabla" in b:
        t = b["tabla"]
        if isinstance(t, list):  # también se acepta [[encabezado], [fila], …]
            if not t or not all(isinstance(f, list) for f in t):
                raise AvanzadoInvalido(f"{donde}: la tabla está vacía o mal armada.")
            b["tabla"] = t = {"columnas": t[0], "filas": t[1:]}
        if not isinstance(t, dict) or not isinstance(t.get("columnas"), list) or not t["columnas"]:
            raise AvanzadoInvalido(f"{donde}: a la tabla le faltan las «columnas».")
        filas = t.get("filas") or []
        if not isinstance(filas, list) or any(not isinstance(f, list) or len(f) != len(t["columnas"]) for f in filas):
            raise AvanzadoInvalido(f"{donde}: cada fila de la tabla tiene que tener {len(t['columnas'])} celdas, como las columnas.")
    if "opciones" in b:
        ops = b["opciones"]
        if not isinstance(ops, list) or not ops:
            raise AvanzadoInvalido(f"{donde}: «opciones» tiene que ser una lista con al menos una opción.")
        for k, o in enumerate(ops, 1):
            if not isinstance(o, dict) or not _txt(o.get("opcion")) or not _txt(o.get("consiste")):
                raise AvanzadoInvalido(f"{donde}: la opción {k} necesita «opcion» y «consiste».")
            pr = o.get("probabilidad")
            if pr in (None, "", {}):
                continue
            if not isinstance(pr, dict):
                raise AvanzadoInvalido(f"{donde}: la probabilidad de la opción {k} tiene que ser un objeto con nivel, porcentaje y fundamento.")
            nivel = _txt(pr.get("nivel"), 30).lower()
            if nivel not in NIVELES_OPCION:
                raise AvanzadoInvalido(f"{donde}: el nivel de la opción {k} tiene que ser uno de: {', '.join(NIVELES_OPCION)}.")
            pr["nivel"] = nivel
            pc = _txt(pr.get("porcentaje"), 20).replace("–", "-")
            if pc and not pc.endswith("%"):
                pc += " %"
            pc = re.sub(r"\s*%$", " %", re.sub(r"\s*-\s*", "-", pc))
            if not PORCENTAJE.match(pc) or any(int(n) > 100 for n in re.findall(r"\d+", pc)):
                raise AvanzadoInvalido(f"{donde}: el porcentaje de la opción {k} tiene que ser como «60 %» o «40-60 %».")
            pr["porcentaje"] = pc
            if len(_txt(pr.get("fundamento"))) < 20:
                raise AvanzadoInvalido(f"{donde}: la probabilidad de la opción {k} necesita un «fundamento» (qué actas, protecciones y actividad real la sostienen).")
    if "imagen" in b:
        try:
            imagen_bytes(b["imagen"])
        except AvanzadoInvalido as e:
            raise AvanzadoInvalido(f"{donde}: {e}")


def normalizar(d: dict) -> dict:
    """Controla lo mínimo para listarlo, verlo y armar el Word. Devuelve el mismo dict."""
    t = tipo_de(d)
    if not t:
        raise AvanzadoInvalido("No es un informe avanzado (se espera «tipo»: «informe_oposicion_avanzado» o «informe_vista_avanzado»).")
    if not marca(d):
        raise AvanzadoInvalido("Falta la «marca».")
    secs = d.get("secciones")
    if not isinstance(secs, list) or not secs:
        raise AvanzadoInvalido("Falta la lista «secciones».")
    for i, s in enumerate(secs, 1):
        if not isinstance(s, dict) or not _txt(s.get("titulo")):
            raise AvanzadoInvalido(f"La sección {i} no tiene «titulo».")
        bl = s.get("bloques")
        if bl is None:
            bl = s["bloques"] = s.pop("parrafos", [])
        if not isinstance(bl, list):
            raise AvanzadoInvalido(f"En la sección {i}, «bloques» tiene que ser una lista.")
        for j, b in enumerate(bl, 1):
            _control_bloque(b, f"Sección {i} («{_txt(s['titulo'], 40)}»), bloque {j}")
    rp = d.get("resumen_panel")
    if rp is not None and not isinstance(rp, dict):
        raise AvanzadoInvalido("«resumen_panel» tiene que ser un objeto.")
    if isinstance(rp, dict) and rp.get("chances"):
        n = nivel_chances(rp["chances"])
        if not n:
            raise AvanzadoInvalido(f"«resumen_panel.chances» tiene que ser uno de: {', '.join(NIVELES)}.")
        rp["chances"] = n
    notas = d.get("notas_pame")
    if isinstance(notas, str):
        d["notas_pame"] = [notas]
    for t in _textos(secs):
        m = PROBABILIDAD.search(t)
        if m:
            raise AvanzadoInvalido(f"El texto del informe no puede hablar de probabilidades: sacar «{m.group(0)}» "
                                   f"(en «{_txt(t, 90)}»). Solo van en la «probabilidad» de cada opción del bloque "
                                   f"«opciones»; las chances generales, en resumen_panel.")
    if "[FIRMA]" in str(d):
        raise AvanzadoInvalido("Quedó «[FIRMA]» en el JSON.")
    d.setdefault("version", 1)
    return d


def _fecha(v):
    t = _txt(v, 40)
    for f in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return _dt.datetime.strptime(t[:10], f).date()
        except ValueError:
            pass
    return None


def _lista(v, n=10):
    if isinstance(v, str):
        v = [v]
    return [_txt(x, 120) for x in (v or []) if _txt(x)][:n]


def pendientes(d: dict) -> int:
    return len(PENDIENTE.findall(str(d.get("secciones") or "")))


def resumen(d: dict) -> dict:
    """Lo que se ve en las listas sin abrir el informe (mismas claves que los IA, más «pendientes»)."""
    rp = d.get("resumen_panel") if isinstance(d.get("resumen_panel"), dict) else {}
    vto = _fecha(rp.get("vencimiento"))
    return {
        "chances": nivel_chances(rp.get("chances")),
        "oponentes": _lista(rp.get("oponentes") or rp.get("oponente"), 5),
        "articulos": _lista(rp.get("articulos"), 5),
        "actas": _lista(rp.get("actas"), 10),
        "vencimiento": vto.isoformat() if vto else "",
        "camino": _txt(rp.get("camino"), 300),
        "fecha_informe": _txt(d.get("fecha_informe"), 20),
        "secciones": len(d.get("secciones") or []),
        "pendientes": pendientes(d),
        "notas": len(d.get("notas_pame") or []),
    }


def nombre_archivo(d: dict, tipo: str) -> str:
    base = "Informe de oposicion" if tipo == "oposicion_avanzado" else "Informe de vista"
    m = re.sub(r"[^\w\- ]", "", marca(d), flags=re.UNICODE).strip() or "marca"
    return f"{base} {m}.docx"


# ── Word ─────────────────────────────────────────────────────────────────────────────────────────────
NEGRITA = re.compile(r"(\*\*[^*]+\*\*)")


def generar_docx(d: dict, tipo: str) -> bytes:
    """El Word con el formato del informe de Pame: título centrado, secciones numeradas, Arial."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document(PLANTILLA)
    body = doc.element.body
    for el in list(body):
        if el.tag != qn("w:sectPr"):
            body.remove(el)
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10)
    NEGRO = RGBColor(0, 0, 0)

    def runs(p, texto, bold=False, size=None):
        for parte in NEGRITA.split(str(texto)):
            if not parte:
                continue
            fuerte = parte.startswith("**") and parte.endswith("**") and len(parte) > 4
            if fuerte:
                parte = parte[2:-2]
            for trozo in re.split(r"(\[(?:completar|verificar)[^\]]*\])", parte, flags=re.I):
                if not trozo:
                    continue
                r = p.add_run(trozo)
                r.bold = True if (bold or fuerte) else None
                r.font.name = "Arial"
                r.font.color.rgb = NEGRO
                if size:
                    r.font.size = Pt(size)
                if PENDIENTE.fullmatch(trozo):
                    r.font.highlight_color = WD_COLOR_INDEX.YELLOW
        return p

    def parrafo(texto="", justificar=True, despues=4, antes=0, sangria=None, colgante=None, bold=False):
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_after, pf.space_before, pf.line_spacing = Pt(despues), Pt(antes), 1.15
        if justificar:
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        if sangria is not None:
            pf.left_indent = Pt(sangria)
        if colgante is not None:
            pf.first_line_indent = Pt(-colgante)
        if texto:
            runs(p, texto, bold=bold)
        return p

    def item(marcador, texto):
        p = parrafo(sangria=36, colgante=18, despues=3)
        r = p.add_run(marcador + "\t")
        r.font.name = "Arial"
        p.paragraph_format.tab_stops.add_tab_stop(Pt(36))
        runs(p, texto)

    def bordes(tabla):
        tblPr = tabla._tbl.tblPr
        b = OxmlElement("w:tblBorders")
        for lado in ("top", "left", "bottom", "right", "insideH", "insideV"):
            e = OxmlElement(f"w:{lado}")
            e.set(qn("w:val"), "single"); e.set(qn("w:sz"), "4"); e.set(qn("w:color"), "000000")
            b.append(e)
        tblPr.append(b)

    def tabla(t):
        cols, filas = t["columnas"], t.get("filas") or []
        tb = doc.add_table(rows=1 + len(filas), cols=len(cols))
        tb.alignment = WD_TABLE_ALIGNMENT.CENTER
        bordes(tb)
        for i, fila in enumerate([cols] + filas):
            for j, celda in enumerate(fila):
                c = tb.cell(i, j)
                c.text = ""
                p = c.paragraphs[0]
                p.paragraph_format.space_after = Pt(1)
                if i == 0:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                runs(p, celda, bold=(i == 0 or (j == 0 and t.get("primera_columna_negrita"))), size=9)
        anchos = t.get("anchos_cm")
        if isinstance(anchos, list) and len(anchos) == len(cols):
            tb.autofit = False
            for j, w in enumerate(anchos):
                for c in tb.columns[j].cells:
                    c.width = Cm(float(w))
        parrafo(despues=4)

    def imagen(uri, ancho_cm, pie=None, centrar=True, sangria=None):
        try:
            ancho = max(1.0, min(float(ancho_cm), 15.0))
        except (TypeError, ValueError):
            ancho = 4.0
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER if centrar else WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_after = Pt(2 if pie else 8)
        p.add_run().add_picture(io.BytesIO(imagen_bytes(uri)), width=Cm(ancho))
        if pie:
            q = parrafo(pie, justificar=False, despues=8)
            q.alignment = WD_ALIGN_PARAGRAPH.CENTER if centrar else WD_ALIGN_PARAGRAPH.LEFT
            for r in q.runs:
                r.font.size = Pt(8.5)
                r.italic = True

    # Título
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(12), Pt(18)
    runs(p, _txt(d.get("titulo"), 120) or TITULO[tipo], bold=True, size=15)

    for n, s in enumerate(d["secciones"], 1):
        h = doc.add_paragraph()
        h.paragraph_format.space_before, h.paragraph_format.space_after = Pt(16), Pt(6)
        h.paragraph_format.keep_with_next = True
        titulo = re.sub(r"^\s*\d+[.)]\s*", "", _txt(s["titulo"], 160))
        runs(h, f"{n}.  {titulo.upper()}", size=13)
        for b in s.get("bloques") or []:
            if isinstance(b, str):
                parrafo(b)
            elif "dato" in b and b.get("imagen"):
                q = parrafo(f"{_txt(b['dato']).rstrip(':')}: {b.get('valor') or ''}", justificar=False, despues=3)
                imagen(b["imagen"], b.get("ancho_cm") or 3.5, centrar=False, sangria=0)
            elif "dato" in b:
                parrafo(f"{_txt(b['dato']).rstrip(':')}: {b.get('valor') or '.-'}", justificar=False, despues=3)
            elif "imagen" in b:
                imagen(b["imagen"], b.get("ancho_cm") or 4, pie=b.get("pie"))
            elif "subtitulo" in b:
                q = parrafo(b["subtitulo"], bold=True, antes=6, despues=3, justificar=False)
                q.paragraph_format.keep_with_next = True
            elif "vinietas" in b:
                for x in b["vinietas"]:
                    item("●", x)
            elif "numerada" in b:
                for k, x in enumerate(b["numerada"], 1):
                    item(f"{k}.", x)
            elif "opciones" in b:
                filas = []
                for o in b["opciones"]:
                    pr = o.get("probabilidad") or {}
                    celda = (f"**{pr['nivel'].capitalize()} ({pr['porcentaje']})**\n{pr.get('fundamento', '')}"
                             if pr.get("nivel") else "—")
                    filas.append([o["opcion"], o["consiste"], o.get("ventajas") or "—", o.get("consideraciones") or "—", celda])
                tabla({"columnas": COLUMNAS_OPCIONES, "filas": filas, "primera_columna_negrita": True,
                       "anchos_cm": [2.6, 4.3, 2.9, 2.9, 4.3]})
            elif "tabla" in b:
                tabla(b["tabla"])
            elif "aclaracion" in b:
                parrafo(f"**Aclaración:** {b['aclaracion']}", antes=6)
            elif "texto" in b:
                parrafo(b["texto"])

    f = d.get("firma")
    if isinstance(f, dict) and f.get("nombre"):
        parrafo(despues=12)
        parrafo(f["nombre"], bold=True, justificar=False, despues=0)
        for linea in f.get("lineas") or []:
            parrafo(linea, justificar=False, despues=0)

    doc.core_properties.title = f"{NOMBRE[tipo]} – {marca(d)}"
    doc.core_properties.author = "Smarties Consultora"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
