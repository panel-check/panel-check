"""
Escaneo directo de números de acta secuenciales -- adelanta el primer
contacto con un lead en varias semanas respecto de esperar el boletín.

Contexto (confirmado a mano por el usuario el 30/09/2026): el acta es el
número de expediente que INPI asigna al DEPOSITAR la solicitud, no cuando
se publica en el boletín (eso pasa semanas después). Es un contador único
y secuencial para todas las presentaciones de marca. Se probó consultando
a mano el rango 4797001-4797916 (aparecido de un día para el otro) contra
la misma consulta de expediente que ya usa revisar_acta, y el expediente
4797916 ya tenía todos los datos -- incluido el Formulario con el email.

Qué hace esta corrida:
  1. Lee de la tabla escaneo_actas hasta qué número se llegó la última vez.
     Si todavía no hay fila (primera corrida), arranca desde --desde (por
     defecto 4797000 -- CHATTY, la última marca ya conocida a la fecha en
     que se armó este script -- pedido explícito del usuario como punto
     de partida) en vez de intentar adivinarlo de la tabla `marcas`.
  2. Prueba, uno por uno, los números siguientes contra INPI
     (existe_expediente, en validar_leads.py). Si varios seguidos no
     existen todavía, corta esta corrida (el resto los prueba la próxima).
  3. Para cada acta que SÍ existe y resulta ser un lead real (sin
     agente/apoderado en GESTION DEL TRAMITE), guarda clase, denominación,
     tipo, titular, CUIT, email y fecha de depósito -- clase sale de la
     misma página de INPI que ya se consulta para caracter/CUIT, el resto
     del Formulario que ya se descarga para el email (ver revisar_acta).
  4. Guarda el acta con boletin=NULL y fuente='escaneo_directo'. Cuando el
     boletín real la alcance, cargar_db.py va a completar boletin y
     actualizar lo demás sin duplicar la fila (mismo acta = mismo registro).
     A partir de ahí sigue el flujo de siempre (revisar_oposiciones.py
     empieza a mirarla recién cuando fecha_publicacion deja de ser NULL).

Desde el 17/12/2026 TODAS las solicitudes se guardan en `marcas` (Leads): las
que tienen agente/apoderado entran con es_lead = false, su matrícula y su
carácter (en Leads, filtro «Con agente»), para ver la competencia y tener
anotado qué agente lleva cada marca. Con es_lead = false NO entran en nada del
seguimiento de leads: ni búsqueda de mail, ni vistas pre-boletín, ni oposiciones,
ni avisos (todos esos procesos toman solo es_lead = true), ni la revisión del
estado del trámite mientras no tengan boletín (revisar_estado.py). Además todas
quedan en `solicitudes_escaneadas`, que usa la vigilancia marcaria
(scripts/vigilancia.py) para compararlas el mismo día con las marcas de los
clientes. Las que no se pudieron verificar (WAF) no se guardan como «con agente».

Uso:
    DATABASE_URL=... python3 escanear_actas_nuevas.py
    DATABASE_URL=... python3 escanear_actas_nuevas.py --desde 4797000
    DATABASE_URL=... python3 escanear_actas_nuevas.py --tope 3000 --max-minutes 150 --consecutivos-para-frenar 8

Nota: el heurístico de "no existe todavía" (existe_expediente) es
best-effort -- no se pudo probar en vivo desde este entorno (INPI está
bloqueado para este sandbox). Revisar el log de las primeras corridas
reales.
"""

import argparse
import os
import sys
import time
import traceback

import psycopg2
import psycopg2.extras

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "panel"))
import cartera  # noqa: E402  (tablas de la cartera/vigilancia, viven en panel/)

import monitor_bloqueo
from registro import registrar
from validar_leads import calcular_lead_score, crear_sesion, existe_expediente, revisar_acta


def _leer_puntero(conn, desde: int | None) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT ultima_acta_confirmada FROM escaneo_actas WHERE id = 1")
        fila = cur.fetchone()
        # Red de seguridad: el acta más alta que ya guardó el escaneo. Si una
        # corrida se cortó (cancelada a mano, timeout) antes de guardar el
        # puntero, igual se retoma desde ahí y no desde cero (bug real del
        # 30/09/2026: se canceló en ~4797197 y la siguiente volvió a 4797001).
        cur.execute(
            "SELECT COALESCE(MAX(acta::bigint), 0) FROM marcas "
            "WHERE fuente = 'escaneo_directo' AND acta ~ '^[0-9]+$'"
        )
        max_escaneada = cur.fetchone()[0]
        if fila:
            # Ya se sembró antes -- --desde de esta corrida se ignora (solo
            # aplica la primera vez, para no "retroceder" el puntero por
            # error en una corrida manual posterior).
            return max(fila[0], max_escaneada)
        if max_escaneada:
            return max_escaneada
        if desde is not None:
            return desde
        # Sin --desde y primera corrida: no re-escanear todo el historial,
        # arrancar desde la acta más alta que ya tengamos cargada.
        cur.execute("SELECT COALESCE(MAX(acta::bigint), 0) FROM marcas WHERE acta ~ '^[0-9]+$'")
        return cur.fetchone()[0]


