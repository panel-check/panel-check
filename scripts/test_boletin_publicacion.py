"""
Número de boletín de la publicación y aviso en la campanita (30/11/2026, TIMBEROS).
    cd scripts && python3 -m unittest test_boletin_publicacion -v
"""

import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "panel"))
import cartera  # noqa: E402
import notificaciones_inpi as ni  # noqa: E402

GRILLA = ["2026-10-01|Presentacion|", "2026-11-25|Hoja Publicacion|11156", "2026-11-26|Recibo de Ingreso|x"]
CUANDO = dt.datetime(2026, 11, 26, 9, 0)


class Boletin(unittest.TestCase):
    def test_de_la_grilla(self):
        self.assertEqual(cartera.boletin_publicacion(GRILLA), "11156")
        self.assertIsNone(cartera.boletin_publicacion(GRILLA[:1]))
        self.assertIsNone(cartera.boletin_publicacion(None))


class Campanita(unittest.TestCase):
    def test_novedad_publicacion(self):
        c = ni.clasificar_movimiento({"id": 1, "acta": "4800000", "tipo": "publicacion", "detectado_en": CUANDO,
                                      "texto": "Se publicó en el boletín N° 11156 el 25/11/2026. Los terceros "
                                               "pueden oponerse hasta el 25/12/2026"})
        self.assertEqual(c["tipo"], "Publicada en el boletín N° 11156")
        self.assertEqual(c["icono"], "📰")

    def test_movimiento_hoja_publicacion_y_sin_repetir(self):
        filas = [
            {"id": 1, "acta": "4800000", "tipo": "movimiento", "detectado_en": CUANDO,
             "texto": "Nuevo movimiento en el expediente: 25/11/2026 · Hoja Publicacion — 11156"},
            {"id": 2, "acta": "4800000", "tipo": "publicacion", "detectado_en": CUANDO,
             "texto": "Se publicó en el boletín el 25/11/2026. Los terceros pueden oponerse hasta el 25/12/2026"},
        ]
        salida = ni.filtrar_movimientos(filas)
        self.assertEqual(len(salida), 1)
        self.assertEqual(salida[0]["tipo"], "Publicada en el boletín N° 11156")


if __name__ == "__main__":
    unittest.main()
