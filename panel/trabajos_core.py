"""
Seguimientos (/seguimientos): cada trabajo puntual que contrató un cliente.

Un trabajo es cliente + marca + servicio (registro, oposición, vista...). No necesita
número de acta: una marca que todavía no se presentó (por ejemplo TIMBEROS o MAPIAPPS de
Leonardo, cliente 32) ya es un trabajo en etapa «Seña pagada». Cuando se presenta se le
carga el acta y el expediente se arma solo con lo que el panel ya lee del INPI para la
cartera (cartera_marcas + cartera_novedades). Si no tiene acta pero el cliente tiene en
la cartera una marca con el mismo nombre, se toma esa (acta «vinculada sola»).

Plazos: se carga solo la fecha de NOTIFICACIÓN y el vencimiento se calcula:
  - Oposición + negociación: 3 meses corridos.
  - Contestación de vista: 30 días corridos.
  - Registro, oposición administrativa y vigilancia: sin vencimiento.

Sin FastAPI ni base: lo usan trabajos_api.py y scripts/test_trabajos.py.
"""

import calendar
import datetime as _dt
import re
import unicodedata

# Procesos y plantillas de mails (Notion, página «Smarties + KOM»).
# Plantillas para clientes: desde el 22/11/2026 están en el panel, en Mails → «Plantillas para clientes»; antes, en Notion
# (https://www.notion.so/f6a567ff9f074f22b8dccde2283af8c5). Se mantiene el nombre de la variable.
NOTION_PROCESOS = "/mails?tab=clientes"

# Orden de las columnas del tablero: primero las que tienen vencimiento (vista, oposición).
SERVICIOS = [
    # «Toma de intervención» (24/11/2026): se tilda sola cuando la grilla del expediente muestra que se tomó
    # intervención (desde la contratación). auto_etapas = etapas que marca el sistema (además de a mano).
    {"id": "vista", "nombre": "Contestación de vista", "corto": "Vista", "color": "#7c3aed",
     "plazo": ("dias", 30), "cumple_en": 5, "auto_etapas": [3],   # con el escrito presentado el plazo ya está cumplido
     "etapas": ["Seña cobrada", "Formulario y poder", "Toma de intervención", "Análisis", "Escrito presentado", "Resuelta"]},
    {"id": "oposicion", "nombre": "Oposición + negociación", "corto": "Oposición", "color": "#ea580c",
     "plazo": ("meses", 3), "cumple_en": 7, "auto_etapas": [3],   # con acuerdo o retiro ya no corre la negociación
     "etapas": ["Seña cobrada", "Formulario y poder", "Toma de intervención", "Análisis", "Contacto con el oponente",
                "Negociando", "Acuerdo o retiro"]},
    {"id": "oposicion_adm", "nombre": "Oposición administrativa", "corto": "Opo. administrativa", "color": "#dc2626",
     "plazo": None,
     "etapas": ["Seña cobrada", "Escrito presentado", "Esperando resolución", "Resuelta"]},
    # Desistimiento (27/11/2026, caso APEX LAB): el cliente desiste de su solicitud ante el INPI. Sin plazo;
    # la toma de intervención se tilda sola igual que en vista y oposición.
    # «Trámite sin cargo» (27/11/2026): un desistimiento se puede hacer sin cobrar seña; la primera etapa pasa a
    # «Sin cargo (sin seña)» y queda hecha sola.
    {"id": "desistimiento", "nombre": "Desistimiento", "corto": "Desistimiento", "color": "#64748b",
     "plazo": None, "auto_etapas": [3], "sin_cargo": True,
     "etapas": ["Seña cobrada", "Formulario y poder", "Toma de intervención", "Desistimiento presentado",
                "Desistimiento resuelto"]},
    # Registro (19/11/2026): hasta «Informe enviado» se marca a mano; desde «Marca publicada» la etapa
    # avanza sola con lo que el seguimiento diario de la cartera lee del INPI (ver etapa_registro).
    # «Marca presentada» (16/12/2026): entre «Informe enviado» y «Marca publicada», se marca a mano al
    # presentar la solicitud (antes de que el INPI la muestre).
    {"id": "registro", "nombre": "Registro de marca", "corto": "Registro", "color": "#2563eb",
     "plazo": None, "auto_desde": 5,
     "etapas": ["Seña pagada", "Formulario y poder", "Informe enviado", "Marca presentada", "Marca publicada", "Marca en boletín",
                "Marca en proyecto de resolución", "Concedida"]},
    # Informe avanzado (30/11/2026): antes de que contraten la respuesta de vista o la negociación de la oposición,
    # un informe pago que analiza el caso: ¿conviene responder la vista / negociar la oposición, o registrar una
    # marca nueva (o desistir)? Sale $70.000 si es por una vista y $80.000 si es por una oposición, y se descuenta
    # del saldo del servicio completo si después lo contratan. Se entrega en 7 a 10 días desde el pago: el plazo
    # corre desde la fecha de pago (contratación), 10 días corridos, y queda cumplido con el informe entregado.
    {"id": "informe_avanzado", "nombre": "Informe avanzado", "corto": "Informe avanzado", "color": "#0891b2",
     "plazo": ("dias", 10), "plazo_desde": "contratacion", "cumple_en": 3,
     "etapas": ["Pago recibido", "Análisis del caso", "Informe entregado", "Reunión de devolución",
                "Decisión del cliente"]},
    {"id": "vigilancia", "nombre": "Vigilancia marcaria", "corto": "Vigilancia", "color": "#16a34a",
     "plazo": None,
     "etapas": ["Contratada", "Activa"]},
]
POR_ID = {s["id"]: s for s in SERVICIOS}
# Informe avanzado: sobre qué es (vista u oposición), su precio y a qué servicio completo lleva si lo contratan.
INFORME_SOBRE = {
    "vista": {"nombre": "Vista", "precio": 70000, "servicio": "vista"},
    "oposicion": {"nombre": "Oposición", "precio": 80000, "servicio": "oposicion"},
}


def precio_texto(n):
    return "$" + f"{int(n):,}".replace(",", ".")


def cantidades_informe(t):
    """Cuántas vistas y oposiciones abarca un informe avanzado (30/11/2026: puede ser más de una de cada una).
    Los trabajos viejos solo tenían «informe_sobre» (una sola)."""
    v, o = t.get("informe_vistas"), t.get("informe_oposiciones")
    if v is None and o is None:
        sobre = t.get("informe_sobre")
        return (1 if sobre == "vista" else 0), (1 if sobre == "oposicion" else 0)
    return int(v or 0), int(o or 0)


def resumen_informe_avanzado(t):
    """Texto y precio de un informe avanzado: $70.000 por cada vista y $80.000 por cada oposición."""
    v, o = cantidades_informe(t)
    partes = ([f"{v} vista{'s' if v != 1 else ''}"] if v else []) + ([f"{o} oposici{'ones' if o != 1 else 'ón'}"] if o else [])
    if not partes:
        return {"informe_vistas": v, "informe_oposiciones": o, "informe_sobre_nombre": None,
                "informe_precio": None, "informe_precio_texto": None}
    precio = v * INFORME_SOBRE["vista"]["precio"] + o * INFORME_SOBRE["oposicion"]["precio"]
    nombre = " + ".join(partes)
    if v + o == 1:
        nombre = "Vista" if v else "Oposición"
    return {"informe_vistas": v, "informe_oposiciones": o, "informe_sobre_nombre": nombre,
            "informe_precio": precio, "informe_precio_texto": precio_texto(precio)}
ESTADOS = ("activo", "cerrado")


def servicio(sid):
    return POR_ID.get(sid)


def servicios_publicos():
    """Lo que necesita la pantalla (sin tuplas)."""
    return [{"id": s["id"], "nombre": s["nombre"], "corto": s["corto"], "color": s["color"],
             "etapas": s["etapas"], "con_vencimiento": s["plazo"] is not None, "cumple_en": s.get("cumple_en"),
             "auto_desde": s.get("auto_desde"), "auto_etapas": s.get("auto_etapas") or [],
             "permite_sin_cargo": bool(s.get("sin_cargo")), "plazo_desde": s.get("plazo_desde"),
             "es_informe_avanzado": s["id"] == "informe_avanzado",
             "plazo_texto": "30 días corridos o 10 hábiles" if s["id"] == "vista" else _plazo_texto(s["plazo"]),
             "plazos_vista": PLAZOS_VISTA_TEXTO if s["id"] == "vista" else None} for s in SERVICIOS]