def _guardar_puntero(conn, ultima_acta_confirmada: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO escaneo_actas (id, ultima_acta_confirmada, actualizado_en)
            VALUES (1, %s, now())
            ON CONFLICT (id) DO UPDATE SET
                ultima_acta_confirmada = EXCLUDED.ultima_acta_confirmada,
                actualizado_en = now()
            """,
            (ultima_acta_confirmada,),
        )
    conn.commit()


def _guardar_lead(conn, acta: str, info: dict, score: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO marcas (
                acta, boletin, clase, tipo, denominacion, fecha_presentacion,
                titular, cuit, caracter, es_lead, email, email_apoderado,
                lead_score, motivo_sin_email, fecha_publicacion, fuente
            ) VALUES (
                %s, NULL, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'escaneo_directo'
            )
            ON CONFLICT (acta) DO UPDATE SET
                -- Si por lo que sea ya existía (re-corrida, o el boletín se
                -- adelantó), no pisamos nada -- este script solo agrega,
                -- cargar_db.py es quien manda cuando hay boletín real.
                actualizado_en = now()
            """,
            (
                acta, info.get("clase"), info.get("tipo_formulario"), info.get("denominacion_formulario"),
                info.get("fecha_presentacion_formulario"), info.get("titular_formulario"),
                info.get("cuit"), info.get("caracter") or None, info.get("es_lead"),
                info.get("email") or None, info.get("email_apoderado") or None,
                score, info.get("motivo_sin_email") or None, info.get("fecha_publicacion"),
            ),
        )
    conn.commit()


def _guardar_con_apoderado(conn, acta: str, info: dict):
    """Solicitud con agente/apoderado (17/12/2026): a `marcas` con es_lead = false, para verla en Leads (filtro
    «Con agente») con su matrícula. Sin mail ni puntaje: no es un lead y no se le hace seguimiento."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO marcas (
                acta, boletin, clase, tipo, denominacion, fecha_presentacion,
                titular, cuit, caracter, es_lead, matricula_agente, lead_score, fuente
            ) VALUES (%s, NULL, %s, %s, %s, %s, %s, %s, %s, false, %s, 0, 'escaneo_directo')
            ON CONFLICT (acta) DO UPDATE SET actualizado_en = now()
            """,
            (
                acta, info.get("clase"), info.get("tipo_formulario") or None, info.get("denominacion_formulario") or None,
                info.get("fecha_presentacion_formulario") or None, info.get("titular_formulario") or None,
                info.get("cuit") or None, info.get("caracter") or None, info.get("matricula_agente_inpi") or None,
            ),
        )
    conn.commit()


# Una sola vez por corrida, sin consultar INPI: las solicitudes con agente que el escaneo ya había guardado antes
# del 17/12/2026 en solicitudes_escaneadas (y nunca entraron a `marcas`) se suman también a Leads.
SQL_SUMAR_ESCANEADAS_CON_AGENTE = """
    INSERT INTO marcas (acta, boletin, clase, tipo, denominacion, fecha_presentacion, titular, cuit,
                        caracter, es_lead, matricula_agente, lead_score, fuente)
    SELECT s.acta, NULL, s.clase, NULLIF(s.tipo, ''), NULLIF(s.denominacion, ''), s.fecha_presentacion,
           NULLIF(s.titular, ''), NULLIF(s.cuit, ''), s.caracter, false, NULLIF(s.matricula_agente, ''), 0, 'escaneo_directo'
    FROM solicitudes_escaneadas s
    WHERE s.es_lead IS FALSE AND s.caracter IS NOT NULL
    ON CONFLICT (acta) DO NOTHING
"""


def _sumar_escaneadas_con_agente(conn):
    try:
        with conn.cursor() as cur:
            cur.execute(SQL_SUMAR_ESCANEADAS_CON_AGENTE)
            n = cur.rowcount
        conn.commit()
        if n:
            print(f"Se sumaron a Leads {n} solicitudes con agente que el escaneo ya tenía guardadas.")
    except Exception as e:
        conn.rollback()
        print(f"aviso: no se pudieron sumar las solicitudes con agente ya escaneadas ({type(e).__name__}: {e})")


