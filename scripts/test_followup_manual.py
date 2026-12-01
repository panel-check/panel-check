"""
Follow-ups creados a mano desde un informe (30/11/2026).
    cd scripts && python3 -m unittest test_followup_manual -v
"""

import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "panel"))
import trabajos_core as tc  # noqa: E402

HOY = dt.date(2026, 11, 30)   # lunes


class Manuales(unittest.TestCase):
    def fila(self, **k):
        base = {"id": 7, "fecha": HOY, "quien": "MALARET, LUCAS", "marca": "FOHN", "lead_clave": "c1",
                "cliente_id": None, "informe_id": 59, "nota": "Le pasé la propuesta"}
        return {**base, **k}

    def test_llamada_de_hoy_espera_tres_dias(self):
        t = tc.tarjetas_followup_manuales([self.fila()], HOY)[0]
        self.assertEqual(t["id"], "m7")
        self.assertEqual(t["estado"], "espera")
        self.assertEqual(t["fecha_followup"], "2026-12-03")
        self.assertEqual(t["clave"], "c1")
        self.assertEqual(t["marcas"], ["FOHN"])

    def test_fin_de_semana_y_estados(self):
        jue = tc.tarjetas_followup_manuales([self.fila(fecha=dt.date(2026, 11, 26))], HOY)[0]
        self.assertEqual(jue["fecha_followup"], "2026-11-30")   # domingo → lunes
        self.assertEqual(jue["estado"], "hoy")
        vieja = tc.tarjetas_followup_manuales([self.fila(fecha=dt.date(2026, 11, 20))], HOY)[0]
        self.assertEqual(vieja["estado"], "atrasado")

    def test_cliente_tiene_prioridad_y_orden(self):
        t = tc.tarjetas_followup_manuales([self.fila(cliente_id=3)], HOY)[0]
        self.assertIsNone(t["clave"])
        orden = tc.ordenar_followups(tc.tarjetas_followup_manuales(
            [self.fila(id=1), self.fila(id=2, fecha=dt.date(2026, 11, 20))], HOY))
        self.assertEqual([x["id"] for x in orden], ["m2", "m1"])


if __name__ == "__main__":
    unittest.main()


class Posponer(unittest.TestCase):
    def test_fecha_pospuesta(self):
        jue = dt.date(2026, 12, 3)
        self.assertEqual(tc.fecha_pospuesta(jue, HOY, 1), dt.date(2026, 12, 4))   # vie
        self.assertEqual(tc.fecha_pospuesta(jue, HOY, 2), dt.date(2026, 12, 7))   # sáb → lun
        self.assertEqual(tc.fecha_pospuesta(jue, HOY, 4), dt.date(2026, 12, 7))
        # un atrasado se corre desde hoy
        self.assertEqual(tc.fecha_pospuesta(dt.date(2026, 11, 20), HOY, 1), dt.date(2026, 12, 1))

    def test_manual_pospuesto(self):
        f = {"id": 3, "fecha": dt.date(2026, 11, 20), "pospuesto_a": dt.date(2026, 12, 2), "quien": "X",
             "marca": None, "lead_clave": "c", "cliente_id": None, "informe_id": None, "nota": None}
        t = tc.tarjetas_followup_manuales([f], HOY)[0]
        self.assertEqual(t["estado"], "espera")
        self.assertTrue(t["pospuesto"])
        self.assertEqual(t["fecha_followup"], "2026-12-02")

    def test_reunion_pospuesta(self):
        import zoneinfo
        ahora = dt.datetime(2026, 11, 30, 12, 0, tzinfo=zoneinfo.ZoneInfo("America/Argentina/Buenos_Aires"))
        ev = {"id": 9, "tipo": "evento", "fecha": "2026-11-24", "hora": "10:00", "hora_fin": "10:30", "vinculos": []}
        t = tc.tarjetas_followup([ev], set(), ahora)[0]
        self.assertEqual(t["estado"], "atrasado")
        t = tc.tarjetas_followup([ev], set(), ahora, {9: dt.date(2026, 12, 1)})[0]
        self.assertEqual((t["estado"], t["pospuesto"]), ("espera", True))