# Columna «Follow ups» (30/11/2026): no es un servicio (no se crean trabajos ahí). Muestra una tarjeta por cada
# reunión o llamada agendada en el Calendario, para no olvidarse del seguimiento después de la charla.
COLUMNA_FOLLOWUPS = {"id": "followups", "nombre": "Follow ups", "corto": "Follow ups", "color": "#0ea5e9",
                     "virtual": True, "etapas": [], "con_vencimiento": False}
FOLLOWUPS_DIAS_ATRAS = 21      # reuniones pasadas sin follow-up que siguen apareciendo
FOLLOWUPS_DIAS_ADELANTE = 30   # reuniones próximas que ya se muestran


TIPOS_INFORME_CORTO = {"cliente": "Informe preliminar", "oposicion": "Informe Oposición IA", "vista": "Informe Vista IA"}


def vincular_informes(tarjetas, informes):
    """A cada tarjeta de follow-up le suma los informes de esa persona (el lead por su clave o el cliente), primero
    los de las mismas marcas de la reunión; si ninguno es de esas marcas, todos los de la persona. Hasta 3, el más
    nuevo primero. `informes`: filas de informes_viabilidad sin archivar (sin los IA internos). 30/11/2026."""
    for t in tarjetas:
        cand = [i for i in informes if (t.get("clave") and i.get("lead_clave") == t["clave"])
                or (t.get("cliente_id") and i.get("cliente_id") == t["cliente_id"])]
        marcas = {comparable(m) for m in t.get("marcas") or [] if m}
        mismas = [i for i in cand if comparable(i.get("marca")) in marcas]
        elegidos = sorted(mismas or cand, key=lambda i: str(i.get("generado_en") or ""), reverse=True)[:3]
        t["informes"] = [{"id": i["id"], "tipo": i["tipo"], "nombre": TIPOS_INFORME_CORTO.get(i["tipo"], "Informe"),
                          "marca": i.get("marca"), "c": i.get("compartir")} for i in elegidos]
    return tarjetas


def ordenar_servicios(servicios, orden):
    """Las columnas en el orden que eligió el usuario; las que no nombra (un servicio nuevo) van al final, en el
    orden de siempre. Ids desconocidos se ignoran. Follow ups, si el usuario no la ubicó, va primera."""
    pos = {sid: i for i, sid in enumerate(orden or [])}
    def clave(s):
        if s["id"] == "followups" and s["id"] not in pos:
            return (-1, 0)
        return (pos.get(s["id"], len(pos)), SERVICIOS.index(POR_ID[s["id"]]) if s["id"] in POR_ID else 99)
    return sorted(servicios, key=clave)


FOLLOWUP_DIAS = 3   # el follow-up (seguimiento de la charla y la propuesta) va 3 días después de la reunión


def fecha_followup(fecha_reunion):
    """3 días corridos después de la reunión; si cae sábado o domingo, el lunes (los feriados no se cuentan)."""
    import datetime as _dt
    d = fecha_reunion + _dt.timedelta(days=FOLLOWUP_DIAS)
    while d.weekday() >= 5:
        d += _dt.timedelta(days=1)
    return d


def _habil(d):
    """Si cae sábado o domingo, el lunes siguiente."""
    import datetime as _dt
    while d.weekday() >= 5:
        d += _dt.timedelta(days=1)
    return d


POSPONER_DIAS = (1, 2, 4)   # opciones del botón «Posponer» (30/11/2026)


def fecha_pospuesta(actual, hoy, dias):
    """Posponer un follow-up N días: desde el día que tenía o desde hoy, el que sea más tarde (un atrasado se
    corre desde hoy), y si cae en fin de semana, el lunes."""
    import datetime as _dt
    return _habil(max(actual, hoy) + _dt.timedelta(days=int(dias)))


def _estado_followup(fu, hoy):
    return "espera" if fu > hoy else "hoy" if fu == hoy else "atrasado"


def tarjetas_followup(eventos, hechos, ahora, pospuestos=None):
    """Eventos del calendario (con vínculos) → tarjetas de la columna Follow ups (30/11/2026). Solo reuniones y
    llamadas con hora (no recordatorios ni días enteros); las que ya tienen el follow-up hecho no aparecen.
    El follow-up es 3 días después de la reunión (fecha_followup). Estados:
      reunion  → la reunión todavía no pasó
      espera   → ya pasó, el follow-up es más adelante
      hoy      → hoy toca el follow-up
      atrasado → el día del follow-up ya pasó y no se marcó como hecho
    Orden: atrasados (el más viejo arriba), hoy, en espera y reuniones próximas, cada uno por fecha."""
    import datetime as _dt
    out = []
    hoy = ahora.date()
    for e in eventos:
        if e.get("tipo") not in (None, "evento") or e.get("todo_el_dia") or not e.get("hora"):
            continue
        if e["id"] in hechos:
            continue
        fecha = _dt.date.fromisoformat(e["fecha"])
        fin = _dt.datetime.combine(_dt.date.fromisoformat(e.get("fecha_fin") or e["fecha"]),
                                   _dt.time.fromisoformat(e.get("hora_fin") or e["hora"]), tzinfo=ahora.tzinfo)
        pospuesto = (pospuestos or {}).get(e["id"])
        fu = pospuesto or fecha_followup(fecha)
        if fin > ahora:
            estado = "reunion"
        elif fu > hoy:
            estado = "espera"
        elif fu == hoy:
            estado = "hoy"
        else:
            estado = "atrasado"
        quienes, clientes = [], []
        for v in e.get("vinculos") or []:
            nombre = v.get("cliente") or v.get("titular")
            if nombre and nombre not in quienes:
                quienes.append(nombre)
            if v.get("cliente_id") and v["cliente_id"] not in clientes:
                clientes.append(v["cliente_id"])
        marcas = list(dict.fromkeys(v.get("denominacion") for v in (e.get("vinculos") or []) if v.get("denominacion")))
        out.append({"id": e["id"], "titulo": e.get("titulo") or "Reunión", "fecha": e["fecha"], "hora": e["hora"],
                    "hora_fin": e.get("hora_fin"), "dias": (fecha - hoy).days, "estado": estado,
                    "fecha_followup": fu.isoformat(), "dias_followup": (fu - hoy).days,
                    "quien": ", ".join(quienes), "cliente_id": clientes[0] if len(clientes) == 1 else None,
                    "clave": next((v.get("clave") for v in (e.get("vinculos") or []) if v.get("clave") and not v.get("cliente_id")), None),
                    "marcas": marcas, "actas": e.get("actas") or [], "meet_url": e.get("meet_url"),
                    "modalidad": e.get("modalidad"), "lugar": e.get("lugar"), "pospuesto": bool(pospuesto)})
    for t in out:
        t["informes"] = []
    return ordenar_followups(out)


def ordenar_followups(tarjetas):
    """Atrasados (el más viejo arriba), hoy, en espera y reuniones próximas, cada uno por fecha."""
    orden_estado = {"atrasado": 0, "hoy": 1, "espera": 2, "reunion": 3}
    return sorted(tarjetas, key=lambda t: (orden_estado[t["estado"]],
                                           t["fecha_followup"] if t["estado"] != "reunion" else t["fecha"],
                                           t.get("hora") or ""))


def tarjetas_followup_manuales(filas, hoy):
    """Follow-ups creados a mano desde un informe (30/11/2026: llamadas espontáneas que no están en el
    Calendario). Cada fila: id, fecha (de la llamada), quien, marca, lead_clave, cliente_id, informe_id, nota.
    El follow-up va 3 días después de la llamada, igual que los de las reuniones. La llamada ya pasó, así que
    el estado es espera / hoy / atrasado. El id de la tarjeta es «m<id>» para no chocar con los eventos."""
    import datetime as _dt
    out = []
    for f in filas:
        fecha = f["fecha"] if isinstance(f["fecha"], _dt.date) else _dt.date.fromisoformat(str(f["fecha"]))
        pospuesto = f.get("pospuesto_a")
        if pospuesto and not isinstance(pospuesto, _dt.date):
            pospuesto = _dt.date.fromisoformat(str(pospuesto))
        fu = pospuesto or fecha_followup(fecha)
        estado = _estado_followup(fu, hoy)
        out.append({"id": f"m{f['id']}", "manual": True, "pospuesto": bool(pospuesto), "titulo": "Llamada", "fecha": fecha.isoformat(), "hora": "",
                    "hora_fin": None, "dias": (fecha - hoy).days, "estado": estado,
                    "fecha_followup": fu.isoformat(), "dias_followup": (fu - hoy).days,
                    "quien": f.get("quien") or "", "cliente_id": f.get("cliente_id"),
                    "clave": None if f.get("cliente_id") else f.get("lead_clave"),
                    "marcas": [f["marca"]] if f.get("marca") else [], "actas": [], "meet_url": None,
                    "modalidad": None, "lugar": None, "nota": f.get("nota") or "", "informe_id": f.get("informe_id"),
                    "informes": []})
    return out


