"""
Cartera de clientes y vigilancia marcaria: tablas, datos iniciales y
cálculo de plazos. Sin FastAPI ni requests: lo usan el panel (app.py y
cartera_api.py) y también los scripts de GitHub Actions
(scripts/revisar_cartera.py, scripts/vigilancia.py,
scripts/notificar_cartera.py), que lo importan agregando panel/ al path.

Por qué acá y no duplicado en scripts/: Railway despliega solo panel/, así
que el panel no puede importar de scripts/; los scripts sí ven panel/ (el
workflow hace checkout del repo entero). Poniéndolo en panel/ hay una sola
copia de las tablas y de las reglas de plazos.

Modelo:
  clientes                 una fila por cliente (persona o empresa).
  cartera_marcas           una fila por acta de la cartera, siempre de UN
                           cliente. Es independiente de la tabla `marcas` (la
                           de leads): una marca vieja de un cliente puede no
                           haber pasado nunca por un boletín procesado.
  cartera_novedades        cambios detectados en los expedientes de la cartera
                           (estado, oposición, movimientos, titular...).
  cartera_matriculas       matrículas de agente del estudio: lo que se
                           presenta con esas matrículas se propone para sumar
                           a la cartera (pestaña "Por matrícula").
  cartera_descartes        actas propuestas por matrícula que se descartaron.
  cartera_avisos_plazo     qué plazos ya se avisaron por mail (para no repetir).
  solicitudes_escaneadas   actas que encontró el escaneo directo y NO son
                           leads (tienen agente). El escaneo antes las tiraba;
                           ahora se guardan acá (no en `marcas`, para no
                           mezclarlas con los leads) porque la vigilancia
                           necesita ver TODAS las solicitudes nuevas.
  vigilancia_alertas       parecidos detectados entre una marca nueva y una
                           marca de la cartera, y solicitudes nuevas de un
                           cliente presentadas con otro agente.
  vigilancia_comparadas    qué solicitudes nuevas ya se compararon (y con qué
                           nombre), para no recompararlas en cada corrida.
  vigilancia_clases_relacionadas / vigilancia_palabras_genericas /
  vigilancia_config        ajustes editables desde el panel.
"""

import calendar
import datetime as _dt
import re

ESTADOS_FINALES = ("Concedida", "Denegada")

ORIGENES_CLIENTE = {
    "cartera": "Cartera previa",
    "sistema": "Vino del sistema de leads",
    "referido": "Referido",
    "formulario": "Completó el formulario web",
    "otro": "Otro",
}

ESTADOS_ALERTA = {
    "nueva": "Nueva",
    "monitorear": "Monitorear",
    "oponer": "Oponer",
    "opuesta": "Oposición presentada",
    "descartada": "Descartada",
    # Desde el 12/11/2026: el juez con IA (juez_vigilancia.py) la evaluó y no alcanza la
    # sensibilidad de la marca. No se borra: queda para revisar («No estoy de acuerdo»).
    "descartada_ia": "Descartada por IA",
    # Desde el 13/11/2026: el motor la encontró pero el juez con IA todavía no la miró (pasó el
    # tope de la corrida o la corrida se cortó). No se muestra ni se avisa hasta tener veredicto.
    "pendiente_ia": "Pendiente de IA",
}
ESTADOS_ALERTA_ABIERTOS = ("nueva", "monitorear", "oponer")

# Ajustes por defecto de la vigilancia (editables en Clientes → Ajustes).
CONFIG_DEFAULT = {
    "umbral": "65",          # puntaje mínimo para que un par llegue al juez con IA (0-100; era 75 hasta el 13/11/2026)
    "nivel_alta": "90",      # desde acá la alerta es "alta"
    "nivel_media": "82",     # desde acá "media"; debajo, "baja"
    "meses_universo": "18",  # contra qué antigüedad de solicitudes se compara
}

# Clases de Niza que suelen chocar entre sí (productos y su venta/servicio
# asociado). Punto de partida razonable, no una regla legal: se edita desde
# el panel. Se cargan una sola vez (ver vigilancia_config.semilla_clases);
# si después se borra un par, no vuelve a aparecer.
CLASES_RELACIONADAS_DEFAULT = [
    (3, 5), (3, 35), (3, 44), (5, 10), (5, 29), (5, 30), (5, 32), (5, 44),
    (6, 19), (6, 37), (7, 37), (9, 28), (9, 35), (9, 38), (9, 41), (9, 42),
    (11, 37), (12, 37), (12, 39), (14, 18), (14, 25), (14, 35), (16, 35),
    (16, 41), (18, 25), (18, 35), (19, 37), (20, 21), (20, 24), (20, 35),
    (24, 25), (25, 26), (25, 35), (28, 35), (28, 41), (29, 30), (29, 31),
    (29, 35), (29, 43), (30, 32), (30, 35), (30, 43), (31, 44), (32, 33),
    (32, 35), (32, 43), (33, 35), (33, 43), (35, 41), (39, 41), (41, 43),
    (41, 44), (42, 45),
]

# Palabras que no distinguen una marca de otra (artículos, formas
# societarias, términos comerciales genéricos). Se sacan antes de comparar,
# salvo que la marca quede vacía (entonces se usa completa).
PALABRAS_GENERICAS_DEFAULT = [
    "EL", "LA", "LOS", "LAS", "LO", "DE", "DEL", "Y", "E", "EN", "AL", "UN", "UNA",
    "MI", "TU", "SU", "THE", "OF", "AND", "A", "BY",
    "SA", "SRL", "SAS", "SAU", "SH", "SOCIEDAD", "ANONIMA", "LTDA", "INC", "LLC", "CO",
    "CIA", "CORP", "COMPANY",
    "GROUP", "GRUPO", "ARGENTINA", "ARG", "STORE", "SHOP", "TIENDA", "ONLINE",
    "OFICIAL", "OFFICIAL", "BRAND", "MARCA", "INTERNACIONAL", "INTERNATIONAL",
]


