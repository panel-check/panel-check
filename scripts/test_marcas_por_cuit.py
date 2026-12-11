"""
Sumar a la ficha del cliente las marcas de INPI con su CUIT (11/12/2026).
    cd scripts && python3 -m unittest test_marcas_por_cuit -v
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "panel"))
import cartera  # noqa: E402
import inpi_lead  # noqa: E402


class Cur:
    def __init__(self, db):
        self.db, self.ultimo = db, None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, val=None):
        self.db["sql"].append((sql, val))
        if sql.startswith("SELECT cuit FROM clientes"):
            self.ultimo = [{"cuit": self.db["cuit"]}]
        elif "FROM formularios_respuestas" in sql:
            self.ultimo = [{"cuit": self.db.get("cuit_form")}]
        elif "FROM cartera_marcas cm" in sql:
            self.ultimo = [{"acta": a, "cliente_id": c, "nombre": "OTRO"} for a, c in self.db["cartera"].items()]
        else:
            self.ultimo = []

    def fetchone(self):
        return self.ultimo[0] if self.ultimo else None

    def fetchall(self):
        return self.ultimo


class Conn:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self, **k):
        return Cur(self.db)

    def commit(self):
        pass


class SumarPorCuit(unittest.TestCase):
    def correr(self, db, filas):
        db.setdefault("sql", [])
        with mock.patch.object(inpi_lead, "consultar_titular_ws", return_value=filas) as ws, \
             mock.patch.object(cartera, "alta_marca_cartera") as alta:
            r = cartera.sumar_marcas_por_cuit(lambda: Conn(db), 48, completar=False)
        return r, ws, alta

    def test_suma_las_que_no_estan_y_avisa_las_de_otro(self):
        db = {"cuit": "20-12345678-9", "cartera": {"111": 7}}
        filas = [{"Acta": "4800001", "Denominacion": "CUENTA DIRECTA", "Clase": "36", "Tipo_Marca": "MIXTA"},
                 {"Acta": "4800001"}, {"Acta": "111", "Denominacion": "X"}]
        r, ws, alta = self.correr(db, filas)
        ws.assert_called_once_with(cuit="20123456789")
        self.assertEqual(r["sumadas"], ["4800001"])
        self.assertEqual(r["en_otro_cliente"][0]["acta"], "111")
        self.assertEqual(alta.call_count, 1)
        upd = [v for q, v in db["sql"] if q.strip().startswith("UPDATE cartera_marcas SET denominacion")]
        self.assertEqual(upd[0][:3], ("CUENTA DIRECTA", 36, "MIXTA"))

    def test_usa_el_cuit_del_formulario(self):
        db = {"cuit": None, "cuit_form": "20123456789", "cartera": {}}
        r, ws, _ = self.correr(db, [])
        ws.assert_called_once_with(cuit="20123456789")
        self.assertEqual(r["cuit"], "20123456789")

    def test_sin_cuit_no_busca(self):
        db = {"cuit": None, "cuit_form": None, "cartera": {}}
        r, ws, _ = self.correr(db, [])
        ws.assert_not_called()
        self.assertIsNone(r["cuit"])


if __name__ == "__main__":
    unittest.main()
