"""
Rutas del Mapa de agentes (pantalla /agentes, ver agentes_inpi.py). Todas con login.

  GET  /api/agentes                  listado con filtros: q (nombre, mail, teléfono, domicilio, localidad, número o
                                     matrícula, sin tildes ni mayúsculas), matricula (exacta por dígitos: «2033»,
                                     «A-2033»), provincia (id), localidad, bajas (incluir los que ya no figuran),
                                     orden (nombre | numero | provincia | localidad), limit / offset.
                                     Trae también la cantidad por provincia (para los chips) y la última actualización.
  GET  /api/agentes/csv              lo mismo, todo, en CSV (Excel abre bien el ; y el UTF-8 con BOM).
  GET  /api/agentes/{numero}         la ficha + cuántas solicitudes del panel presentó (marcas.matricula_agente) y
                                     cuántas marcas de clientes figuran con ese agente (cartera_marcas).
  POST /api/agentes/actualizar       baja ya el padrón de INPI (en segundo plano; tarda ~30 s).
"""

import csv
import io
import threading

import psycopg2.extras
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

import agentes_inpi as ag

ORDENES = {
    "nombre": "nombre, numero_agente",
    "numero": "numero_agente",
    "provincia": "provincia, localidad, nombre",
    "localidad": "localidad, nombre",
}

# Mismo criterio que agentes_inpi.comparable, pero en SQL (sin tildes, mayúsculas, solo letras/números/@/.).
def _sql_comparable(col: str) -> str:
    return ("regexp_replace(upper(translate(" + col + ", 'áéíóúüñÁÉÍÓÚÜÑàèìòùÀÈÌÒÙ', 'aeiouunAEIOUUNaeiouAEIOU')), "
            "'[^A-Z0-9@. ]', ' ', 'g')")


TEXTO_SQL = _sql_comparable("concat_ws(' ', nombre, correo, telefono, domicilio, localidad, provincia, matricula, "
                            "numero_agente::text)")


def condiciones(q: str = "", matricula: str = "", provincia=None, localidad: str = "", bajas: bool = False):
    """(where_sql, params) para el listado. Sin provincia: todas."""
    where, params = [], []
    if not bajas:
        where.append("vigente")
    if provincia not in (None, ""):
        where.append("provincia_id = %s")
        params.append(int(provincia))
    if localidad:
        where.append(_sql_comparable("localidad") + " = %s")
        params.append(ag.comparable(localidad))
    m = ag.digitos(matricula)
    if matricula and not m:
        raise HTTPException(status_code=400, detail="La matrícula tiene que tener números (por ejemplo 2033 o A-2033).")
    if m:
        where.append("(numero_agente = %s OR regexp_replace(matricula, '\\D', '', 'g') = %s)")
        params += [int(m), m]
    for palabra in ag.comparable(q).split():
        if palabra.isdigit():
            # Un número suelto: número de agente / matrícula exactos, o que esté en el teléfono o el domicilio.
            where.append("(numero_agente::text = %s OR regexp_replace(matricula, '\\D', '', 'g') = %s OR "
                         + TEXTO_SQL + " LIKE %s)")
            params += [palabra, palabra, f"%{palabra}%"]
        else:
            where.append(TEXTO_SQL + " LIKE %s")
            params.append(f"%{palabra}%")
    return (" WHERE " + " AND ".join(where)) if where else "", params


COLUMNAS = ("numero_agente, matricula, nombre, correo, telefono, domicilio, localidad, provincia_id, provincia, "
            "vigente, alta_en, actualizado_en, cambiado_en, baja_en")


def _json(f: dict) -> dict:
    d = dict(f)
    for k in ("alta_en", "actualizado_en", "cambiado_en", "baja_en", "inicio", "fin"):
        if d.get(k) is not None:
            d[k] = d[k].isoformat()
    return d