def crear_tablas(cur):
    """Idempotente: se puede llamar en cada arranque del panel y en cada
    script. No toca la tabla `marcas` (no compite por su lock)."""
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS clientes (
            id                     SERIAL PRIMARY KEY,
            nombre                 TEXT NOT NULL,
            cuit                   TEXT,
            email                  TEXT,
            telefono               TEXT,
            contacto               TEXT,
            notas                  TEXT,
            origen                 TEXT NOT NULL DEFAULT 'cartera',
            clave_crm              TEXT,
            convertido_en          TIMESTAMPTZ,
            vigilancia_contratada  BOOLEAN NOT NULL DEFAULT false,
            vigilancia_desde       DATE,
            activo                 BOOLEAN NOT NULL DEFAULT true,
            alta_en                TIMESTAMPTZ NOT NULL DEFAULT now(),
            alta_por               TEXT,
            modificado_en          TIMESTAMPTZ NOT NULL DEFAULT now(),
            modificado_por         TEXT
        )
        """
    )
    # Quién nos refirió al cliente (agencia de marketing, diseñador, etc.): se ve como tag.
    cur.execute("ALTER TABLE clientes ADD COLUMN IF NOT EXISTS referido TEXT")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_clientes_cuit ON clientes(cuit)")
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_clientes_clave_crm ON clientes(clave_crm) "
        "WHERE clave_crm IS NOT NULL"
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cartera_marcas (
            acta                     TEXT PRIMARY KEY,
            cliente_id               INTEGER NOT NULL REFERENCES clientes(id) ON DELETE CASCADE,
            denominacion             TEXT,
            tipo                     TEXT,
            clase                    INTEGER,
            titular                  TEXT,
            cuit                     TEXT,
            fecha_presentacion       DATE,
            fecha_publicacion        DATE,
            agente                   TEXT,
            matricula_agente         TEXT,
            caracter                 TEXT,
            estado_tramite           TEXT,
            fecha_concesion          DATE,
            numero_disposicion       TEXT,
            fecha_vencimiento_marca  DATE,
            tuvo_oposicion           BOOLEAN,
            detalle_oposicion        TEXT,
            movimientos              INTEGER,
            grilla_claves            JSONB,
            ultimo_movimiento        TEXT,
            ultimo_movimiento_fecha  DATE,
            vigilar                  BOOLEAN NOT NULL DEFAULT true,
            vigilar_todas_clases     BOOLEAN NOT NULL DEFAULT false,
            terminos_vigilancia      TEXT,
            vigilancia_firma         TEXT,
            notas                    TEXT,
            origen_carga             TEXT,
            consultado_en            TIMESTAMPTZ,
            error_consulta           TEXT,
            alta_en                  TIMESTAMPTZ NOT NULL DEFAULT now(),
            alta_por                 TEXT
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cartera_marcas_cliente ON cartera_marcas(cliente_id)")
    # UBICACIÓN DEL EXPEDIENTE (12/11/2026): sector del INPI donde está el expediente («División Notificaciones»)
    # y desde qué fecha. Es lo que muestra Clientes → «Último movimiento INPI» (salvo concedida / denegada).
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS ubicacion_actual TEXT")
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS ubicacion_fecha DATE")
    # Grupo de marcas: nombre con el que se muestra esta marca en Clientes → Marcas cuando el equipo la
    # junta a mano con otras (por ejemplo «LA BONNE VIE» + «LBV BONVIELA»). Vacío = se agrupa sola por nombre.
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS grupo_marca TEXT")
    # Umbral de similitud propio de esta marca (40-100). Vacío = usa el de Ajustes.
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS umbral_vigilancia INTEGER")
    # Conceptos de la marca para la vigilancia (traducciones, sinónimos, mismo campo), separados por coma. Los arma
    # la IA (conceptos_vigilancia.py) y el equipo los puede corregir. `conceptos_para` = el nombre para el que se
    # armaron: si la marca cambia de nombre, se vuelven a armar.
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_vigilancia TEXT")
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_para TEXT")
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_en TIMESTAMPTZ")
    # Quién armó la lista de conceptos: 'claude', 'llama' (la IA anterior) o 'manual'; y la lista anterior
    # cuando se rearmó con Claude (12/11/2026), por si había correcciones a mano para recuperar.
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_origen TEXT")
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_previos TEXT")
    # 30/11/2026: si la IA falla con una marca, se anota y no se reintenta enseguida (antes se
    # reintentaba cada 20 minutos para siempre: unos USD 0,40 por día tirados en noviembre).
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_error TEXT")
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_error_en TIMESTAMPTZ")
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS conceptos_intentos INT NOT NULL DEFAULT 0")
    # Sensibilidad de la vigilancia con juez IA: 'identicas' | 'similares' (NULL = similares) | 'amplia'.
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS sensibilidad_vigilancia TEXT")
    # Vigilancia paga por marca (27/11/2026): si el cliente nos paga la vigilancia de esta marca (se le cobra y se le
    # manda el informe), aparte de si la vigilamos (`vigilar`). clientes.vigilancia_contratada pasa a ser la suma:
    # el cliente la tiene contratada si paga al menos una marca (ver sincronizar_contratada).
    cur.execute("ALTER TABLE cartera_marcas ADD COLUMN IF NOT EXISTS vigilancia_paga BOOLEAN NOT NULL DEFAULT false")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cartera_novedades (
            id             BIGSERIAL PRIMARY KEY,
            acta           TEXT NOT NULL,
            cliente_id     INTEGER,
            tipo           TEXT NOT NULL,
            texto          TEXT NOT NULL,
            detectado_en   TIMESTAMPTZ NOT NULL DEFAULT now(),
            notificado_en  TIMESTAMPTZ
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cartera_novedades_acta ON cartera_novedades(acta, detectado_en DESC)")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_cartera_novedades_cliente ON cartera_novedades(cliente_id, detectado_en DESC)"
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cartera_matriculas (
            matricula  TEXT PRIMARY KEY,
            nombre     TEXT,
            alta_en    TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cartera_descartes (
            acta            TEXT PRIMARY KEY,
            descartado_por  TEXT,
            descartado_en   TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cartera_avisos_plazo (
            acta        TEXT NOT NULL,
            tipo        TEXT NOT NULL,
            fecha       DATE NOT NULL,
            umbral      INTEGER NOT NULL,
            avisado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (acta, tipo, fecha, umbral)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS solicitudes_escaneadas (
            acta                TEXT PRIMARY KEY,
            denominacion        TEXT,
            tipo                TEXT,
            clase               INTEGER,
            titular             TEXT,
            cuit                TEXT,
            fecha_presentacion  DATE,
            agente              TEXT,
            matricula_agente    TEXT,
            caracter            TEXT,
            es_lead             BOOLEAN,
            creado_en           TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_solicitudes_escaneadas_cuit ON solicitudes_escaneadas(cuit)")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS vigilancia_alertas (
            id                        BIGSERIAL PRIMARY KEY,
            tipo                      TEXT NOT NULL DEFAULT 'similitud',
            acta_cliente              TEXT,
            cliente_id                INTEGER,
            acta_nueva                TEXT NOT NULL,
            denominacion_nueva        TEXT,
            clase_nueva               INTEGER,
            tipo_nuevo                TEXT,
            titular_nuevo             TEXT,
            cuit_nuevo                TEXT,
            agente_nuevo              TEXT,
            fecha_presentacion_nueva  DATE,
            fuente_nueva              TEXT,
            puntaje                   INTEGER,
            nivel                     TEXT,
            motivos                   TEXT,
            estado                    TEXT NOT NULL DEFAULT 'nueva',
            nota                      TEXT,
            decidido_por              TEXT,
            decidido_en               TIMESTAMPTZ,
            creada_en                 TIMESTAMPTZ NOT NULL DEFAULT now(),
            notificada_en             TIMESTAMPTZ
        )
        """
    )
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_vigilancia_alertas_unica "
        "ON vigilancia_alertas(tipo, COALESCE(acta_cliente, ''), acta_nueva)"
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_vigilancia_alertas_estado ON vigilancia_alertas(estado, creada_en DESC)")
    # Juez con IA (12/11/2026, ver juez_vigilancia.py) y alerta única por marca del cliente
    # (actas_cliente = todas las actas/clases de esa marca: [{"acta":..,"clase":..}]).
    for col, tipo_col in (("actas_cliente", "JSONB"), ("ia_veredicto", "TEXT"), ("ia_nivel", "TEXT"), ("ia_razon", "TEXT"),
                          ("ia_modelo", "TEXT"), ("ia_en", "TIMESTAMPTZ"), ("ia_dominantes", "TEXT"),
                          ("ia_desacuerdo", "BOOLEAN"), ("nivel_motor", "TEXT"), ("ia_productos", "BOOLEAN")):
        cur.execute(f"ALTER TABLE vigilancia_alertas ADD COLUMN IF NOT EXISTS {col} {tipo_col}")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_vigilancia_alertas_nueva ON vigilancia_alertas(acta_nueva)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_vigilancia_alertas_cliente ON vigilancia_alertas(cliente_id)")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS vigilancia_comparadas (
            acta          TEXT PRIMARY KEY,
            firma         TEXT,
            comparada_en  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS vigilancia_clases_relacionadas (
            clase_a  INTEGER NOT NULL,
            clase_b  INTEGER NOT NULL,
            PRIMARY KEY (clase_a, clase_b),
            CONSTRAINT vigilancia_clases_orden CHECK (clase_a < clase_b)
        )
        """
    )
    cur.execute("CREATE TABLE IF NOT EXISTS vigilancia_palabras_genericas (palabra TEXT PRIMARY KEY)")
    cur.execute("CREATE TABLE IF NOT EXISTS vigilancia_config (clave TEXT PRIMARY KEY, valor TEXT)")

    # Datos iniciales: una sola vez (si alguien borra un par o una palabra
    # desde el panel, no tiene que volver a aparecer en el próximo arranque).
    cur.execute("SELECT 1 FROM vigilancia_config WHERE clave = 'semilla_aplicada'")
    if not cur.fetchone():
        for a, b in CLASES_RELACIONADAS_DEFAULT:
            cur.execute(
                "INSERT INTO vigilancia_clases_relacionadas (clase_a, clase_b) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (min(a, b), max(a, b)),
            )
        for p in PALABRAS_GENERICAS_DEFAULT:
            cur.execute(
                "INSERT INTO vigilancia_palabras_genericas (palabra) VALUES (%s) ON CONFLICT DO NOTHING", (p,)
            )
        for k, v in CONFIG_DEFAULT.items():
            cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES (%s, %s) ON CONFLICT DO NOTHING", (k, v))
        cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES ('semilla_aplicada', '1')")
    # 13/11/2026: el umbral general pasa de 75 a 65 (ahora el juez con IA filtra el ruido). Una sola vez;
    # si alguien lo había cambiado a mano (otro valor que 75), se respeta.
    cur.execute("SELECT 1 FROM vigilancia_config WHERE clave = 'umbral_65_aplicado'")
    if not cur.fetchone():
        cur.execute("UPDATE vigilancia_config SET valor = '65' WHERE clave = 'umbral' AND valor = '75'")
        cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES ('umbral_65_aplicado', now()::text) "
                    "ON CONFLICT (clave) DO NOTHING")
    # Vigilancia paga por año (27/11/2026): qué marcas pagaron la vigilancia cada año (para ofrecerla el año
    # siguiente). cartera_marcas.vigilancia_paga = pagó el año en curso (ver sincronizar_pagas).
    cur.execute("""CREATE TABLE IF NOT EXISTS cartera_vigilancia_pagos (
                       acta        TEXT NOT NULL REFERENCES cartera_marcas(acta) ON DELETE CASCADE ON UPDATE CASCADE,
                       anio        INTEGER NOT NULL,
                       marcado_por TEXT,
                       marcado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
                       PRIMARY KEY (acta, anio))""")
    # 27/11/2026: la vigilancia paga pasa del cliente a cada marca. Una sola vez: en los clientes que la tenían
    # contratada, quedan pagas las marcas que se estaban vigilando (o todas, si no vigilaba ninguna).
    cur.execute("SELECT 1 FROM vigilancia_config WHERE clave = 'vigilancia_paga_por_marca'")
    if not cur.fetchone():
        cur.execute("""UPDATE cartera_marcas cm SET vigilancia_paga = true FROM clientes c
                       WHERE c.id = cm.cliente_id AND c.vigilancia_contratada
                         AND (cm.vigilar OR NOT EXISTS (SELECT 1 FROM cartera_marcas x WHERE x.cliente_id = c.id AND x.vigilar))""")
        cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES ('vigilancia_paga_por_marca', now()::text) "
                    "ON CONFLICT (clave) DO NOTHING")
    cur.execute("SELECT 1 FROM vigilancia_config WHERE clave = 'vigilancia_pagos_por_anio'")
    if not cur.fetchone():   # lo marcado como pago hasta hoy cuenta como pagado en el año en curso
        cur.execute("INSERT INTO cartera_vigilancia_pagos (acta, anio, marcado_por) "
                    "SELECT acta, %s, 'migración' FROM cartera_marcas WHERE vigilancia_paga ON CONFLICT DO NOTHING",
                    (hoy_ar().year,))
        cur.execute("INSERT INTO vigilancia_config (clave, valor) VALUES ('vigilancia_pagos_por_anio', now()::text) "
                    "ON CONFLICT (clave) DO NOTHING")
    sincronizar_pagas(cur)


def sincronizar_pagas(cur, actas=None):
    """cartera_marcas.vigilancia_paga = pagó la vigilancia el año en curso; y con eso, la vigilancia contratada del
    cliente. Al cambiar el año, las marcas que todavía no pagaron el nuevo año quedan como no pagas."""
    anio = hoy_ar().year
    cur.execute("""UPDATE cartera_marcas cm SET vigilancia_paga = x.paga
                   FROM (SELECT m.acta, EXISTS (SELECT 1 FROM cartera_vigilancia_pagos p WHERE p.acta = m.acta AND p.anio = %s) AS paga
                         FROM cartera_marcas m""" + (" WHERE m.acta = ANY(%s)" if actas else "") + """) x
                   WHERE cm.acta = x.acta AND cm.vigilancia_paga IS DISTINCT FROM x.paga
                   RETURNING cm.cliente_id""", [anio] + ([list(actas)] if actas else []))
    ids = [f["cliente_id"] if isinstance(f, dict) else f[0] for f in cur.fetchall()]
    if actas:
        cur.execute("SELECT DISTINCT cliente_id FROM cartera_marcas WHERE acta = ANY(%s)", (list(actas),))
        ids += [f["cliente_id"] if isinstance(f, dict) else f[0] for f in cur.fetchall()]
    sincronizar_contratada(cur, ids)


def marcar_pagos(cur, actas, anio: int, pago: bool, usuario: str = None):
    """Marca (o desmarca) que esas actas pagaron la vigilancia en `anio`, y sincroniza lo del año en curso."""
    actas = [str(a).strip() for a in actas or [] if str(a).strip()]
    if not actas:
        return 0
    if pago:
        cur.execute("INSERT INTO cartera_vigilancia_pagos (acta, anio, marcado_por) "
                    "SELECT acta, %s, %s FROM cartera_marcas WHERE acta = ANY(%s) ON CONFLICT DO NOTHING",
                    (anio, usuario, actas))
    else:
        cur.execute("DELETE FROM cartera_vigilancia_pagos WHERE anio = %s AND acta = ANY(%s)", (anio, actas))
    n = cur.rowcount
    sincronizar_pagas(cur, actas)
    return n


# ── Importar los pagos de vigilancia de una planilla (27/11/2026) ─────────────────────────────────────────
# Se pegan las filas copiadas de la planilla: MARCA, CLASE y TIPO separados por tabulación (o «;»). Si en la
# columna de la clase viene un número de acta (7 o más dígitos), se busca por acta.
def parsear_pagos(texto: str) -> list:
    import re
    filas = []
    for linea in (texto or "").splitlines():
        if not linea.strip():
            continue
        partes = [p.strip() for p in re.split(r"\t|;|\s{2,}", linea.strip()) if p.strip()]
        if len(partes) < 2 and re.search(r"\s(\d{1,2}|\d{7,})\s*$", linea.strip()):
            m = re.match(r"(.*?)\s+(\d+)\s*$", linea.strip())
            partes = [m.group(1), m.group(2)]
        if len(partes) < 2:
            filas.append({"linea": linea.strip(), "marca": partes[0] if partes else "", "error": "falta la clase"})
            continue
        marca, segundo, tipo = partes[0], re.sub(r"\D", "", partes[1]), (partes[2] if len(partes) > 2 else "")
        if normalizar_nombre(marca) in ("MARCA",) and not segundo:
            continue   # encabezado de la planilla
        fila = {"linea": linea.strip(), "marca": marca, "tipo": tipo[:1].upper() if tipo else ""}
        if len(segundo) >= 7:
            fila["acta"] = segundo
        elif segundo:
            fila["clase"] = int(segundo)
        else:
            fila["error"] = "falta la clase"
        filas.append(fila)
    return filas


def emparejar_pagos(filas: list, marcas: list) -> dict:
    """filas de parsear_pagos + marcas de la cartera [{acta, denominacion, clase, tipo, ...}] →
    {"encontradas": [marca + linea], "no_encontradas": [fila]}. Mismo nombre (sin tildes ni signos) y misma clase;
    si hay varias (por ejemplo denominativa y mixta) y la fila dice el tipo, se usa el tipo; si no, van todas."""
    por_acta = {str(m["acta"]): m for m in marcas}
    por_nombre = {}
    for m in marcas:
        por_nombre.setdefault((normalizar_nombre(m.get("denominacion")), str(m.get("clase") or "")), []).append(m)
    enc, no, vistas = [], [], set()
    for f in filas:
        if f.get("error"):
            no.append(f); continue
        if f.get("acta"):
            cand = [por_acta[f["acta"]]] if f["acta"] in por_acta else []
        else:
            cand = por_nombre.get((normalizar_nombre(f["marca"]), str(f["clase"])), [])
            if len(cand) > 1 and f.get("tipo"):
                del_tipo = [m for m in cand if (m.get("tipo") or "")[:1].upper() == f["tipo"]]
                cand = del_tipo or cand
        if not cand:
            no.append({**f, "error": "no está en la cartera"}); continue
        for m in cand:
            if m["acta"] not in vistas:
                vistas.add(m["acta"])
                enc.append({**m, "linea": f["linea"]})
    return {"encontradas": enc, "no_encontradas": no}


def sincronizar_contratada(cur, cliente_ids):
    """clientes.vigilancia_contratada = paga al menos una marca. La fecha «desde» se pone la primera vez que pasa a
    contratada y se borra si deja de estarlo. Se llama después de tocar vigilancia_paga, mover o sacar marcas."""
    ids = [i for i in set(cliente_ids or []) if i]
    if not ids:
        return
    cur.execute("""UPDATE clientes c SET
                       vigilancia_contratada = x.paga,
                       vigilancia_desde = CASE WHEN x.paga THEN COALESCE(c.vigilancia_desde, %s) ELSE NULL END
                   FROM (SELECT c2.id, EXISTS (SELECT 1 FROM cartera_marcas cm WHERE cm.cliente_id = c2.id AND cm.vigilancia_paga) AS paga
                         FROM clientes c2 WHERE c2.id = ANY(%s)) x
                   WHERE c.id = x.id AND (c.vigilancia_contratada IS DISTINCT FROM x.paga
                                          OR (x.paga AND c.vigilancia_desde IS NULL))""", (hoy_ar(), ids))


# ── Unir clientes duplicados ──────────────────────────────────────────────
# (tabla, columna que apunta al cliente): todo lo que cuelga de un cliente y tiene que pasar al que queda.
DEPENDIENTES_CLIENTE = (
    ("cartera_marcas", "cliente_id"),
    ("cartera_novedades", "cliente_id"),
    ("vigilancia_alertas", "cliente_id"),
    ("formularios_respuestas", "cliente_id"),
    ("poderes_generados", "cliente_id"),
    ("informes_viabilidad", "cliente_id"),
    # 03/12/2026: también lo de Seguimientos. Antes, al unir, los trabajos del cliente borrado se borraban con él
    # (ON DELETE CASCADE), igual que sus notas.
    ("trabajos", "cliente_id"),
    ("clientes_notas", "cliente_id"),
    ("trabajos_menciones", "cliente_id"),
    ("seguimiento_followups_manuales", "cliente_id"),
    ("ia_consumo_marca", "cliente_id"),
)
COMPLETAR_CLIENTE = ("cuit", "email", "telefono", "contacto")


class UnionError(Exception):
    """No se puede unir (cliente inexistente, mismo cliente, CUIT distinto sin forzar...)."""


def normalizar_nombre(nombre) -> str:
    """Nombre sin tildes ni puntuación, en mayúsculas y con espacios simples (para comparar o buscar)."""
    import re
    import unicodedata
    n = unicodedata.normalize("NFKD", nombre or "")
    n = "".join(c for c in n if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 ]+", " ", n).upper()).strip()


def _fila(cur):
    f = cur.fetchone()
    if f is None or isinstance(f, dict):
        return f
    return dict(zip([d[0] for d in cur.description], f))


def contar_dependientes(cur, cliente_id: int) -> dict:
    """Cuántas filas de cada tabla cuelgan de un cliente (solo las tablas que existen)."""
    cuentas = {}
    for tabla, col in DEPENDIENTES_CLIENTE:
        cur.execute("SELECT to_regclass(%s) IS NOT NULL AS ok", (tabla,))
        if _fila(cur)["ok"]:
            cur.execute(f"SELECT COUNT(*) AS n FROM {tabla} WHERE {col} = %s", (cliente_id,))
            cuentas[tabla] = _fila(cur)["n"]
    return cuentas


def unir_clientes(cur, origen_id: int, destino_id: int, forzar: bool = False, usuario: str = "unión de clientes",
                  simular: bool = False) -> dict:
    """Pasa todo lo del cliente ORIGEN al cliente DESTINO (marcas de la cartera, novedades, alertas,
    formularios y poderes) y borra el origen. El destino conserva su tag y su vigilancia; si le falta CUIT,
    email, teléfono o contacto y el origen los tiene, se completan; las notas se juntan. Si los dos tienen
    CUIT y es distinto, no se une salvo `forzar`. Con `simular` solo cuenta, sin escribir.
    El que llama hace el commit. Devuelve {"movidas": {tabla: n}, "completados": [...]}."""
    if origen_id == destino_id:
        raise UnionError("El origen y el destino son el mismo cliente")
    cur.execute("SELECT * FROM clientes WHERE id = ANY(%s)", ([origen_id, destino_id],))
    filas = {}
    for f in cur.fetchall():
        f = f if isinstance(f, dict) else dict(zip([d[0] for d in cur.description], f))
        filas[f["id"]] = f
    for cid in (origen_id, destino_id):
        if cid not in filas:
            raise UnionError(f"No existe el cliente #{cid}")
    org, dst = filas[origen_id], filas[destino_id]
    solo_digitos = lambda v: "".join(ch for ch in str(v or "") if ch.isdigit())
    if org.get("cuit") and dst.get("cuit") and solo_digitos(org["cuit"]) != solo_digitos(dst["cuit"]) and not forzar:
        raise UnionError("Los dos clientes tienen CUIT distinto: hay que confirmar que son la misma persona")
    movidas = contar_dependientes(cur, origen_id)
    completados = [c for c in COMPLETAR_CLIENTE if not dst.get(c) and org.get(c)]
    if simular:
        return {"movidas": movidas, "completados": completados}
    for tabla in movidas:
        col = dict(DEPENDIENTES_CLIENTE)[tabla]
        cur.execute(f"UPDATE {tabla} SET {col} = %s WHERE {col} = %s", (destino_id, origen_id))
    for c in completados:
        cur.execute(f"UPDATE clientes SET {c} = %s WHERE id = %s", (org[c], destino_id))
    if (org.get("notas") or "").strip():
        previas = (dst.get("notas") or "").strip()
        cur.execute("UPDATE clientes SET notas = %s WHERE id = %s",
                    ((previas + "\n\n" if previas else "") + org["notas"].strip(), destino_id))
    cur.execute("UPDATE clientes SET modificado_en = now(), modificado_por = %s WHERE id = %s", (usuario, destino_id))
    cur.execute("DELETE FROM clientes WHERE id = %s", (origen_id,))
    sincronizar_contratada(cur, [destino_id])
    return {"movidas": movidas, "completados": completados}


def posibles_duplicados(cur, cliente_id: int) -> list:
    """Otros clientes activos que parecen el mismo (03/12/2026, Leonardo Mazziotti dos veces): mismo CUIT, mismo
    mail o mismo nombre. Cada uno: {id, nombre, cuit, email, marcas, trabajos, motivos}."""
    cur.execute("SELECT id, nombre, cuit, email FROM clientes WHERE id = %s", (cliente_id,))
    c = _fila(cur)
    if not c:
        return []
    cuit = "".join(ch for ch in str(c.get("cuit") or "") if ch.isdigit())
    mail = (c.get("email") or "").strip().lower()
    nombre = normalizar_nombre(c.get("nombre"))
    cur.execute("""SELECT c.id, c.nombre, c.cuit, c.email,
                          (SELECT COUNT(*) FROM cartera_marcas m WHERE m.cliente_id = c.id) AS marcas
                   FROM clientes c
                   WHERE c.id <> %s AND c.activo
                     AND ((%s <> '' AND regexp_replace(coalesce(c.cuit, ''), '\\D', '', 'g') = %s)
                          OR (%s <> '' AND lower(trim(coalesce(c.email, ''))) = %s)
                          OR upper(trim(c.nombre)) = upper(trim(%s)))""",
                (cliente_id, cuit, cuit, mail, mail, c.get("nombre") or ""))
    out = []
    for f in cur.fetchall():
        f = f if isinstance(f, dict) else dict(zip([d[0] for d in cur.description], f))
        motivos = []
        if cuit and "".join(ch for ch in str(f.get("cuit") or "") if ch.isdigit()) == cuit:
            motivos.append("mismo CUIT")
        if mail and (f.get("email") or "").strip().lower() == mail:
            motivos.append("mismo mail")
        if normalizar_nombre(f.get("nombre")) == nombre:
            motivos.append("mismo nombre")
        if motivos:
            out.append({**f, "motivos": motivos})
    return out


def leer_config(cur) -> dict:
    cur.execute("SELECT clave, valor FROM vigilancia_config")
    filas = cur.fetchall()
    conf = dict(CONFIG_DEFAULT)
    for f in filas:
        k, v = (f["clave"], f["valor"]) if isinstance(f, dict) else f
        conf[k] = v
    return {
        "umbral": int(conf["umbral"]),
        "nivel_alta": int(conf["nivel_alta"]),
        "nivel_media": int(conf["nivel_media"]),
        "meses_universo": int(conf["meses_universo"]),
    }


# ── Plazos ────────────────────────────────────────────────────────────────

def hoy_ar():
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).date()


def sumar_anios(d, anios: int):
    """Art. 6 CCyC: mismo día del mes; si no existe (29/02), el último día."""
    anio = d.year + anios
    return d.replace(year=anio, day=min(d.day, calendar.monthrange(anio, d.month)[1]))


def urgencia(dias: int) -> str:
    if dias < 0:
        return "vencido"
    if dias <= 7:
        return "urgente"
    if dias <= 60:
        return "proximo"
    return "lejano"


def _a_fecha(v):
    if v is None or isinstance(v, _dt.date) and not isinstance(v, _dt.datetime):
        return v
    if isinstance(v, _dt.datetime):
        return v.date()
    try:
        return _dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def nombre_marca(r) -> str:
    nombre = (r.get("denominacion") or "").strip()
    if nombre:
        return nombre
    return "(figurativa, sin texto)" if (r.get("tipo") or "").strip().upper() == "F" else "(nombre pendiente)"


def plazos_marca_cartera(r, hoy=None) -> list:
    """Plazos orientativos de una marca propia de la cartera (mismo criterio
    que el CRM, ver _plazos_de_marcas en app.py): cierre del plazo de
    oposición de terceros (30 días corridos desde la publicación), oposición
    o vista recibida, ventana de la DJ de uso de medio término (año siguiente
    al 5.º aniversario de la concesión) y vencimiento del registro (tal como
    lo informa INPI). La fecha exacta se confirma siempre en el expediente."""
    hoy = hoy or hoy_ar()
    plazos = []

    def agregar(tipo, titulo, fecha, detalle="", urg=None):
        dias = (fecha - hoy).days
        plazos.append({
            "acta": r["acta"], "marca": nombre_marca(r), "clase": r.get("clase"),
            "cliente_id": r.get("cliente_id"), "cliente": r.get("cliente_nombre"),
            "tipo": tipo, "titulo": titulo, "detalle": detalle,
            "fecha": fecha, "dias": dias, "urgencia": urg or urgencia(dias),
        })

    estado = r.get("estado_tramite")
    pub = _a_fecha(r.get("fecha_publicacion"))
    if pub and estado not in ESTADOS_FINALES:
        cierre = pub + _dt.timedelta(days=30)
        if (hoy - cierre).days <= 30:
            abierto = hoy <= cierre
            agregar("oposicion_terceros",
                    "Cierra el plazo para que terceros se opongan" if abierto else "Cerró el plazo de oposición de terceros",
                    cierre, f"Publicada el {pub.strftime('%d/%m/%Y')} · 30 días corridos")
    if r.get("tuvo_oposicion") and estado not in ESTADOS_FINALES:
        detalle = (r.get("detalle_oposicion") or "").strip()
        agregar("oposicion_recibida", "Recibió una oposición / vista", hoy,
                "El plazo para responder corre desde la notificación: confirmar en el expediente"
                + (f" · {detalle}" if detalle else ""), urg="urgente")
    conc = _a_fecha(r.get("fecha_concesion"))
    if conc and estado == "Concedida":
        desde = sumar_anios(conc, 5)
        hasta = sumar_anios(conc, 6)
        if hoy < desde:
            agregar("ddjj", "Se abre la DJ de uso de medio término", desde,
                    f"Ventana hasta el {hasta.strftime('%d/%m/%Y')} (concedida el {conc.strftime('%d/%m/%Y')})")
        elif hoy <= hasta:
            agregar("ddjj", "Cierra la DJ de uso de medio término", hasta,
                    f"Ventana abierta desde el {desde.strftime('%d/%m/%Y')}")
    venc = _a_fecha(r.get("fecha_vencimiento_marca"))
    if venc and (hoy - venc).days <= 180:
        agregar("renovacion", "Vence el registro (renovación)" if venc >= hoy else "Venció el registro",
                venc, "Fecha de vencimiento informada por INPI")
    return plazos


def dias_deteccion(detectada_en, publicacion, hoy=None) -> dict:
    """Ventaja de la detección temprana de una solicitud nueva.
    antes: días entre que el sistema la vio (escaneo diario o alerta, lo primero) y su publicación en el
           boletín (negativo = se vio después de publicarse); None si todavía no se publicó.
    desde: días desde que se detectó (para las que todavía no se publicaron)."""
    hoy = hoy or hoy_ar()
    if not detectada_en:
        return {"antes": None, "desde": None}
    if isinstance(detectada_en, _dt.datetime):
        ar = _dt.timezone(_dt.timedelta(hours=-3))
        detectada_en = detectada_en.astimezone(ar).date() if detectada_en.tzinfo else detectada_en.date()
    pub = _a_fecha(publicacion)
    return {"antes": (pub - detectada_en).days if pub else None, "desde": (hoy - detectada_en).days}


def plazo_oposicion_alerta(a, hoy=None):
    """Para una alerta de vigilancia: hasta cuándo se puede presentar una
    oposición a la marca nueva (30 días corridos desde su publicación).
    None si todavía no se publicó (detectada por el escaneo, pre-boletín) o
    si el plazo cerró hace más de 30 días."""
    hoy = hoy or hoy_ar()
    pub = _a_fecha(a.get("publicacion_nueva"))
    if not pub:
        return None
    cierre = pub + _dt.timedelta(days=30)
    dias = (cierre - hoy).days
    if dias < -30:
        return None
    return {
        "acta": a.get("acta_cliente"), "marca": a.get("denominacion_cliente") or "",
        "clase": a.get("clase_cliente"), "cliente_id": a.get("cliente_id"), "cliente": a.get("cliente_nombre"),
        "alerta_id": a.get("id"), "tipo": "oposicion_vigilancia",
        "titulo": ("Vence el plazo para oponerse a " if dias >= 0 else "Venció el plazo para oponerse a ")
                  + f"«{a.get('denominacion_nueva') or 'marca sin nombre'}» (acta {a.get('acta_nueva')}, clase {a.get('clase_nueva')})",
        "detalle": f"Publicada el {pub.strftime('%d/%m/%Y')} · alerta {ESTADOS_ALERTA.get(a.get('estado'), a.get('estado'))}",
        "fecha": cierre, "dias": dias, "urgencia": urgencia(dias),
    }


# ── Alta y actualización de marcas de la cartera desde un expediente ───────

def _json(v):
    import json
    return json.dumps(v) if v is not None else None


def _vacio_a_none(v):
    return None if v in ("", None) else v


CAMPOS_EXPEDIENTE = (
    "denominacion", "tipo", "clase", "titular", "cuit", "fecha_presentacion", "fecha_publicacion",
    "agente", "matricula_agente", "caracter", "estado_tramite", "fecha_concesion", "numero_disposicion",
    "fecha_vencimiento_marca", "tuvo_oposicion", "detalle_oposicion", "movimientos",
    "ultimo_movimiento", "ultimo_movimiento_fecha", "ubicacion_actual", "ubicacion_fecha",
)


# Número del boletín donde se publicó la marca (30/11/2026, TIMBEROS): sale de la fila «Hoja Publicacion» de la
# grilla del expediente, cuya referencia es el número de boletín («2026-11-25|Hoja Publicacion|11156»).
SQL_BOLETIN_PUBLICACION = """(SELECT NULLIF(split_part(g, '|', 3), '')
      FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(cm.grilla_claves) = 'array'
                                          THEN cm.grilla_claves ELSE '[]'::jsonb END) g
      WHERE lower(split_part(g, '|', 2)) IN ('hoja publicacion', 'hoja publicación') LIMIT 1)"""


def boletin_publicacion(grilla_claves):
    """«11156» a partir de la grilla del expediente (lista de «fecha|indice|referencia»), o None."""
    for c in grilla_claves or []:
        partes = str(c).split("|")
        if len(partes) >= 3 and partes[1].strip().lower() in ("hoja publicacion", "hoja publicación"):
            ref = re.sub(r"\D", "", partes[2])
            return ref or (partes[2].strip() or None)
    return None


def _valores_expediente(info: dict) -> dict:
    """Lo que se guarda de una consulta a INPI, con los vacíos como NULL (un
    vacío nunca pisa un dato que ya teníamos: ver COALESCE en los UPDATE)."""
    v = {k: _vacio_a_none(info.get(k)) for k in CAMPOS_EXPEDIENTE}
    v["grilla_claves"] = _json(info.get("grilla_claves"))
    return v


def guardar_logo_expediente(cur, acta: str, info: dict) -> bool:
    """Guarda el logo que trajo la consulta al expediente de INPI (`info["logo"]`) en la misma
    tabla que usa el «Análisis de marca» (analisis_marca), así se ve en Clientes y en el análisis.
    - Si la consulta no salió bien, no toca nada.
    - Si trajo logo, lo guarda (reemplaza el anterior).
    - Si no trajo y todavía no se había mirado el expediente, deja anotado que ya se miró
      (una marca denominativa no tiene logo); si ya se había mirado, no pisa nada.
    Nunca rompe la carga de la marca: un problema con el logo se ignora (savepoint)."""
    if info.get("estado_consulta") != "ok":
        return False
    cur.execute("SAVEPOINT guardar_logo_sp")
    try:
        import analisis_marca
        if info.get("logo"):
            guardado = analisis_marca.guardar_logo(cur, acta, info["logo"])
        else:
            cur.execute("SELECT logo_consultado_en FROM analisis_marca WHERE acta = %s", (acta,))
            f = cur.fetchone()
            ya = (f[0] if not isinstance(f, dict) else f.get("logo_consultado_en")) if f else None
            guardado = False
            if not ya:
                analisis_marca.guardar_logo(cur, acta, None)
        cur.execute("RELEASE SAVEPOINT guardar_logo_sp")
        return guardado
    except Exception:  # noqa: BLE001 — el logo es accesorio, la marca se carga igual
        cur.execute("ROLLBACK TO SAVEPOINT guardar_logo_sp")
        return False


def alta_marca_cartera(cur, cliente_id: int, acta: str, info: dict, usuario: str, origen_carga: str = "acta"):
    """Inserta una marca en la cartera de un cliente con lo que devolvió
    inpi_lead.consultar_expediente(). Si la consulta no terminó bien (bloqueo,
    error de conexión) la marca se guarda igual, marcada como pendiente de
    consultar (consultado_en NULL): scripts/revisar_cartera.py la completa
    solo. Si el acta ya estaba en la cartera de ESTE cliente, completa los
    datos sin pisar nada con vacíos; si estaba en otro cliente no toca nada
    (el que llama decide si la mueve)."""
    ok = info.get("estado_consulta") == "ok"
    v = _valores_expediente(info) if ok else {k: None for k in CAMPOS_EXPEDIENTE + ("grilla_claves",)}
    ahora = _dt.datetime.now(_dt.timezone.utc) if ok else None
    error = None if ok else (info.get("error") or "todavía sin consultar")
    cols = list(CAMPOS_EXPEDIENTE) + ["grilla_claves"]
    placeholders = ", ".join("%s::jsonb" if c == "grilla_claves" else "%s" for c in cols)
    sets = ", ".join(f"{c} = COALESCE(EXCLUDED.{c}, cartera_marcas.{c})" for c in cols)
    cur.execute(
        f"""
        INSERT INTO cartera_marcas (acta, cliente_id, {", ".join(cols)}, origen_carga, consultado_en, error_consulta, alta_por)
        VALUES (%s, %s, {placeholders}, %s, %s, %s, %s)
        ON CONFLICT (acta) DO UPDATE SET {sets},
            consultado_en = COALESCE(EXCLUDED.consultado_en, cartera_marcas.consultado_en),
            error_consulta = EXCLUDED.error_consulta
        WHERE cartera_marcas.cliente_id = EXCLUDED.cliente_id
        """,
        [acta, cliente_id] + [v[c] for c in cols] + [origen_carga, ahora, error, usuario],
    )
    if ok:
        guardar_logo_expediente(cur, acta, info)


def adoptar_informes(cur, cliente_id: int) -> list:
    """Pasa a la ficha del cliente los informes que se hicieron cuando todavía era lead (11/12/2026, CUENTA
    DIRECTA: el informe se creó antes que el cliente y el trabajo). Un informe sin cliente es suyo si la clave
    del lead es su CUIT, si el nombre del lead es el suyo, o si el informe nombra un acta de su cartera.
    Devuelve los ids que pasó."""
    cur.execute(r"""
        UPDATE informes_viabilidad i SET cliente_id = c.id
        FROM clientes c
        WHERE c.id = %s AND i.cliente_id IS NULL AND i.lead_clave IS NOT NULL AND (
              (length(regexp_replace(coalesce(c.cuit, ''), '\D', '', 'g')) = 11
               AND regexp_replace(i.lead_clave, '\D', '', 'g') = regexp_replace(c.cuit, '\D', '', 'g'))
           OR upper(regexp_replace(btrim(i.lead_clave), '\s+', ' ', 'g')) = upper(regexp_replace(btrim(c.nombre), '\s+', ' ', 'g'))
           OR upper(regexp_replace(btrim(coalesce(i.lead_nombre, '')), '\s+', ' ', 'g')) = upper(regexp_replace(btrim(c.nombre), '\s+', ' ', 'g'))
           OR EXISTS (SELECT 1 FROM cartera_marcas m WHERE m.cliente_id = c.id
                      AND i.datos::text ~ ('(^|[^0-9])' || m.acta || '([^0-9]|$)')))
        RETURNING i.id""", (cliente_id,))
    return [(r["id"] if isinstance(r, dict) else r[0]) for r in cur.fetchall()]


def sumar_marcas_por_cuit(conexion, cliente_id: int, cuit: str = None, usuario: str = "panel",
                          completar: bool = True, maximo: int = 40) -> dict:
    """Suma a la ficha del cliente las marcas que INPI tiene con su CUIT (11/12/2026, Lion Muñoz completó el
    formulario y no aparecía CUENTA DIRECTA). Busca en el webservice ConsultaCuitOTitular, carga las actas que no
    están en la cartera de nadie (con denominación, clase y tipo del webservice, así se ven enseguida) y, si
    `completar`, consulta cada expediente para completar el resto. Si no se pasa el CUIT, usa el del cliente o
    el de su último formulario. Devuelve {"cuit", "sumadas": [actas], "en_otro_cliente": [{acta, cliente}]}."""
    import psycopg2.extras
    import inpi_lead
    dig = lambda v: "".join(ch for ch in str(v or "") if ch.isdigit())
    with conexion() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT cuit FROM clientes WHERE id = %s", (cliente_id,))
            c = cur.fetchone()
            if not c:
                return {"cuit": None, "sumadas": [], "en_otro_cliente": []}
            cuit = dig(cuit) or dig(c["cuit"])
            if len(cuit) != 11:
                cur.execute("""SELECT datos->>'cuit' AS cuit FROM formularios_respuestas WHERE cliente_id = %s
                               ORDER BY recibido_en DESC LIMIT 1""", (cliente_id,))
                f = cur.fetchone()
                cuit = dig(f and f["cuit"])
    if len(cuit) != 11:
        return {"cuit": None, "sumadas": [], "en_otro_cliente": []}
    filas = inpi_lead.consultar_titular_ws(cuit=cuit)
    porActa = {}
    for r in filas:
        a = dig(r.get("Acta"))
        if a and a not in porActa:
            porActa[a] = r
    sumadas, en_otro = [], []
    with conexion() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""SELECT cm.acta, cm.cliente_id, c.nombre FROM cartera_marcas cm
                           JOIN clientes c ON c.id = cm.cliente_id WHERE cm.acta = ANY(%s)""", (list(porActa),))
            ya = {r["acta"]: r for r in cur.fetchall()}
            for a, r in list(porActa.items())[:maximo]:
                if a in ya:
                    if ya[a]["cliente_id"] != cliente_id:
                        en_otro.append({"acta": a, "cliente": ya[a]["nombre"], "cliente_id": ya[a]["cliente_id"]})
                    continue
                alta_marca_cartera(cur, cliente_id, a, {"estado_consulta": "pendiente",
                                                        "error": "sumada por CUIT, falta consultar el expediente"},
                                   usuario, "cuit")
                clase = dig(r.get("Clase"))
                cur.execute("""UPDATE cartera_marcas SET denominacion = COALESCE(denominacion, %s),
                                   clase = COALESCE(clase, %s), tipo = COALESCE(tipo, %s)
                               WHERE acta = %s AND cliente_id = %s""",
                            ((r.get("Denominacion") or "").strip() or None, int(clase) if clase else None,
                             (r.get("Tipo_Marca") or "").strip() or None, a, cliente_id))
                sumadas.append(a)
            cur.execute("UPDATE clientes SET cuit = %s WHERE id = %s AND cuit IS NULL "
                        "AND NOT EXISTS (SELECT 1 FROM clientes x WHERE x.cuit = %s)", (cuit, cliente_id, cuit))
            adoptar_informes(cur, cliente_id)   # los informes que se le hicieron como lead
        conn.commit()
    if completar:
        for a in sumadas:
            try:
                info = inpi_lead.consultar_expediente(a)
                if info.get("estado_consulta") == "ok":
                    with conexion() as conn:
                        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                            alta_marca_cartera(cur, cliente_id, a, info, usuario, "cuit")
                        conn.commit()
            except Exception as e:
                print(f"[cartera] completar {a}: {e}")
    return {"cuit": cuit, "sumadas": sumadas, "en_otro_cliente": en_otro}


