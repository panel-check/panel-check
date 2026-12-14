"""Pruebas de los informes avanzados de oposición y de vista (panel/informes_avanzado.py): validación,
resumen para las listas, Word y cómo se agrupan en Más → Informes.
Correr: python3 -m unittest scripts/test_informes_avanzado.py"""

import copy
import datetime as dt
import io
import json
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "..", "panel"))

import informes_avanzado as iav  # noqa: E402

with open(os.path.join(AQUI, "..", "references", "informe_oposicion_avanzado_CAFE_SALVA.json"), encoding="utf-8") as fh:
    CAFE = json.load(fh)


class TestAvanzado(unittest.TestCase):
    def test_cafe_salva(self):
        d = iav.normalizar(copy.deepcopy(CAFE))
        self.assertEqual(iav.tipo_de(d), "oposicion_avanzado")
        self.assertEqual(iav.marca(d), "CAFE SALVA")
        r = iav.resumen(d)
        self.assertEqual(r["chances"], "bajas")
        self.assertEqual(r["vencimiento"], "2027-02-25")
        self.assertEqual(r["actas"], ["4801567"])
        self.assertEqual(r["secciones"], 10)
        self.assertEqual(r["pendientes"], 0)

    def test_word(self):
        from docx import Document
        d = iav.normalizar(copy.deepcopy(CAFE))
        d["secciones"][0]["bloques"].append("Logo: [completar logo]")
        doc = Document(io.BytesIO(iav.generar_docx(d, "oposicion_avanzado")))
        textos = [p.text for p in doc.paragraphs]
        self.assertEqual(textos[0], "INFORME DE OPOSICIÓN MARCARIA")
        self.assertIn("1.  DATOS GENERALES", textos)
        self.assertIn("Solicitud de marca: CAFE SALVA", textos)
        self.assertEqual(len(doc.tables), 2)
        self.assertEqual(doc.tables[0].cell(0, 0).text, "Acta")
        self.assertFalse(any("**" in t for t in textos))  # la negrita no deja asteriscos
        self.assertFalse(any("Ejemplo armado" in t for t in textos))  # las notas para Pame no van al Word
        resaltado = [r for p in doc.paragraphs for r in p.runs if r.font.highlight_color]
        self.assertEqual([r.text for r in resaltado], ["[completar logo]"])
        self.assertTrue(doc.sections[0].header.paragraphs or doc.sections[0].header.tables)  # encabezado de la plantilla

    def test_vista_y_tabla_como_lista(self):
        d = {"tipo": "informe_vista_avanzado", "marca": "MATEACIDO",
             "resumen_panel": {"chances": "Medias", "articulos": "art. 2 inc. a Ley 22.362", "vencimiento": "2027-01-10"},
             "secciones": [{"titulo": "1. Datos generales", "parrafos": ["x", {"tabla": [["A", "B"], ["1", "2"]]}]}]}
        d = iav.normalizar(d)
        self.assertEqual(iav.tipo_de(d), "vista_avanzado")
        self.assertEqual(d["secciones"][0]["bloques"][1]["tabla"]["columnas"], ["A", "B"])
        r = iav.resumen(d)
        self.assertEqual((r["chances"], r["articulos"], r["vencimiento"]), ("medias", ["art. 2 inc. a Ley 22.362"], "2027-01-10"))
        from docx import Document
        doc = Document(io.BytesIO(iav.generar_docx(d, "vista_avanzado")))
        self.assertEqual(doc.paragraphs[0].text, "INFORME DE VISTA MARCARIA")
        self.assertEqual(doc.paragraphs[1].text, "1.  DATOS GENERALES")  # no repite el número que traía

    def test_errores(self):
        casos = [
            ({"tipo": "informe_oposicion_ia"}, "No es un informe avanzado"),
            ({"tipo": "informe_oposicion_avanzado", "secciones": [{"titulo": "A"}]}, "marca"),
            ({"tipo": "informe_oposicion_avanzado", "marca": "X"}, "secciones"),
            ({"tipo": "informe_oposicion_avanzado", "marca": "X", "secciones": [{"bloques": []}]}, "titulo"),
            ({"tipo": "informe_oposicion_avanzado", "marca": "X", "secciones": [{"titulo": "A", "bloques": [{"raro": 1}]}]}, "no reconocido"),
            ({"tipo": "informe_oposicion_avanzado", "marca": "X", "secciones": [{"titulo": "A", "bloques": [
                {"tabla": {"columnas": ["a", "b"], "filas": [["1"]]}}]}]}, "2 celdas"),
            ({"tipo": "informe_oposicion_avanzado", "marca": "X", "resumen_panel": {"chances": "regulares"},
              "secciones": [{"titulo": "A", "bloques": []}]}, "chances"),
        ]
        for d, msj in casos:
            with self.assertRaises(iav.AvanzadoInvalido) as e:
                iav.normalizar(d)
            self.assertIn(msj, str(e.exception))


class TestAgrupar(unittest.TestCase):
    def test_avanzado_va_con_su_familia(self):
        try:
            import informes_api as api
        except ImportError as e:  # sin fastapi/psycopg2 en la máquina
            self.skipTest(str(e))
        ahora = dt.datetime(2026, 12, 14, 12, 0)
        opo_ia = {"tipo": "informe_oposicion_ia", "resumen_express": {"chances": "bajas"}, "marca_cliente": {"denominacion": "CAFE SALVA"},
                  "oposiciones": [{"oponente": "SANCHEZ"}]}
        filas = [
            {"id": 2, "tipo": "oposicion_avanzado", "marca": "CAFE SALVA", "datos": iav.normalizar(copy.deepcopy(CAFE)), "generado_en": ahora, "cliente_id": 7},
            {"id": 1, "tipo": "oposicion", "marca": "Cafe Salva", "datos": opo_ia, "generado_en": ahora - dt.timedelta(days=14), "cliente_id": 7},
        ]
        g = api.agrupar_informes(filas)
        self.assertEqual(len(g), 1)
        self.assertEqual(g[0]["familia"], "oposicion")
        self.assertEqual([i["id"] for i in g[0]["oposicion_avanzado"]], [2])
        self.assertEqual([i["id"] for i in g[0]["oposicion"]], [1])
        self.assertEqual(len(api.agrupar_informes(filas, falta="oposiciones")), 1)
        self.assertEqual(len(api.agrupar_informes(filas, q="sanchez")), 1)
        self.assertEqual(api.tipo_de_json(CAFE), "oposicion_avanzado")


if __name__ == "__main__":
    unittest.main()