def crear_router(verificar_login, conexion) -> APIRouter:
    router = APIRouter()

    def _cursor(conn):
        return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    @router.get("/api/agentes")
    def listar(q: str = "", matricula: str = "", provincia: str = "", localidad: str = "", bajas: bool = False,
               orden: str = "nombre", limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
               _: str = Depends(verificar_login)):
        where, params = condiciones(q, matricula, provincia or None, localidad, bajas)
        with conexion() as conn:
            ag.asegurar_tablas(conn)
            with _cursor(conn) as cur:
                cur.execute(f"SELECT count(*) AS n FROM agentes_inpi{where}", params)
                total = cur.fetchone()["n"]
                cur.execute(f"SELECT {COLUMNAS} FROM agentes_inpi{where} ORDER BY {ORDENES.get(orden, ORDENES['nombre'])} "
                            "LIMIT %s OFFSET %s", params + [limit, offset])
                filas = [_json(f) for f in cur.fetchall()]
                # Chips de provincia: cuántos hay en cada una con los demás filtros (sin el de provincia).
                w2, p2 = condiciones(q, matricula, None, localidad, bajas)
                cur.execute(f"SELECT provincia_id, provincia, count(*) AS cantidad FROM agentes_inpi{w2} "
                            "GROUP BY provincia_id, provincia ORDER BY count(*) DESC, provincia", p2)
                por_provincia = cur.fetchall()
                cur.execute("SELECT count(*) FILTER (WHERE vigente) AS vigentes, count(*) FILTER (WHERE NOT vigente) AS bajas "
                            "FROM agentes_inpi")
                totales = cur.fetchone()
                cur.execute("SELECT inicio, fin, origen, ok, total, altas, bajas, cambios, error FROM agentes_inpi_sync "
                            "ORDER BY inicio DESC LIMIT 1")
                ultima = cur.fetchone()
                cur.execute("SELECT max(fin) AS fin FROM agentes_inpi_sync WHERE ok")
                ultima_ok = cur.fetchone()["fin"]
        return {"filas": filas, "total": total, "por_provincia": por_provincia, "totales": totales,
                "ultima": _json(ultima) if ultima else None, "ultima_ok": ultima_ok.isoformat() if ultima_ok else None,
                "en_curso": ag.en_curso()}

    @router.get("/api/agentes/csv")
    def exportar(q: str = "", matricula: str = "", provincia: str = "", localidad: str = "", bajas: bool = False,
                 orden: str = "nombre", _: str = Depends(verificar_login)):
        where, params = condiciones(q, matricula, provincia or None, localidad, bajas)
        with conexion() as conn:
            ag.asegurar_tablas(conn)
            with _cursor(conn) as cur:
                cur.execute(f"SELECT {COLUMNAS} FROM agentes_inpi{where} ORDER BY {ORDENES.get(orden, ORDENES['nombre'])}",
                            params)
                filas = cur.fetchall()
        out = io.StringIO()
        w = csv.writer(out, delimiter=";")
        w.writerow(["Número de agente", "Matrícula", "Nombre", "Correo electrónico", "Teléfono", "Domicilio",
                    "Localidad", "Provincia", "Vigente"])
        for f in filas:
            w.writerow([f["numero_agente"], f["matricula"], f["nombre"], f["correo"], f["telefono"], f["domicilio"],
                        f["localidad"], f["provincia"], "Sí" if f["vigente"] else "No (ya no figura en INPI)"])
        return Response(content="﻿" + out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="agentes-inpi.csv"'})

    @router.get("/api/agentes/{numero}")
    def ficha(numero: int, _: str = Depends(verificar_login)):
        with conexion() as conn:
            ag.asegurar_tablas(conn)
            with _cursor(conn) as cur:
                cur.execute(f"SELECT {COLUMNAS} FROM agentes_inpi WHERE numero_agente = %s", (numero,))
                f = cur.fetchone()
                if not f:
                    raise HTTPException(status_code=404, detail="No hay un agente con ese número.")
                d = _json(f)
                n = str(numero)
                try:
                    cur.execute("SELECT count(*) AS n, max(fecha_presentacion) AS ultima FROM marcas "
                                "WHERE regexp_replace(COALESCE(matricula_agente, ''), '\\D', '', 'g') = %s", (n,))
                    r = cur.fetchone()
                    d["solicitudes_panel"] = r["n"]
                    d["ultima_solicitud"] = r["ultima"].isoformat() if r["ultima"] else None
                    cur.execute("SELECT count(*) AS n FROM cartera_marcas "
                                "WHERE regexp_replace(COALESCE(matricula_agente, ''), '\\D', '', 'g') = %s", (n,))
                    d["marcas_clientes"] = cur.fetchone()["n"]
                except Exception as e:  # noqa: BLE001 — el cruce no frena la ficha
                    conn.rollback()
                    print(f"[agentes] no se pudo cruzar el agente {numero} con el panel: {e}")
        return d

    @router.post("/api/agentes/actualizar")
    def actualizar(_: str = Depends(verificar_login)):
        if ag.en_curso():
            return {"lanzado": False, "en_curso": True}
        threading.Thread(target=ag.sincronizar, args=(conexion, "manual"), name="agentes-inpi-manual",
                         daemon=True).start()
        return {"lanzado": True, "en_curso": True}

    return router