def _plazo_texto(p):
    if not p:
        return None
    n = p[1]
    return f"{n} meses corridos" if p[0] == "meses" else f"{n} días corridos"


def hoy_ar():
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).date()


# Oposición: etapas del contacto con el oponente (18/12/2026)
ETAPA_OPO_CONTACTO, ETAPA_OPO_NEGOCIANDO, ETAPA_OPO_ACUERDO = 5, 6, 7
DIAS_ANTES_DEL_PLAZO = 3   # el último recordatorio cae, como tarde, 3 días antes del fin de los 3 meses


def intervalo_oponente(dias_al_vencimiento):
    """Cada cuántos días preguntar si respondió el oponente: 10 días; con menos de un mes de plazo, 5; con menos
    de 10 días, 2."""
    if dias_al_vencimiento is None or dias_al_vencimiento > 30:
        return 10
    if dias_al_vencimiento > 10:
        return 5
    return 2


def recordatorio_oponente(t, hoy):
    """Oposición con el oponente contactado y sin respuesta (18/12/2026): cuándo toca preguntar «¿respondió?» y
    mandar otro follow-up al primer mail. Se cuenta desde el último mail (el primer contacto o el último
    follow-up) y se acorta a medida que se acerca el fin de los 3 meses de negociación. → None o dict."""
    if t.get("servicio") != "oposicion" or (t.get("estado") or "activo") != "activo":
        return None
    contacto = a_fecha(t.get("oponente_contacto"))
    if not contacto or t.get("oponente_respondio") or (t.get("etapa") or 0) >= ETAPA_OPO_ACUERDO:
        return None
    hoy = a_fecha(hoy) or _dt.date.today()
    fus = sorted({f for f in (a_fecha(x) for x in (t.get("oponente_followups") or [])) if f})
    base = max([contacto, *fus])
    vence = a_fecha(t.get("vencimiento"))
    dias_venc = (vence - hoy).days if vence else None
    inter = intervalo_oponente(dias_venc)
    prox = base + _dt.timedelta(days=inter)
    if vence:
        tope = vence - _dt.timedelta(days=DIAS_ANTES_DEL_PLAZO)
        if base < tope < prox:
            prox = tope   # un último empujón antes de que se termine el plazo
    return {"contacto": contacto.isoformat(), "followups": [f.isoformat() for f in fus], "base": base.isoformat(),
            "proxima": prox.isoformat(), "debido": hoy >= prox, "intervalo": inter,
            "dias_sin_respuesta": (hoy - contacto).days, "dias_desde_ultimo": (hoy - base).days,
            "dias_al_vencimiento": dias_venc}


def a_fecha(v):
    if v is None or v == "":
        return None
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    try:
        return _dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def sumar_meses(d, meses):
    """Mismo día del mes; si no existe (31/11), el último día del mes."""
    m = d.month - 1 + meses
    anio, mes = d.year + m // 12, m % 12 + 1
    return d.replace(year=anio, month=mes, day=min(d.day, calendar.monthrange(anio, mes)[1]))


# ── Plazo de la vista (03/12/2026) ─────────────────────────────────────────────────────────────────────────
# Las vistas de fondo tienen 30 días corridos desde la notificación; las formales y las de productos/servicios,
# 10 días hábiles. El plazo sale de: lo elegido a mano en el trabajo (plazo_vista), o lo que leyó el panel en el
# PDF de la vista (marcas.vista_plazo, «10 días hábiles», «30 días corridos + 10 días hábiles»), o los 30 días
# corridos de siempre. Con dos plazos (vista de fondo y formal a la vez) vale el que vence antes.
PLAZOS_VISTA = {"30c": [(30, "corridos")], "10h": [(10, "habiles")]}
PLAZOS_VISTA_TEXTO = {"30c": "30 días corridos", "10h": "10 días hábiles"}
_FERIADOS = {"fechas": frozenset(), "cargado": None}


def fijar_feriados(cur):
    """Carga (una vez por hora) los feriados que no son días hábiles, de la tabla que llena scripts/feriados.py."""
    import time
    if _FERIADOS["cargado"] and time.time() - _FERIADOS["cargado"] < 3600:
        return
    try:
        cur.execute("SAVEPOINT feriados")
        cur.execute("SELECT fecha::text AS f FROM feriados WHERE activo AND tipo = ANY(%s)",
                    (["inamovible", "trasladable", "especial"],))
        filas = cur.fetchall()
        cur.execute("RELEASE SAVEPOINT feriados")
        _FERIADOS["fechas"] = frozenset((r["f"] if isinstance(r, dict) else r[0]) for r in filas)
    except Exception as e:
        cur.execute("ROLLBACK TO SAVEPOINT feriados")
        print(f"[seguimientos] feriados: {e}")
    _FERIADOS["cargado"] = time.time()


def sumar_habiles(d, n, feriados=None):
    """n días hábiles después de d (lunes a viernes, sin feriados)."""
    feriados = _FERIADOS["fechas"] if feriados is None else feriados
    while n > 0:
        d += _dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in feriados:
            n -= 1
    return d


def plazos_de_vista(t):
    """([(n, "corridos"|"habiles")], origen, texto) del plazo de un trabajo de vista, o (None, None, None)."""
    elegido = t.get("plazo_vista")
    if elegido in PLAZOS_VISTA:
        return PLAZOS_VISTA[elegido], "manual", PLAZOS_VISTA_TEXTO[elegido]
    leido = t.get("vista_plazo_inpi") or ""
    plazos = [(int(n), "habiles" if u.lower().startswith("h") else "corridos")
              for n, u in re.findall(r"(\d+)\s*d[ií]as\s+(h[aá]biles|corridos)", leido, re.I)]
    if plazos:
        return plazos, "inpi", leido
    return None, None, None


def vencimiento(sid, notificacion, plazo_presentar=None, contratacion=None, plazos=None):
    """Fecha en que vence el plazo del trabajo, o None si el servicio no tiene o falta la notificación.
    Oposición que presentamos nosotros (sale de una alerta de vigilancia, 22/11/2026): mientras no haya
    notificación, vence el plazo para presentarla (30 días corridos desde la publicación de la marca nueva);
    con la notificación cargada pasa a los 3 meses de negociación, como cualquier oposición."""
    s, n = servicio(sid), a_fecha(notificacion)
    if not s or not s["plazo"]:
        return None
    if s.get("plazo_desde") == "contratacion":   # informe avanzado: desde la fecha de pago
        n = a_fecha(contratacion)
    if not n:
        return a_fecha(plazo_presentar) if sid == "oposicion" else None
    if sid == "vista" and plazos:
        return min(sumar_habiles(n, c) if tipo == "habiles" else n + _dt.timedelta(days=c) for c, tipo in plazos)
    unidad, cant = s["plazo"]
    return sumar_meses(n, cant) if unidad == "meses" else n + _dt.timedelta(days=cant)


def plazo_cumplido(sid, etapa) -> bool:
    """La etapa ya cumple el plazo: vista con el escrito presentado, oposición con acuerdo o retiro."""
    s = servicio(sid)
    return bool(s and s.get("cumple_en") and int(etapa or 0) >= s["cumple_en"])