def _guardar_solicitud_escaneada(conn, acta: str, info: dict):
    """Toda acta encontrada por el escaneo (lead o no) queda en
    solicitudes_escaneadas, para la vigilancia. No es fatal: si falla, el
    escaneo sigue (la tabla la crea cartera.crear_tablas al arrancar)."""
    if info.get("caracter") is None:  # no se pudo verificar (WAF/error): no guardar a medias
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO solicitudes_escaneadas (acta, denominacion, tipo, clase, titular, cuit,
                    fecha_presentacion, agente, matricula_agente, caracter, es_lead)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (acta) DO UPDATE SET
                    denominacion = COALESCE(EXCLUDED.denominacion, solicitudes_escaneadas.denominacion),
                    tipo = COALESCE(EXCLUDED.tipo, solicitudes_escaneadas.tipo),
                    clase = COALESCE(EXCLUDED.clase, solicitudes_escaneadas.clase),
                    titular = COALESCE(EXCLUDED.titular, solicitudes_escaneadas.titular),
                    cuit = COALESCE(EXCLUDED.cuit, solicitudes_escaneadas.cuit),
                    agente = COALESCE(EXCLUDED.agente, solicitudes_escaneadas.agente),
                    matricula_agente = COALESCE(EXCLUDED.matricula_agente, solicitudes_escaneadas.matricula_agente),
                    caracter = EXCLUDED.caracter, es_lead = EXCLUDED.es_lead
                """,
                (
                    acta, info.get("denominacion_formulario") or None, info.get("tipo_formulario") or None,
                    info.get("clase"), info.get("titular_formulario") or None, info.get("cuit") or None,
                    info.get("fecha_presentacion_formulario") or None,
                    info.get("agente_inpi") or None, info.get("matricula_agente_inpi") or None,
                    info.get("caracter") or None, info.get("es_lead"),
                ),
            )
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"  acta {acta}: no se pudo guardar en solicitudes_escaneadas ({type(e).__name__})")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tope", type=int, default=3000,
                    help="tope de seguridad de números de acta a probar en esta corrida (el límite real es --max-minutes)")
    ap.add_argument("--max-minutes", type=float, default=None,
                    help="tope de tiempo de la corrida: el escaneo sigue hasta agotar el tiempo o alcanzar el último número existente")
    ap.add_argument("--consecutivos-para-frenar", type=int, default=8,
                     help="si esta cantidad de actas seguidas no existe todavía, se corta la corrida")
    ap.add_argument("--delay", type=float, default=1.5, help="segundos entre acta y acta")
    ap.add_argument("--desde", type=int, default=4797000,
                     help="punto de partida SOLO si es la primera corrida (todavía no hay fila en "
                          "escaneo_actas) -- default: 4797000 (CHATTY, pedido explícito del usuario "
                          "el 30/09/2026). Se ignora en cualquier corrida posterior.")
    args = ap.parse_args()

    dsn = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_PUBLIC_URL")
    if not dsn:
        sys.exit("Falta DATABASE_URL (o DATABASE_PUBLIC_URL)")

    conn = psycopg2.connect(dsn)
    try:
        try:
            with conn.cursor() as cur:
                cartera.crear_tablas(cur)
            conn.commit()
        except Exception as e:
            conn.rollback()
            print(f"aviso: no se pudieron crear las tablas de la cartera ({type(e).__name__})")
        _sumar_escaneadas_con_agente(conn)
        ultima_confirmada = _leer_puntero(conn, args.desde)
        print(f"Último acta confirmada: {ultima_confirmada}. Probando hasta {args.tope} números siguientes...")

        s = crear_sesion()
        probadas = 0
        encontradas = 0
        leads_nuevos = 0
        leads_con_email = 0
        bloqueos = 0
        consecutivos_sin_existir = 0
        bloqueado_seguido = 0

        numero = ultima_confirmada
        ultimo_confirmado = ultima_confirmada  # el puntero real a guardar -- solo avanza en un HIT
        inicio_corrida = time.time()
        huecos = []        # números «no encontrados» desde la última acta que existe
        recuperadas = 0

        def _procesar(acta, _texto, leads_nuevos, leads_con_email):
            info = revisar_acta(s, acta, html_previo=_texto)  # reusa la página ya pedida
            _guardar_solicitud_escaneada(conn, acta, info)
            if info["es_lead"] is True and info.get("email"):
                score = calcular_lead_score({"matricula_agente": "", "es_lead": True, "email": info["email"]})
                _guardar_lead(conn, acta, info, score)
                leads_nuevos += 1
                leads_con_email += 1
                print(f"  acta {acta}: LEAD nuevo detectado antes del boletín (score {score})")
            elif info["es_lead"] is True:
                # Lead real pero sin email todavía -- se guarda igual (motivo
                # queda en motivo_sin_email, igual que el flujo del boletín;
                # reintentar_sin_email.py lo va a volver a probar solo).
                score = calcular_lead_score({"matricula_agente": "", "es_lead": True, "email": ""})
                _guardar_lead(conn, acta, info, score)
                leads_nuevos += 1
                print(f"  acta {acta}: LEAD nuevo, sin email por ahora ({info.get('motivo_sin_email')})")
            elif info["es_lead"] is False and info.get("caracter"):
                # Tiene agente/apoderado (17/12/2026): se guarda igual en Leads, como «con agente», sin seguimiento.
                try:
                    _guardar_con_apoderado(conn, acta, info)
                    print(f"  acta {acta}: con agente ({info.get('caracter')}, matrícula {info.get('matricula_agente_inpi') or 's/d'}): guardada en Leads")
                except Exception as e:
                    conn.rollback()
                    print(f"  acta {acta}: con agente, no se pudo guardar en Leads ({type(e).__name__}: {e})")
            else:
                # No se pudo confirmar (WAF puntual en GESTION DEL TRAMITE): no se guarda a medias.
                print(f"  acta {acta}: no es lead (caracter={info.get('caracter') or 'sin confirmar'})")
            return leads_nuevos, leads_con_email
        while probadas < args.tope:
            if args.max_minutes and (time.time() - inicio_corrida) / 60 >= args.max_minutes:
                print(f"Se llegó al tope de {args.max_minutes:g} minutos: se sigue desde el puntero en la próxima corrida.")
                break
            if monitor_bloqueo.debe_cortar():
                print("Se corta la corrida por bloqueos seguidos de INPI.")
                break
            numero += 1
            probadas += 1
            acta = str(numero)

            existe, _texto = existe_expediente(s, acta)
            if existe is None:
                # Un bloqueo suelto es normal: esperar y reintentar una vez.
                # la espera progresiva (5/10/20 s...) ya la hace monitor_bloqueo
                print(f"  acta {acta}: INPI no respondió bien (bloqueo o página de error), reintento una vez")
                existe, _texto = existe_expediente(s, acta)
            if existe is None:
                # WAF bloqueó la consulta -- no sabemos si existe, cortamos
                # esta corrida entera para no seguir "avanzando" el puntero
                # sobre números que en realidad no se llegaron a revisar.
                bloqueado_seguido += 1
                bloqueos += 1
                print(f"  acta {acta}: INPI sigue sin responder bien (bloqueo o página de error), frenando esta corrida")
                break

            if not existe:
                consecutivos_sin_existir += 1
                huecos.append(acta)
                if consecutivos_sin_existir >= args.consecutivos_para_frenar:
                    print(f"  acta {acta}: no existe todavía ({consecutivos_sin_existir} seguidas) -- frenando")
                    break
                time.sleep(args.delay)
                continue

            consecutivos_sin_existir = 0
            ultimo_confirmado = numero  # único lugar donde el puntero avanza
            encontradas += 1
            # Se guarda en cada acta encontrada (no solo al final): si la
            # corrida se corta a mitad, la próxima sigue desde acá.
            _guardar_puntero(conn, ultimo_confirmado)
            leads_nuevos, leads_con_email = _procesar(acta, _texto, leads_nuevos, leads_con_email)

            # Huecos: números anteriores que INPI dio por «no encontrados» pero quedaron entre actas que
            # existen. Con INPI saturado (07/11/2026) respondía «Marca no encontrada» para actas reales:
            # se vuelven a pedir una vez antes de seguir.
            for hueco in huecos:
                time.sleep(args.delay)
                existe_h, texto_h = existe_expediente(s, hueco)
                if existe_h:
                    encontradas += 1
                    recuperadas += 1
                    print(f"  acta {hueco}: estaba como no encontrada y sí existe (INPI la había dado mal)")
                    leads_nuevos, leads_con_email = _procesar(hueco, texto_h, leads_nuevos, leads_con_email)
                elif existe_h is None:
                    print(f"  acta {hueco}: sigue sin poder confirmarse (queda para el boletín)")
            huecos = []
            time.sleep(args.delay)

        _guardar_puntero(conn, ultimo_confirmado)
        resumen = (
            f"Probadas: {probadas}. Actas nuevas encontradas: {encontradas}. "
            f"Leads nuevos guardados: {leads_nuevos}. Puntero quedó en acta {ultimo_confirmado}. "
            f"Recuperadas de huecos: {recuperadas}."
        )
        print(f"::notice::{resumen}")
        print(f"\n{resumen}")
        registrar("escanear_actas.yml", {
            "actas_probadas": probadas, "actas_nuevas": encontradas,
            "leads_nuevos": leads_nuevos, "leads_con_email": leads_con_email,
            "con_agente": encontradas - leads_nuevos, "bloqueos": bloqueos,
            "ultima_acta": str(ultimo_confirmado),
        }, conn)
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        linea = f"{type(e).__name__}: {e}".replace("\n", " ")
        print(f"::error::escanear_actas_nuevas falló: {linea}")
        traceback.print_exc()
        sys.exit(1)
