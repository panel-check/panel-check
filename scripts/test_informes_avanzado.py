"""Pruebas de los informes avanzados de oposición y de vista (panel/informes_avanzado.py): validación,
resumen para las listas, Word y cómo se agrupan en Más → Informes.
Correr: python3 -m unittest scripts/test_informes_avanzado.py"""

import base64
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

    def test_logo_en_el_word(self):
        from PIL import Image
        from docx import Document
        buf = io.BytesIO()
        Image.new("RGB", (120, 60), (200, 30, 30)).save(buf, "JPEG")
        uri = "data:image/jpg;base64," + base64.b64encode(buf.getvalue()).decode()  # el INPI lo manda como image/jpg
        d = copy.deepcopy(CAFE)
        d["secciones"][0]["bloques"].append({"dato": "Logo", "valor": "", "imagen": uri})
        d["secciones"][4]["bloques"].append({"imagen": uri, "pie": "Logo de SALMA (acta 4156369)", "ancho_cm": 3})
        d = iav.normalizar(d)
        doc = Document(io.BytesIO(iav.generar_docx(d, "oposicion_avanzado")))
        self.assertEqual(len(doc.inline_shapes), 2)
        self.assertIn("Logo de SALMA (acta 4156369)", [p.text for p in doc.paragraphs])
        self.assertEqual(iav.resumen(d)["pendientes"], 0)
        with self.assertRaises(iav.AvanzadoInvalido):
            iav.normalizar({"tipo": "informe_oposicion_avanzado", "marca": "X",
                            "secciones": [{"titulo": "A", "bloques": [{"imagen": "https://inpi/logo.png"}]}]})

    def test_sin_probabilidades(self):
        for frase in ["Las chances son bajas.", "Hay una probabilidad baja de éxito.", "Éxito estimado: 30 %.",
                      "Es probable que el INPI admita la oposición.", "Mayor costo, con un riesgo alto de resolución desfavorable."]:
            d = {"tipo": "informe_oposicion_avanzado", "marca": "X", "resumen_panel": {"chances": "bajas"},
                 "secciones": [{"titulo": "OPCIONES", "bloques": [{"vinietas": [frase]}]}]}
            with self.assertRaises(iav.AvanzadoInvalido, msg=frase) as e:
                iav.normalizar(d)
            self.assertIn("probabilidades", str(e.exception))
        ok = {"tipo": "informe_oposicion_avanzado", "marca": "X", "resumen_panel": {"chances": "bajas"},
              "notas_pame": ["Chances internas: bajas."],
              "secciones": [{"titulo": "ANÁLISIS", "bloques": [{"subtitulo": "Factores de riesgo"}, "Hay riesgo de confusión por la proximidad fonética."]}]}
        iav.normalizar(ok)  # el título «Factores de riesgo», el riesgo de confusión y las notas internas sí pueden ir

    def test_opciones_con_probabilidad(self):
        from docx import Document
        ops = {"opciones": [
            {"opcion": "A. Acuerdo de coexistencia", "consiste": "Convivir con logo distinto.", "ventajas": "Mantiene el nombre.",
             "consideraciones": "Requiere la conformidad del oponente.",
             "probabilidad": {"nivel": "Media", "porcentaje": "40 – 60%", "fundamento": "El cliente solo vende café al paso y la protección de CAFÉ SALMA cubre restauración y catering."}},
            {"opcion": "C. Cambiar la denominación", "consiste": "Nueva marca."}]}
        d = iav.normalizar({"tipo": "informe_oposicion_avanzado", "marca": "X", "secciones": [{"titulo": "OPCIONES", "bloques": [ops]}]})
        pr = d["secciones"][0]["bloques"][0]["opciones"][0]["probabilidad"]
        self.assertEqual((pr["nivel"], pr["porcentaje"]), ("media", "40-60 %"))
        doc = Document(io.BytesIO(iav.generar_docx(d, "oposicion_avanzado")))
        t = doc.tables[0]
        self.assertEqual(t.cell(0, 4).text, "Probabilidad")
        self.assertTrue(t.cell(1, 4).text.startswith("Media (40-60 %)"))
        self.assertEqual(t.cell(2, 4).text, "—")
        malos = [({"nivel": "regular", "porcentaje": "50 %", "fundamento": "x" * 30}, "nivel"),
                 ({"nivel": "alta", "porcentaje": "150 %", "fundamento": "x" * 30}, "porcentaje"),
                 ({"nivel": "alta", "porcentaje": "70 %", "fundamento": "porque sí"}, "fundamento")]
        for pr, msj in malos:
            o = copy.deepcopy(ops); o["opciones"][0]["probabilidad"] = pr
            with self.assertRaises(iav.AvanzadoInvalido) as e:
                iav.normalizar({"tipo": "informe_oposicion_avanzado", "marca": "X", "secciones": [{"titulo": "OPCIONES", "bloques": [o]}]})
            self.assertIn(msj, str(e.exception))
        # fuera de la probabilidad de una opción, sigue sin poder hablarse de probabilidades
        o = copy.deepcopy(ops); o["opciones"][0]["consideraciones"] = "Es probable que acepten."
        with self.assertRaises(iav.AvanzadoInvalido):
            iav.normalizar({"tipo": "informe_oposicion_avanzado", "marca": "X", "secciones": [{"titulo": "OPCIONES", "bloques": [o]}]})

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
