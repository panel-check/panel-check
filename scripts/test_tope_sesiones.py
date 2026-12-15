"""Tope de sesiones por usuario (auth.limitar_sesiones / auth.crear_sesion).

Prueba con un cursor falso que guarda las sesiones en memoria.
"""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "panel"))
import auth  # noqa: E402


class CursorFalso:
    """Entiende solo los SQL de limitar_sesiones / crear_sesion."""

    def __init__(self):
        self.filas = []  # dicts: token_hash, usuario, orden (más alto = más reciente), vencida
        self.rowcount = 0
        self.reloj = 0

    def execute(self, sql, params=()):
        sql = " ".join(sql.split())
        if sql.startswith("INSERT INTO sesiones_panel"):
            self.reloj += 1
            self.filas.append({"token_hash": params[0], "usuario": params[1], "orden": self.reloj, "vencida": False})
            self.rowcount = 1
        elif "expira_en < now()" in sql:
            antes = len(self.filas)
            self.filas = [f for f in self.filas if not (f["usuario"] == params[0] and f["vencida"])]
            self.rowcount = antes - len(self.filas)
        elif "OFFSET" in sql:
            usuario, conservar, offset = params
            otras = sorted([f for f in self.filas if f["usuario"] == usuario and f["token_hash"] != conservar],
                           key=lambda f: -f["orden"])
            borrar = {f["token_hash"] for f in otras[offset:]}
            self.filas = [f for f in self.filas if f["token_hash"] not in borrar]
            self.rowcount = len(borrar)
        else:
            raise AssertionError(f"SQL inesperado: {sql}")


def request_falso():
    return SimpleNamespace(headers={"user-agent": "test"}, client=SimpleNamespace(host="1.2.3.4"))


class TestTopeSesiones(unittest.TestCase):
    def test_el_tope_es_3(self):
        self.assertEqual(auth.MAX_SESIONES_POR_USUARIO, 3)

    def test_tres_sesiones_conviven(self):
        cur = CursorFalso()
        for _ in range(3):
            auth.crear_sesion(cur, "pame", True, request_falso())
        self.assertEqual(len(cur.filas), 3)

    def test_la_cuarta_cierra_la_usada_hace_mas_tiempo(self):
        cur = CursorFalso()
        for _ in range(3):
            auth.crear_sesion(cur, "pame", True, request_falso())
        mas_vieja = min(cur.filas, key=lambda f: f["orden"])["token_hash"]
        token, _ = auth.crear_sesion(cur, "pame", False, request_falso())
        hashes = {f["token_hash"] for f in cur.filas}
        self.assertEqual(len(hashes), 3)
        self.assertNotIn(mas_vieja, hashes)
        self.assertIn(auth._hash_token(token), hashes)

    def test_no_toca_a_otros_usuarios(self):
        cur = CursorFalso()
        for _ in range(3):
            auth.crear_sesion(cur, "otro", True, request_falso())
        for _ in range(5):
            auth.crear_sesion(cur, "pame", True, request_falso())
        self.assertEqual(sum(f["usuario"] == "otro" for f in cur.filas), 3)
        self.assertEqual(sum(f["usuario"] == "pame" for f in cur.filas), 3)

    def test_las_vencidas_no_cuentan(self):
        cur = CursorFalso()
        for _ in range(3):
            auth.crear_sesion(cur, "pame", True, request_falso())
        cur.filas[0]["vencida"] = True
        cerradas = auth.limitar_sesiones(cur, "pame", cur.filas[-1]["token_hash"])
        self.assertEqual(cerradas, 1)
        self.assertEqual(len(cur.filas), 2)


if __name__ == "__main__":
    unittest.main()