def alerta(sid, notificacion, estado="activo", hoy=None, etapa=0, plazo_presentar=None, nos_oponemos=False,
           contratacion=None, plazos=None):
    """{nivel, texto, dias}. Niveles: vencido, rojo (≤3 días), amarillo (≤7), verde,
    falta (servicio con plazo sin notificación cargada), cumplido (la etapa ya cumplió el plazo),
    ninguno (sin vencimiento), cerrado."""
    hoy = hoy or hoy_ar()
    s = servicio(sid)
    if estado == "cerrado":
        return {"nivel": "cerrado", "texto": "Cerrado", "dias": None}
    if not s or not s["plazo"]:
        return {"nivel": "ninguno", "texto": "Sin vencimiento", "dias": None}
    if plazo_cumplido(sid, etapa):
        return {"nivel": "cumplido", "texto": "✓ " + s["etapas"][s["cumple_en"] - 1], "dias": None}
    v = vencimiento(sid, notificacion, plazo_presentar, contratacion, plazos)
    if not v:
        if s.get("plazo_desde") == "contratacion":
            return {"nivel": "falta", "texto": "Cargar fecha de pago", "dias": None}
        if nos_oponemos:
            return {"nivel": "falta", "texto": "Esperando la publicación", "dias": None}
        return {"nivel": "falta", "texto": "Cargar notificación", "dias": None}
    d = (v - hoy).days
    if d < 0:
        if s.get("plazo_desde") == "contratacion":
            return {"nivel": "vencido", "texto": f"Entrega atrasada {-d} día{'s' if d != -1 else ''}", "dias": d}
        return {"nivel": "vencido", "texto": f"Venció hace {-d} día{'s' if d != -1 else ''}", "dias": d}
    if s.get("plazo_desde") == "contratacion":
        texto = "Entregar hoy" if d == 0 else ("Entregar mañana" if d == 1 else f"Entregar en {d} días")
    else:
        texto = "Vence hoy" if d == 0 else ("Vence mañana" if d == 1 else f"Vence en {d} días")
    nivel = "rojo" if d <= 3 else ("amarillo" if d <= 7 else "verde")
    return {"nivel": nivel, "texto": texto, "dias": d}


def clave_orden(t):
    """Orden dentro de cada columna: 1) los que tienen vencimiento, del más cercano al más
    lejano (los vencidos quedan arriba de todo); 2) los de servicios con plazo a los que les
    falta cargar la notificación; 3) los que no tienen vencimiento, lo contratado más nuevo
    arriba; 4) los que ya cumplieron el plazo (vista contestada, oposición resuelta). Los cerrados
    siempre al final."""
    v = a_fecha(t.get("vencimiento"))
    c = a_fecha(t.get("contratacion")) or _dt.date(1900, 1, 1)
    cerrado = t.get("estado") == "cerrado"
    nivel = (t.get("alerta") or {}).get("nivel")
    if v and nivel in ("vencido", "rojo", "amarillo", "verde"):
        return (1 if cerrado else 0, 0, v.toordinal(), 0)
    grupo = {"falta": 1, "cumplido": 3}.get(nivel, 2)
    return (1 if cerrado else 0, grupo, 0, -c.toordinal())


def ordenar(trabajos):
    return sorted(trabajos, key=clave_orden)