def alta_marca_desde_fila(cur, cliente_id: int, fila: dict, usuario: str, origen_carga: str):
    """Suma a la cartera una marca que ya tenemos cargada (tabla `marcas` o
    `solicitudes_escaneadas`), sin consultar INPI. Queda con consultado_en NULL:
    el seguimiento la completa (agente, movimientos, estado) en su próxima
    corrida."""
    cur.execute(
        """
        INSERT INTO cartera_marcas (acta, cliente_id, denominacion, tipo, clase, titular, cuit,
            fecha_presentacion, fecha_publicacion, matricula_agente, caracter, estado_tramite,
            fecha_concesion, numero_disposicion, fecha_vencimiento_marca, tuvo_oposicion,
            detalle_oposicion, origen_carga, alta_por)
        VALUES (%(acta)s, %(cliente_id)s, %(denominacion)s, %(tipo)s, %(clase)s, %(titular)s, %(cuit)s,
            %(fecha_presentacion)s, %(fecha_publicacion)s, %(matricula_agente)s, %(caracter)s, %(estado_tramite)s,
            %(fecha_concesion)s, %(numero_disposicion)s, %(fecha_vencimiento_marca)s, %(tuvo_oposicion)s,
            %(detalle_oposicion)s, %(origen_carga)s, %(alta_por)s)
        ON CONFLICT (acta) DO NOTHING
        """,
        {
            "acta": fila["acta"], "cliente_id": cliente_id,
            "denominacion": _vacio_a_none((fila.get("denominacion_inpi") or fila.get("denominacion") or "").strip()),
            "tipo": _vacio_a_none(fila.get("tipo")), "clase": fila.get("clase"),
            "titular": _vacio_a_none(fila.get("titular")), "cuit": _vacio_a_none(fila.get("cuit")),
            "fecha_presentacion": _a_fecha(fila.get("fecha_presentacion")),
            "fecha_publicacion": _a_fecha(fila.get("fecha_publicacion")),
            "matricula_agente": _vacio_a_none((fila.get("matricula_agente") or "").strip()),
            "caracter": _vacio_a_none(fila.get("caracter")),
            "estado_tramite": fila.get("estado_tramite"), "fecha_concesion": _a_fecha(fila.get("fecha_concesion")),
            "numero_disposicion": fila.get("numero_disposicion"),
            "fecha_vencimiento_marca": _a_fecha(fila.get("fecha_vencimiento_marca")),
            "tuvo_oposicion": fila.get("tuvo_oposicion"), "detalle_oposicion": _vacio_a_none(fila.get("detalle_oposicion")),
            "origen_carga": origen_carga, "alta_por": usuario,
        },
    )
    return cur.rowcount == 1


