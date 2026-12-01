"""Pruebas de Procesos y plantillas (panel/plantillas_core.py)."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "panel"))
import plantillas_core as pc  # noqa: E402


class Carga(unittest.TestCase):
    def test_las_14_de_notion(self):
        self.assertEqual(len(pc.PLANTILLAS_INICIALES), 14)
        claves = [p["clave"] for p in pc.PLANTILLAS_INICIALES]
        self.assertEqual(len(claves), len(set(claves)))
        por = {}
        for p in pc.PLANTILLAS_INICIALES:
            por[p["servicio"]] = por.get(p["servicio"], 0) + 1
            self.assertIn(p["servicio"], pc.SERVICIOS_PLANTILLA)
            self.assertIn(p["canal"], pc.CANALES)
            self.assertTrue(p["cuerpo"].strip())
            self.assertNotIn("\\[", p["cuerpo"])          # sin los escapes de Notion
        self.assertEqual(por, {"registro": 10, "oposicion": 3, "vista": 1})

    def test_datos_a_completar(self):
        datos = set()
        for p in pc.PLANTILLAS_INICIALES:
            datos |= set(re.findall(r"\[([^\[\]\n]{1,40})\]", (p["asunto"] or "") + p["cuerpo"]))
        self.assertTrue({"nombre", "marca", "clase", "acta", "tipo"} <= datos)

    def test_carga_solo_con_la_tabla_vacia(self):
        class Cur:
            def __init__(s, n): s.n, s.sql, s.cargas, s.ultimo = n, [], {}, None
            def execute(s, sql, val=None):
                s.sql.append(sql)
                if "INSERT INTO plantillas_cargas" in sql:
                    s.ultimo = None if val[0] in s.cargas else (val[0],)
                    s.cargas.setdefault(val[0], val[1])
                elif "UPDATE plantillas_cargas" in sql:
                    version, clave = val[0], val[1]
                    s.ultimo = (clave,) if s.cargas.get(clave, 99) < version else None
                    if s.ultimo:
                        s.cargas[clave] = version
                elif "COUNT(*)" in sql:
                    s.ultimo = (s.n,)
            def fetchone(s): return s.ultimo
        agregadas = len(pc.PLANTILLAS_AGREGADAS)
        cur = Cur(0)
        self.assertEqual(pc.crear_tablas(cur), 14 + agregadas)
        self.assertEqual(sum(1 for x in cur.sql if x.strip().startswith("INSERT INTO plantillas ")), 14 + agregadas)
        # con plantillas cargadas: solo las agregadas que nunca se cargaron, y una sola vez
        cur = Cur(3)
        self.assertEqual(pc.crear_tablas(cur), agregadas)
        cur.sql.clear()
        self.assertEqual(pc.crear_tablas(cur), 0)
        self.assertFalse([x for x in cur.sql if x.strip().startswith("INSERT INTO plantillas ")])

    def test_agregadas(self):
        claves = [p["clave"] for p in pc.PLANTILLAS_INICIALES + pc.PLANTILLAS_AGREGADAS]
        self.assertEqual(len(claves), len(set(claves)))
        opo = next(p for p in pc.PLANTILLAS_AGREGADAS if p["clave"] == "panel:opo-informe-avanzado")
        self.assertEqual((opo["servicio"], opo["para_etapa"]), ("oposicion", 0))
        self.assertIn("[nombre]", opo["cuerpo"])
        self.assertIn("[marca]", opo["cuerpo"])
        self.assertEqual(opo["asunto"], "Oposición a [marca] – Informe avanzado y opciones de gestión")
        self.assertIn("[la oposición recibida / las oposiciones recibidas]", opo["cuerpo"])

    def test_version_nueva_actualiza_una_vez(self):
        class Cur:
            def __init__(s): s.sql, s.ultimo = [], None
            def execute(s, sql, val=None):
                s.sql.append(sql)
                if "INSERT INTO plantillas_cargas" in sql:
                    s.ultimo = None                      # ya estaba cargada (versión 1)
                elif "UPDATE plantillas_cargas" in sql:
                    s.ultimo = (val[1],) if not getattr(s, "hecho", False) else None
                    s.hecho = True
                elif "COUNT(*)" in sql:
                    s.ultimo = (20,)
            def fetchone(s): return s.ultimo
        cur = Cur()
        self.assertEqual(pc.crear_tablas(cur), 1)
        self.assertTrue([x for x in cur.sql if x.strip().startswith("UPDATE plantillas SET")])
        self.assertEqual(pc.crear_tablas(cur), 0)

if __name__ == "__main__":
    unittest.main()