def normalizar(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().upper()


def marca_limpia(marca):
    """«TIMBEROS (BBATACAZO)» → «TIMBEROS» (lo de los paréntesis en la planilla es el titular)."""
    return re.sub(r"\s*\(.*?\)\s*", " ", marca or "").strip().upper()


ETAPA_SIN_CARGO = "Sin cargo (sin seña)"


def etapas_de(t):
    """Las etapas del trabajo: las del servicio, con «Seña cobrada» cambiada si es un trámite sin cargo."""
    s = servicio(t.get("servicio")) or {"etapas": []}
    etapas = list(s["etapas"])
    if t.get("sin_cargo") and s.get("sin_cargo") and etapas and etapas[0].lower().startswith("seña"):
        etapas[0] = ETAPA_SIN_CARGO
    return etapas


def completar(t, hoy=None):
    """Agrega a una fila de trabajos los campos calculados que muestra la pantalla."""
    s = servicio(t.get("servicio")) or {"nombre": t.get("servicio"), "etapas": [], "plazo": None}
    etapas = etapas_de(t)
    etapa = max(0, min(int(t.get("etapa") or 0), len(etapas)))
    if t.get("sin_cargo") and etapas:
        etapa = max(etapa, 1)   # sin seña que cobrar: la primera etapa ya está
    t["etapas"] = etapas
    t["servicio_nombre"] = s["nombre"]
    t["etapas_total"] = len(etapas)
    t["etapa"] = etapa
    t["etapa_nombre"] = etapas[etapa - 1] if etapa else "Esperando seña"
    t["proxima_etapa"] = etapas[etapa] if etapa < len(etapas) else None
    nos_oponemos = bool(t.get("alerta_id"))
    t["nos_oponemos"] = nos_oponemos
    presentar = t.get("plazo_presentar") if nos_oponemos else None   # solo cuenta en las oposiciones que presentamos
    plazos, origen, texto = plazos_de_vista(t) if t.get("servicio") == "vista" else (None, None, None)
    t["plazo_origen"] = origen or ("defecto" if s.get("plazo") else None)
    t["plazo_texto"] = texto or _plazo_texto(s.get("plazo"))
    t["vencimiento"] = vencimiento(t.get("servicio"), t.get("notificacion"), presentar, t.get("contratacion"), plazos)
    t["vence_presentar"] = bool(nos_oponemos and not t.get("notificacion") and t["vencimiento"])
    t["recordatorio_oponente"] = recordatorio_oponente(t, hoy)
    t["alerta"] = alerta(t.get("servicio"), t.get("notificacion"), t.get("estado") or "activo", hoy, etapa,
                         presentar, nos_oponemos, t.get("contratacion"), plazos)
    if t.get("servicio") == "informe_avanzado":
        t.update(resumen_informe_avanzado(t))
    return t


# ── Tablas ────────────────────────────────────────────────────────────────

TABLAS = [
    """CREATE TABLE IF NOT EXISTS trabajos (
        id             SERIAL PRIMARY KEY,
        cliente_id     INTEGER NOT NULL REFERENCES clientes(id) ON DELETE CASCADE,
        marca          TEXT NOT NULL,
        servicio       TEXT NOT NULL,
        acta           TEXT,
        etapa          INTEGER NOT NULL DEFAULT 0,
        estado         TEXT NOT NULL DEFAULT 'activo',
        contratacion   DATE,
        notificacion   DATE,
        carpeta_drive  TEXT,
        comprobante    TEXT,
        notas          TEXT,
        responsable    TEXT,
        clave_carga    TEXT UNIQUE,
        alta_en        TIMESTAMPTZ NOT NULL DEFAULT now(),
        alta_por       TEXT,
        modificado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
        modificado_por TEXT,
        cerrado_en     TIMESTAMPTZ
    )""",
    "CREATE INDEX IF NOT EXISTS idx_trabajos_cliente ON trabajos(cliente_id)",
    # Otras actas del mismo trabajo (por ejemplo una oposición a la misma marca en varias clases).
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS actas_extra TEXT[]",
    # Oposición que presentamos nosotros, creada con «Hay que oponer» en una alerta de vigilancia (22/11/2026):
    # la alerta de origen, la marca nueva a la que nos oponemos y hasta cuándo se puede presentar.
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS alerta_id INTEGER",
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS acta_contraria TEXT",
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS contraparte TEXT",
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS plazo_presentar DATE",
    # Registro: la última etapa a la que lo llevó el INPI (24/11/2026). Si alguien lo vuelve atrás a mano, el
    # sistema no lo vuelve a adelantar hasta que el INPI muestre una etapa más avanzada que esa.
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS etapa_inpi INTEGER",
    # Trámite sin cargo (27/11/2026): no se cobró seña (por ahora en Desistimiento).
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS sin_cargo BOOLEAN NOT NULL DEFAULT false",
    # Informe avanzado (30/11/2026): si es por una vista o por una oposición (define el precio y a qué lleva),
    # y de qué informe avanzado viene un trabajo (para descontar lo que ya pagó).
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS informe_sobre TEXT",
    # 30/11/2026: un informe avanzado puede abarcar varias vistas y/u oposiciones ($70.000 / $80.000 cada una)
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS informe_vistas INTEGER",
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS informe_oposiciones INTEGER",
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS viene_de INTEGER REFERENCES trabajos(id) ON DELETE SET NULL",
    # 03/12/2026: plazo de la vista elegido a mano ("30c" = 30 días corridos, "10h" = 10 días hábiles; NULL = automático)
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS plazo_vista TEXT",
    # 18/12/2026: vista/oposición/informe: las actas del trabajo que tienen el problema (la vista o la oposición).
    # El resultado del INPI de la tarjeta sale solo de esas (no de otra clase de la marca ya concedida).
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS actas_problema TEXT[]",
    # 18/12/2026: oposición, contacto con el oponente: primer contacto, follow-ups mandados y cuándo respondió
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS oponente_contacto DATE",
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS oponente_followups DATE[]",
    "ALTER TABLE trabajos ADD COLUMN IF NOT EXISTS oponente_respondio DATE",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_trabajos_alerta ON trabajos(alerta_id) WHERE alerta_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_trabajos_estado ON trabajos(estado)",
    """CREATE TABLE IF NOT EXISTS trabajos_bitacora (
        id          BIGSERIAL PRIMARY KEY,
        trabajo_id  INTEGER NOT NULL REFERENCES trabajos(id) ON DELETE CASCADE,
        fecha       DATE NOT NULL,
        texto       TEXT NOT NULL,
        usuario     TEXT,
        creado_en   TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_trabajos_bitacora ON trabajos_bitacora(trabajo_id, fecha DESC)",
    # Menciones en las notas (26/11/2026): «@pame» en una nota de la bitácora le avisa en su campanita 🔔.
    """CREATE TABLE IF NOT EXISTS trabajos_menciones (
        id          BIGSERIAL PRIMARY KEY,
        nota_id     BIGINT NOT NULL REFERENCES trabajos_bitacora(id) ON DELETE CASCADE,
        trabajo_id  INTEGER NOT NULL REFERENCES trabajos(id) ON DELETE CASCADE,
        para        TEXT NOT NULL,
        de          TEXT,
        creado_en   TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_trabajos_menciones ON trabajos_menciones(para, creado_en DESC)",
    # Notas del cliente (27/11/2026): lo que no es de un trámite puntual («prefiere WhatsApp»), con fecha, autor y
    # @menciones a la campanita. Se ven en Clientes → ficha → Historial, junto con las notas de sus trabajos y los
    # movimientos del INPI. Las menciones usan la misma tabla que las de los trabajos.
    """CREATE TABLE IF NOT EXISTS clientes_notas (
        id          BIGSERIAL PRIMARY KEY,
        cliente_id  INTEGER NOT NULL REFERENCES clientes(id) ON DELETE CASCADE,
        texto       TEXT NOT NULL,
        usuario     TEXT,
        creado_en   TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_clientes_notas ON clientes_notas(cliente_id, creado_en DESC)",
    "ALTER TABLE trabajos_menciones ALTER COLUMN nota_id DROP NOT NULL",
    "ALTER TABLE trabajos_menciones ALTER COLUMN trabajo_id DROP NOT NULL",
    "ALTER TABLE trabajos_menciones ADD COLUMN IF NOT EXISTS cliente_nota_id BIGINT REFERENCES clientes_notas(id) ON DELETE CASCADE",
    "ALTER TABLE trabajos_menciones ADD COLUMN IF NOT EXISTS cliente_id INTEGER REFERENCES clientes(id) ON DELETE CASCADE",
    # Las «Notas internas» que había en la ficha del cliente pasan a ser su primera nota (una sola vez por cliente).
    """INSERT INTO clientes_notas (cliente_id, texto, usuario, creado_en)
       SELECT c.id, c.notas, COALESCE(c.modificado_por, 'notas internas'), COALESCE(c.modificado_en, now())
       FROM clientes c WHERE COALESCE(trim(c.notas), '') <> ''
         AND NOT EXISTS (SELECT 1 FROM clientes_notas n WHERE n.cliente_id = c.id)""",
    # Orden de las columnas del tablero elegido por cada usuario (27/11/2026), arrastrando la cabecera.
    """CREATE TABLE IF NOT EXISTS trabajos_orden_columnas (
        usuario       TEXT PRIMARY KEY,
        orden         TEXT[] NOT NULL,
        modificado_en TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
]


def menciones_en(texto, usuarios, autor=None):
    """Usuarios del panel arrobados en una nota («@pame», sin importar mayúsculas), sin repetir y sin el autor.
    Solo cuenta si la arroba no está pegada a una palabra (un mail como «x@pame.com» no es mención)."""
    import re as _re
    salida = []
    for u in sorted({x for x in usuarios if x}, key=len, reverse=True):
        if autor and u.lower() == autor.lower():
            continue
        if _re.search(r"(?<![\w@.])@" + _re.escape(u) + r"(?![\w@]|[.\-]\w)", texto or "", _re.IGNORECASE) \
                and u not in salida:
            salida.append(u)
    return sorted(salida)

# Carga inicial (18/11/2026): los trabajos que estaban en la hoja CLIENTES de la «Planilla
# Pagos». El cliente sale del link «Ficha de cliente» de cada fila (panel/clientes?cliente=N).
# Se inserta una sola vez (clave_carga) y solo si el cliente existe; después se edita en el panel.
CARGA_INICIAL = [
    # (etapas con la numeración del 24/11/2026)
    # clave, cliente_id, marca, servicio, etapa, contratación, notificación, acta, drive, comprobante, notas
    ("planilla:BARRIOKEY", 31, "BARRIOKEY", "oposicion", 6, "2026-10-16", "2026-11-04", None,
     "https://docs.google.com/document/d/1R-lTO0TKtyMR6wYeknUizLytm11fatrq_dkymo1YYKA/edit?usp=drive_link",
     "https://mail.google.com/mail/u/2?ui=2&ik=568bf27d9b&attid=0.1&permmsgid=msg-f:1879219394474072262&th=1a1454152ea6d8c6&view=fimg&fur=ip&sz=s0-l75-ft&disp=emb&realattid=ii_1a14540c8f1dfc58af31",
     None),
    ("planilla:TIMBEROS", 32, "TIMBEROS", "registro", 1, "2026-10-16", None, None,
     "https://drive.google.com/drive/folders/1vU79aAWe23KJYF_JLWx3ycjolD6kB-dC?usp=drive_link",
     "https://mail.google.com/mail/u/2/popout?ver=1rxqa29am4kag", "Titular: BBATACAZO. Saldo cobrado el 10/11."),
    ("planilla:CRITERIO LABORAL", 34, "CRITERIO LABORAL", "registro", 1, "2026-10-21", None, None,
     "https://drive.google.com/drive/folders/1-6kQRGkdJoWHbemEK8gB6Jb6Vi-w5MIW?usp=drive_link", None,
     "El poder no se firmó todavía: seguramente el titular sea una SRL."),
    ("planilla:MATEACIDO", 37, "MATEACIDO", "vista", 1, "2026-11-01", "2026-10-29", None,
     "https://drive.google.com/drive/u/0/folders/1hT2xl_q_JGFo6plXvvRm7LR7mY8E2-BE",
     "https://mail.google.com/mail/u/2/popout?ver=1rxqa29am4kag", None),
    ("planilla:CANVA PADEL", 38, "CANVA PADEL", "oposicion", 6, "2026-11-01", "2026-10-14", "4775277",
     "https://drive.google.com/drive/u/0/folders/1X0S_CJ8FuXg8YeDlSqx5ezbwPpK5Ialp",
     "https://web.whatsapp.com/02d525ec-1894-42b8-aaec-2431d42f1115",
     "Titular: ANTHAL SPORT SRL. Propuesta: coexistencia usando siempre CANVA PADEL completo y logo propio."),
    ("planilla:CINE CATASTROFE", 41, "CINE CATASTROFE", "vista", 1, "2026-11-06", "2026-11-05", None,
     "https://drive.google.com/drive/folders/1oGowdPUWjDPKBEkDJmCf6U46zgqoKjkq?usp=drive_link",
     "https://web.whatsapp.com/ef11cf27-1897-4849-aace-a004ed463586", None),
    ("planilla:MAPIAPPS", 32, "MAPIAPPS", "registro", 1, "2026-11-10", None, None,
     "https://drive.google.com/drive/u/0/folders/1Blv-J3dgnKJL5J_uqoJbrelFljdbS4cn",
     "https://mail.google.com/mail/u/2/popout?ver=fqtyz4bow8hr", None),
    ("planilla:MAS PROPIEDADES", 42, "MAS PROPIEDADES", "oposicion", 0, "2026-11-17", "2026-11-04", None,
     "https://drive.google.com/drive/folders/1pIkqHj12K7YAjFs0RzG3tfGLCgfVAdm1?usp=drive_link", None,
     "Pendiente de que pague la seña."),
    ("planilla:AKRO LAB", 39, "AKRO LAB", "registro", 1, "2026-11-17", None, None,
     "https://drive.google.com/drive/folders/1galeT4iiWhfSGNPNB6LMSmlc60UDRXUx?usp=drive_link", None,
     "Pendiente de que nos mande el formulario."),
    ("planilla:VISION SOBERANA", 43, "VISION SOBERANA", "vista", 1, "2026-11-18", "2026-11-04", None,
     "https://drive.google.com/drive/folders/1vn7H_9rssnswAZiXXfkmvGa_Fe2nyg8K?usp=drive_link", None, None),
]


# ── Etapas del registro según el INPI ───────────────────────────────────────
# Número de etapa de Registro de marca (1 = «Seña pagada»).
ETAPA_REG_PRESENTADA = 4   # a mano (16/12/2026)
ETAPA_REG_PUBLICADA, ETAPA_REG_BOLETIN, ETAPA_REG_RESOLUCION, ETAPA_REG_CONCEDIDA = 5, 6, 7, 8


def etapa_de_acta(m):
    """Etapa del registro que corresponde a una acta de la cartera (cartera_marcas), o None si está
    denegada/desistida (no hace avanzar nada):
      - existe en el INPI (presentada, en estudio, o en el
        sector Publicación esperando salir en el boletín)     → «Marca publicada»
      - tiene fecha de publicación (ya pasada) o está en
        Notificaciones (hubo oposición: ya salió)             → «Marca en boletín»
    Ojo (24/11/2026): estar en el sector «Publicación» NO quiere decir que ya salió en el boletín: ahí
    queda la marca esperando la publicación (caso TIMBEROS, presentada el 06/11 y marcada en boletín el 19/11).
      - está en División Resoluciones                         → «Marca en proyecto de resolución»
      - estado del trámite «Concedida»                        → «Concedida»"""
    import seguimiento_expediente as se
    estado = (m.get("estado_tramite") or "").strip().lower()
    if estado.startswith("concedid"):
        return ETAPA_REG_CONCEDIDA
    if estado.startswith(("denegad", "desist", "abandon", "caduc")):
        return None
    sector = se.sector_de(m.get("ubicacion_actual"))
    if sector == "resoluciones":
        return ETAPA_REG_RESOLUCION
    pub = a_fecha(m.get("fecha_publicacion"))
    if (pub and pub <= hoy_ar()) or sector == "notificaciones":
        return ETAPA_REG_BOLETIN
    return ETAPA_REG_PUBLICADA


def actas_del_trabajo(t, cartera):
    """Actas de la cartera que son de este trabajo: la cargada en el trabajo y las del mismo cliente con
    el mismo nombre de marca (o el mismo grupo de marcas), sin importar tildes ni mayúsculas. Así una
    marca presentada en varias clases (varias actas) cuenta como un solo trabajo."""
    nombre = comparable(t.get("marca"))
    out, vistas = [], set()
    for m in cartera:
        propia = t.get("acta") and m.get("acta") == t.get("acta")
        mismo = (m.get("cliente_id") == t.get("cliente_id") and nombre and
                 nombre in (comparable(m.get("denominacion")), comparable(m.get("grupo_marca"))))
        if (propia or mismo) and m["acta"] not in vistas:
            vistas.add(m["acta"]); out.append(m)
    return sorted(out, key=lambda m: (m.get("clase") or 0, m["acta"]))


def etapa_registro(actas):
    """Etapa del registro según el INPI para un conjunto de actas de la misma marca: la de la acta MÁS
    ATRASADA (la marca recién está «Concedida» cuando lo están todas sus clases). Las denegadas no
    cuentan. Devuelve {"etapa", "nombre", "actas": [{acta, clase, etapa, nombre}]} (etapa None si todas
    están denegadas) o None si no hay actas."""
    etapas = POR_ID["registro"]["etapas"]
    detalle = []
    for m in actas:
        e = etapa_de_acta(m)
        detalle.append({"acta": m["acta"], "clase": m.get("clase"), "etapa": e,
                        "nombre": etapas[e - 1] if e else (m.get("estado_tramite") or "Denegada")})
    if not detalle:
        return None
    validas = [d["etapa"] for d in detalle if d["etapa"]]
    if not validas:
        return {"etapa": None, "nombre": None, "actas": detalle}
    e = min(validas)
    return {"etapa": e, "nombre": etapas[e - 1], "actas": detalle}


def texto_avance(nombre_etapa, info):
    actas = [d["acta"] for d in info["actas"] if d["etapa"]]
    if len(actas) == 1:
        return f"Etapa actualizada sola según el INPI: «{nombre_etapa}» (acta {actas[0]})."
    return (f"Etapa actualizada sola según el INPI: «{nombre_etapa}» (se toma la más atrasada de "
            f"{len(actas)} actas: {', '.join(actas)}).")


# Cambios de etapas (19/11/2026): se sumó «Formulario y poder» en vista y oposición y el registro pasó
# de 5 a 7 etapas. Los trabajos ya cargados se renumeran una sola vez (tabla trabajos_migraciones).
MIGRACIONES_ETAPAS = {
    "etapas-2026-11-19": {
        "vista": {2: 3, 3: 4, 4: 5},
        "oposicion": {2: 3, 3: 4, 4: 5, 5: 6},
        # Seña, Formulario y poder, Presentada, Publicada, Concedida → Seña, FyP, (Informe), Marca publicada,
        # Marca en boletín, (Proyecto de resolución), Concedida
        "registro": {3: 4, 4: 5, 5: 7},
    },
    # 24/11/2026: «Toma de intervención» entre «Formulario y poder» y «Análisis» en vista y oposición.
    "etapas-2026-11-24": {
        "vista": {3: 4, 4: 5, 5: 6},
        "oposicion": {3: 4, 4: 5, 5: 6, 6: 7},
    },
    # 16/12/2026: «Marca presentada» (a mano) entre «Informe enviado» y «Marca publicada» en el registro.
    "etapas-2026-12-16": {
        "registro": {4: 5, 5: 6, 6: 7, 7: 8},
    },
}


def migrar_etapas(cur):
    cur.execute("CREATE TABLE IF NOT EXISTS trabajos_migraciones (nombre TEXT PRIMARY KEY, hecha_en TIMESTAMPTZ NOT NULL DEFAULT now())")
    for nombre, mapas in MIGRACIONES_ETAPAS.items():
        cur.execute("INSERT INTO trabajos_migraciones (nombre) VALUES (%s) ON CONFLICT DO NOTHING", (nombre,))
        if not cur.rowcount:
            continue   # ya se hizo
        for sid, mapa in mapas.items():
            casos = " ".join(f"WHEN {int(a)} THEN {int(b)}" for a, b in mapa.items())
            cur.execute(f"UPDATE trabajos SET etapa = CASE etapa {casos} ELSE etapa END WHERE servicio = %s", (sid,))
            # la última etapa que aplicó el sistema según el INPI usa la misma numeración
            casos_inpi = " ".join(f"WHEN {int(a)} THEN {int(b)}" for a, b in mapa.items())
            cur.execute(f"UPDATE trabajos SET etapa_inpi = CASE etapa_inpi {casos_inpi} ELSE etapa_inpi END WHERE servicio = %s", (sid,))


def crear_tablas(cur):
    import trabajos_documentos
    for sql in TABLAS + trabajos_documentos.ESQUEMA:
        cur.execute(sql)
    migrar_etapas(cur)   # antes de la carga inicial: CARGA_INICIAL ya usa la numeración nueva
    for (clave, cid, marca, sid, etapa, contr, notif, acta, drive, comp, notas) in CARGA_INICIAL:
        cur.execute(
            """INSERT INTO trabajos (clave_carga, cliente_id, marca, servicio, etapa, contratacion, notificacion,
                                     acta, carpeta_drive, comprobante, notas, alta_por, modificado_por)
               SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'planilla', 'planilla'
               WHERE EXISTS (SELECT 1 FROM clientes WHERE id = %s)
               ON CONFLICT (clave_carga) DO NOTHING""",
            (clave, cid, marca, sid, etapa, contr, notif, acta, drive, comp, notas, cid),
        )


# ── Detección automática del acta ─────────────────────────────────────────
# Una marca que todavía no tiene acta (registro recién presentado) se busca:
#   1. en la base, cada vez que se abre el tablero (como mucho cada 10 minutos): el escaneo diario de
#      actas nuevas (18 hs) guarda TODAS las solicitudes en `solicitudes_escaneadas`, también las que
#      presentamos nosotros con agente (que no son leads y por eso no van a `marcas`), más `marcas`
#      (boletines) y la cartera del cliente;
#   2. en vivo en el INPI, con el botón «Buscar en el INPI» de la ficha.
# Se asigna sola solo si es segura: mismo nombre (sin tildes ni signos), presentada desde 15 días
# antes de la contratación, y presentada con una matrícula del estudio (Clientes → Ajustes →
# matrículas) o a nombre del cliente (mismo CUIT o su nombre dentro del titular). Si hay dudas, la
# ficha muestra las candidatas para elegir con un clic.

DIAS_ANTES_CONTRATACION = 15


def comparable(texto) -> str:
    """Mayúsculas, sin tildes y solo letras, números y espacios («Cine  Catástrofe!» → «CINE CATASTROFE»)."""
    sin = "".join(c for c in unicodedata.normalize("NFKD", str(texto or "")) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^A-Z0-9 ]", " ", sin.upper()).split())


def patron_ilike(marca) -> str:
    """Patrón para prefiltrar en SQL sin depender de tildes: cada vocal pasa a «_» (una letra cualquiera)."""
    return "%" + re.sub(r"[AEIOU]", "_", comparable(marca)).replace(" ", "%") + "%"


def _nombre_en_titular(nombre_cliente, titular) -> bool:
    """El nombre del cliente aparece en el titular: todas sus palabras de 3 letras o más, y al menos 2."""
    palabras = [p for p in comparable(nombre_cliente).split() if len(p) >= 3]
    tit = f" {comparable(titular)} "
    return len(palabras) >= 2 and all(f" {p} " in tit for p in palabras)


def evaluar_candidata(trabajo, cand, cliente, matriculas) -> dict | None:
    """Devuelve la candidata con `segura` y `motivos`, o None si no es la misma marca o es muy vieja.
    cand: acta, denominacion, titular, cuit, fecha (iso o date), matricula, fuente."""
    if not cand.get("acta") or comparable(cand.get("denominacion")) != comparable(trabajo.get("marca")):
        return None
    contr, fecha = a_fecha(trabajo.get("contratacion")), a_fecha(cand.get("fecha"))
    if contr and fecha and fecha < contr - _dt.timedelta(days=DIAS_ANTES_CONTRATACION):
        return None
    motivos = []
    mat = re.sub(r"\D", "", str(cand.get("matricula") or ""))
    if mat and mat in {re.sub(r"\D", "", str(m)) for m in (matriculas or [])}:
        motivos.append(f"presentada con nuestra matrícula ({mat})")
    ccuit = re.sub(r"\D", "", str((cliente or {}).get("cuit") or ""))
    if ccuit and ccuit == re.sub(r"\D", "", str(cand.get("cuit") or "")):
        motivos.append("mismo CUIT que el cliente")
    elif _nombre_en_titular((cliente or {}).get("nombre"), cand.get("titular")):
        motivos.append("el titular es el cliente")
    if cand.get("fuente") == "cartera":
        motivos.append("está en la cartera del cliente")
    return {**cand, "fecha": fecha, "segura": bool(motivos) and (fecha is not None or cand.get("fuente") == "cartera"),
            "motivos": motivos}


def elegir_acta(trabajo, candidatas, cliente, matriculas):
    """(elegida o None, todas las evaluadas). Si hay varias seguras (la misma marca en varias clases)
    se elige la de número más bajo y las demás se nombran en la bitácora."""
    vistas, evaluadas = set(), []
    for c in candidatas:
        e = evaluar_candidata(trabajo, c, cliente, matriculas)
        if e and e["acta"] not in vistas:
            vistas.add(e["acta"]); evaluadas.append(e)
    evaluadas.sort(key=lambda e: (not e["segura"], int(e["acta"]) if str(e["acta"]).isdigit() else 0))
    seguras = [e for e in evaluadas if e["segura"]]
    return (seguras[0] if seguras else None), evaluadas


def texto_deteccion(elegida, evaluadas, origen) -> str:
    partes = [f"Acta {elegida['acta']} detectada sola ({origen})"]
    det = []
    if elegida.get("fecha"):
        det.append(f"presentada el {elegida['fecha'].strftime('%d/%m/%Y')}")
    if elegida.get("clase"):
        det.append(f"clase {elegida['clase']}")
    if elegida.get("titular"):
        det.append(f"titular {elegida['titular']}")
    if elegida.get("motivos"):
        det.append("; ".join(elegida["motivos"]))
    texto = partes[0] + (": " + ", ".join(det) if det else "") + "."
    otras = [e["acta"] for e in evaluadas if e["segura"] and e["acta"] != elegida["acta"]]
    if otras:
        texto += f" También hay con el mismo nombre: actas {', '.join(otras)} (otra clase o tipo)."
    return texto


# ── Actas con vista u oposición del cliente (19/11/2026) ─────────────────────
# Un trabajo de «Contestación de vista» u «Oposición + negociación» es sobre una marca que YA tiene acta
# con una vista o una oposición. Se buscan las actas de ese cliente (mismo CUIT o mismo nombre de titular,
# o su cartera) que tienen vista (tuvo_vista) u oposición (tuvo_oposicion), y:
#   1. las que tienen el mismo nombre de marca que el trabajo (pueden ser varias: una por clase) → todas;
#   2. si ninguna tiene el mismo nombre pero el cliente tiene UNA sola acta con ese problema → esa;
#   3. si hay varias y ninguna coincide en nombre, no se asigna: la ficha las muestra para elegir.
SERVICIOS_CON_CONFLICTO = {"vista": "vista", "oposicion": "oposicion", "informe_avanzado": "cualquiera"}
# (informe avanzado, 30/11/2026: sus actas son las del cliente con vista u oposición, cualquiera de las dos)


VENTANA_OPOSICION_DIAS = 30   # para oponerse a una marca publicada (Art. 13, Ley 22.362)


def plazo_para_oponerse(publicacion):
    p = a_fecha(publicacion)
    return p + _dt.timedelta(days=VENTANA_OPOSICION_DIAS) if p else None


def es_del_tipo(cand, sid) -> bool:
    """¿Esta acta tiene el problema del servicio? Una acta que solo está en la cartera con oposición y sin
    más detalle (el INPI no siempre separa vista de oposición) sirve para los dos."""
    tipo = SERVICIOS_CON_CONFLICTO.get(sid)
    if tipo == "vista":
        return bool(cand.get("tuvo_vista")) or (cand.get("fuente") == "cartera" and bool(cand.get("tuvo_oposicion")))
    if tipo == "oposicion":
        return bool(cand.get("tuvo_oposicion"))
    if tipo == "cualquiera":
        return bool(cand.get("tuvo_vista")) or bool(cand.get("tuvo_oposicion"))
    return False


def que_problema(sid) -> str:
    return "vista" if sid == "vista" else "oposición" if sid == "oposicion" else "vista u oposición"


def actas_faltantes(trabajo, candidatas):
    """Con el acta ya cargada (30/11/2026): las otras solicitudes del cliente con el mismo nombre de marca y el
    mismo problema (vista u oposición) que todavía no están en el trabajo. Así, si el lead tenía dos clases con
    oposición y se cargó una, la otra se suma sola."""
    sid = trabajo.get("servicio")
    nombre = comparable(trabajo.get("marca"))
    ya = {a for a in [trabajo.get("acta"), *(trabajo.get("actas_extra") or [])] if a}
    out, vistas = [], set()
    for c in sorted(candidatas, key=lambda c: str(c.get("acta"))):
        a = c.get("acta")
        if a and a not in ya and a not in vistas and es_del_tipo(c, sid) and nombre and comparable(c.get("denominacion")) == nombre:
            vistas.add(a)
            out.append(c)
    return out


def fusionar_solicitudes(filas):
    """Junta por acta lo que se sabe de cada solicitud del cliente (base de leads `marcas`, solicitudes
    escaneadas y cartera). Las marcas de vista/oposición se suman (alcanza con que una fuente lo diga)."""
    por_acta = {}
    for f in filas:
        a = f.get("acta")
        if not a:
            continue
        m = por_acta.setdefault(a, {"acta": a, "fuentes": set()})
        m["fuentes"].add(f.get("fuente"))
        for k, v in f.items():
            if k == "fuente" or v in (None, ""):
                continue
            if k == "tuvo_oposicion" and f.get("fuente") == "cartera" and "vista" in (f.get("detalle_oposicion") or "").lower():
                m["tuvo_vista"] = True      # en la cartera, «… - Vista de Marcas - …» es una vista, no una oposición
            elif k in ("tuvo_vista", "tuvo_oposicion"):
                m[k] = bool(m.get(k)) or bool(v)
            elif k not in m or f.get("fuente") == "cartera":   # la cartera manda en estado y movimientos
                m[k] = v
    for m in por_acta.values():
        # «cartera» solo si es la única fuente (así es_del_tipo sabe que el dato no distingue vista de oposición)
        m["fuente"] = "cartera" if m["fuentes"] == {"cartera"} else ("boletin" if "boletin" in m["fuentes"] else next(iter(m["fuentes"])))
        m["en_cartera"] = "cartera" in m["fuentes"]
        m["fuentes"] = sorted(x for x in m["fuentes"] if x)
    return list(por_acta.values())


TIPOS_MARCA = {"D": "DENOMINATIVA", "M": "MIXTA", "F": "FIGURATIVA", "T": "TRIDIMENSIONAL"}


def tipo_texto(tipo):
    """«M» / «Mixta» / «MIXTA» → «MIXTA» (en la base el tipo viene como letra o como palabra, según la fuente)."""
    t = (tipo or "").strip().upper()
    return TIPOS_MARCA.get(t, t) or None


def texto_solicitud(marca, m):
    """Como lo ponemos en los mails: «MÁS (clase 36, acta 4790681, MIXTA)»."""
    partes = [f"clase {m['clase']}" if m.get("clase") else None, f"acta {m['acta']}", tipo_texto(m.get("tipo"))]
    return f"{(marca or '').strip()} ({', '.join(p for p in partes if p)})"


def solicitudes_de_marca(trabajo, solicitudes):
    """Todas las solicitudes de la marca del trabajo: las del cliente con el mismo nombre (una por clase) y
    las actas que el trabajo ya tiene cargadas. Primero las que tienen el problema del servicio (la vista o
    la oposición por la que contrataron), después por acta."""
    nombre = comparable(trabajo.get("marca"))
    propias = {trabajo.get("acta"), *(trabajo.get("actas_extra") or [])} - {None, ""}
    sid = trabajo.get("servicio")
    out = [m for m in solicitudes
           if m["acta"] in propias or (nombre and comparable(m.get("denominacion")) == nombre)]
    for m in out:
        m["con_problema"] = es_del_tipo(m, sid)
        m["tipo_texto"] = tipo_texto(m.get("tipo"))
        m["para_copiar"] = texto_solicitud(trabajo.get("marca") or m.get("denominacion"), m)
    return sorted(out, key=lambda m: (not m["con_problema"], m["acta"]))


def elegir_actas_conflicto(trabajo, candidatas):
    """→ (elegidas, motivo, del_tipo). elegidas: lista ordenada por acta (la primera va al campo Acta)."""
    sid = trabajo.get("servicio")
    unicas = {}
    for c in candidatas:
        if c.get("acta") and es_del_tipo(c, sid):
            unicas.setdefault(c["acta"], c)
    del_tipo = sorted(unicas.values(), key=lambda c: c["acta"])
    nombre = comparable(trabajo.get("marca"))
    mismas = [c for c in del_tipo if nombre and comparable(c.get("denominacion")) == nombre]
    if mismas:
        return mismas, "mismo nombre de marca", del_tipo
    if len(del_tipo) == 1:
        return del_tipo, "única acta del cliente con " + que_problema(sid), del_tipo
    return [], None, del_tipo


def notificacion_de(actas, sid):
    """Fecha de notificación más temprana que el panel ya leyó del INPI (para calcular el vencimiento)."""
    campos = (["vista_fecha_notificacion"] if sid == "vista" else ["oposicion_fecha_notificacion"] if sid == "oposicion"
              else ["vista_fecha_notificacion", "oposicion_fecha_notificacion"])
    fechas = sorted(f for f in (a_fecha(a.get(c)) for a in actas for c in campos) if f)
    return fechas[0] if fechas else None


def texto_conflicto(elegidas, motivo, sid, notif=None) -> str:
    que = que_problema(sid)
    actas = ", ".join(c["acta"] + (f" (cl. {c['clase']})" if c.get("clase") else "") for c in elegidas)
    texto = (f"Acta {actas} detectada sola: es la del cliente con {que} ({motivo})." if len(elegidas) == 1 else
             f"Actas {actas} detectadas solas: son las del cliente con {que} ({motivo}).")
    if notif:
        texto += f" Notificación según el INPI: {notif.strftime('%d/%m/%Y')}."
    return texto



# ── Desistimiento: la marca ya existe (27/11/2026) ────────────────────────
# Un desistimiento es sobre una solicitud que el cliente YA presentó (casi siempre porque recibió una
# oposición), así que el acta no se busca entre las solicitudes nuevas sino entre las del cliente:
#   1. las del cliente con el mismo nombre de marca (una por clase) → todas, primero las que tienen oposición;
#   2. si ninguna tiene el mismo nombre pero el cliente tiene UNA sola acta con oposición → esa;
#   3. si no, se busca en vivo en el INPI por denominación (sin límite de fecha) y se toman las del
#      mismo nombre cuyo titular es el cliente (mismo CUIT o su nombre en el titular).
def elegir_actas_desistimiento(trabajo, solicitudes, cliente=None, inpi=None):
    """→ (elegidas, motivo, candidatas). elegidas: la primera va al campo Acta."""
    nombre = comparable(trabajo.get("marca"))
    orden = lambda c: (not c.get("tuvo_oposicion"), str(c.get("acta")))
    unicas = {}
    for c in solicitudes or []:
        if c.get("acta"):
            unicas.setdefault(c["acta"], c)
    propias = sorted(unicas.values(), key=orden)
    mismas = [c for c in propias if nombre and comparable(c.get("denominacion")) == nombre]
    if mismas:
        return mismas, "mismo nombre de marca", propias
    con_op = [c for c in propias if c.get("tuvo_oposicion")]
    if len(con_op) == 1:
        return con_op, "única acta del cliente con oposición", propias
    ccuit = re.sub(r"\D", "", str((cliente or {}).get("cuit") or ""))
    vivas, vistas = [], set()
    for c in inpi or []:
        if not c.get("acta") or c["acta"] in vistas or comparable(c.get("denominacion")) != nombre:
            continue
        mismo_cuit = ccuit and ccuit == re.sub(r"\D", "", str(c.get("cuit") or ""))
        if mismo_cuit or _nombre_en_titular((cliente or {}).get("nombre"), c.get("titular")):
            vistas.add(c["acta"])
            vivas.append({**c, "motivos": ["mismo CUIT que el cliente" if mismo_cuit else "el titular es el cliente"]})
    if vivas:
        return sorted(vivas, key=lambda c: str(c["acta"])), "búsqueda en el INPI, titular el cliente", propias
    return [], None, propias


def texto_desistimiento(elegidas, motivo) -> str:
    actas = ", ".join(c["acta"] + (f" (cl. {c['clase']})" if c.get("clase") else "") for c in elegidas)
    return (f"Acta {actas} detectada sola: es la solicitud del cliente a desistir ({motivo})." if len(elegidas) == 1 else
            f"Actas {actas} detectadas solas: son las solicitudes del cliente con esta marca ({motivo}). "
            "Si el desistimiento es solo de alguna clase, sacá las otras en Datos.")

# ── Informes ya hechos (Más → Informes / ficha del cliente) ───────────────
TIPOS_INFORME = {"cliente": "Informe preliminar", "interno": "Informe IA interno",
                 "oposicion": "Informe Oposición IA", "vista": "Informe Vista IA"}


def separar_informes(trabajo, informes):
    """(de esta marca, otros del cliente). La marca se compara sin tildes ni signos."""
    m = comparable(trabajo.get("marca"))
    suyos, otros = [], []
    for i in informes:
        i = {**i, "tipo_nombre": TIPOS_INFORME.get(i.get("tipo"), i.get("tipo"))}
        (suyos if comparable(i.get("marca")) == m else otros).append(i)
    return suyos, otros


# ── Toma de intervención según el INPI (vista y oposición) ─────────────────────
ETAPA_TOMA = 3   # «Toma de intervención» en vista y oposición
SERVICIOS_TOMA = ("vista", "oposicion", "desistimiento")


def toma_en_grilla(claves, desde=None):
    """Fecha (date) de la primera toma de intervención de la grilla del expediente (claves «fecha|índice|
    referencia») desde la fecha «desde» (la contratación: una toma anterior es de otro agente), o None."""
    import notificaciones_inpi as ni
    fechas = []
    for c in claves or []:
        fecha, _, resto = str(c).partition("|")
        if ni.avance_de(resto.replace("|", " ")) != "toma_intervencion":
            continue
        f = a_fecha(fecha) or _fecha_dmy(fecha)
        if f and (not desde or f >= a_fecha(desde)):
            fechas.append(f)
        elif not f and not desde:
            fechas.append(hoy_ar())
    return min(fechas) if fechas else None


def _fecha_dmy(txt):
    try:
        return _dt.datetime.strptime(str(txt).strip()[:10], "%d/%m/%Y").date()
    except ValueError:
        return None