def _fmt(d):
    d = _a_fecha(d)
    return d.strftime("%d/%m/%Y") if d else "?"


def aplicar_expediente(cur, acta: str, info: dict) -> list:
    """Actualiza una marca de la cartera con una consulta nueva a INPI y deja
    registradas las novedades (cambio de estado, oposición o vista, publicación,
    movimientos nuevos del expediente, cambio de titular). Devuelve la lista de
    (tipo, texto) de las novedades creadas. Nunca pisa un dato con un vacío.

    Si la consulta no salió bien, solo guarda el motivo (la marca se vuelve a
    intentar en la próxima corrida). La primera consulta completa de una marca
    (consultado_en NULL) no genera novedades de movimientos: es la foto
    inicial, no un cambio."""
    cur.execute("SELECT * FROM cartera_marcas WHERE acta = %s FOR UPDATE", (acta,))
    actual = cur.fetchone()
    if actual is None:
        return []
    if not isinstance(actual, dict):
        actual = dict(zip([d[0] for d in cur.description], actual))

    if info.get("estado_consulta") != "ok":
        cur.execute("UPDATE cartera_marcas SET error_consulta = %s WHERE acta = %s",
                    ((info.get("error") or "no se pudo consultar")[:300], acta))
        return []

    v = _valores_expediente(info)
    primera = actual.get("consultado_en") is None
    novedades = []

    est_nuevo, est_viejo = v["estado_tramite"], actual.get("estado_tramite")
    if est_nuevo and est_nuevo != est_viejo:
        texto = f"Estado del trámite: {est_viejo or 'en trámite'} → {est_nuevo}"
        if est_nuevo == "Concedida" and v["fecha_concesion"]:
            texto += f" (concedida el {_fmt(v['fecha_concesion'])}"
            if v["fecha_vencimiento_marca"]:
                texto += f", vence el {_fmt(v['fecha_vencimiento_marca'])}"
            texto += ")"
        if not primera:  # la primera consulta es la foto inicial, no un cambio
            novedades.append(("estado", texto))
    if v["tuvo_oposicion"] and not actual.get("tuvo_oposicion"):
        novedades.append(("oposicion", "Se detectó una oposición o vista en el expediente"
                          + (f": {v['detalle_oposicion']}" if v["detalle_oposicion"] else "")))
    if v["fecha_publicacion"] and not actual.get("fecha_publicacion") and not primera:
        pub = _a_fecha(v["fecha_publicacion"])
        bol = boletin_publicacion(info.get("grilla_claves"))
        novedades.append(("publicacion", f"Se publicó en el boletín{(' N° ' + bol) if bol else ''} el {_fmt(pub)}. "
                                         f"Los terceros pueden oponerse "
                                         f"hasta el {_fmt(pub + _dt.timedelta(days=30))}"))
    if v["titular"] and actual.get("titular") and v["titular"].strip().upper() != actual["titular"].strip().upper():
        novedades.append(("titular", f"Cambió el titular en INPI: «{actual['titular']}» → «{v['titular']}»"))

    ub_nueva, ub_vieja = v["ubicacion_actual"], actual.get("ubicacion_actual")
    if ub_nueva and ub_vieja and ub_nueva != ub_vieja and not primera:
        novedades.append(("ubicacion", f"El expediente pasó de {ub_vieja} a {ub_nueva}"
                                       + (f" (desde el {_fmt(v['ubicacion_fecha'])})" if v["ubicacion_fecha"] else "")))

    nuevos_claves = info.get("grilla_claves")
    if nuevos_claves is not None and not primera and actual.get("grilla_claves") is not None:
        pendientes = list(actual["grilla_claves"])
        nuevos = []
        for c in nuevos_claves:
            if c in pendientes:
                pendientes.remove(c)
            else:
                nuevos.append(c)
        for c in nuevos[:8]:
            fecha, _, resto = c.partition("|")
            indice, _, ref = resto.partition("|")
            novedades.append(("movimiento", f"Nuevo movimiento en el expediente: {(_fmt(fecha) + ' · ') if fecha else ''}"
                                            f"{indice}{(' — ' + ref) if ref else ''}"))

    cols = list(CAMPOS_EXPEDIENTE) + ["grilla_claves"]
    sets = ", ".join(f"{c} = COALESCE(%s{'::jsonb' if c == 'grilla_claves' else ''}, {c})" for c in cols)
    cur.execute(
        f"UPDATE cartera_marcas SET {sets}, consultado_en = now(), error_consulta = NULL WHERE acta = %s",
        [v[c] for c in cols] + [acta],
    )
    guardar_logo_expediente(cur, acta, info)
    # El INPI carga dos veces la toma de intervención y el poder (más su recibo): una sola novedad por acta,
    # avance y fecha, y nunca una que ya estaba (24/11/2026; mismo criterio que el mail diario).
    try:
        import notificaciones_inpi as ni
        cur.execute("SELECT tipo, texto FROM cartera_novedades WHERE acta = %s AND tipo = 'movimiento'", (acta,))
        ya = {ni.clave_novedad(r["tipo"] if isinstance(r, dict) else r[0], r["texto"] if isinstance(r, dict) else r[1])
              for r in cur.fetchall()}
        filas = ni.novedades_sin_repetir([{"tipo": t, "texto": x} for t, x in novedades])
        novedades = [(f["tipo"], f["texto"]) for f in filas
                     if f["tipo"] != "movimiento" or ni.clave_novedad(f["tipo"], f["texto"]) not in ya]
    except Exception as e:   # nunca frena la revisión por esto
        print(f"[cartera] novedades sin repetir ({acta}): {e}")
    for tipo, texto in novedades:
        cur.execute(
            "INSERT INTO cartera_novedades (acta, cliente_id, tipo, texto) VALUES (%s, %s, %s, %s)",
            (acta, actual["cliente_id"], tipo, texto),
        )
    return novedades
