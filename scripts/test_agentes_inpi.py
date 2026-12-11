"""
Pruebas del Mapa de agentes (panel/agentes_inpi.py y agentes_inpi_api.py) sin pedirle nada a INPI ni a la base:
las respuestas de /InfoPortal/ListarAgentesPorProvincia se simulan con el formato real (visto el 11/12/2026).

    cd scripts && python3 -m unittest test_agentes_inpi
"""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "panel"))

try:
    import agentes_inpi as ag  # noqa: E402
    import agentes_inpi_api as api  # noqa: E402
except ImportError as e:   # faltan dependencias del panel (fastapi, psycopg2, bs4)
    ag = api = None
    _MOTIVO = str(e)

FILA = {"numeroAgente": 2033, "matricula": "A-2033", "nombre": "PEREZ  JUAN CARLOS",
        "correoElectronico": "JPEREZ@EJEMPLO.COM.AR ", "telefono": "011 4444-5555", "domicilioReal": "AV. CORRIENTES 1234",
        "localidad": "CAPITAL FEDERAL"}


class _Resp:
    def __init__(self, datos, status=200):
        self._datos, self.status_code = datos, status
        self.text = "[]" if isinstance(datos, list) else str(datos)

    def json(self):
        if isinstance(self._datos, Exception):
            raise self._datos
        return self._datos


class _Sesion:
    def __init__(self, por_prov, falla=None):
        self.headers, self.por_prov, self.falla, self.pedidos = {}, por_prov, falla, []

    def get(self, url, params=None, **_):
        if params is None:
            return _Resp("<html>")
        pid = params["id_provincia"]
        self.pedidos.append(pid)
        if pid == self.falla:
            return _Resp("Web Page Blocked! Attack ID: 1", 200)
        return _Resp(self.por_prov.get(pid, []))


@unittest.skipIf(ag is None, "faltan dependencias del panel")
class TestAgentes(unittest.TestCase):
    def test_normalizar(self):
        n = ag.normalizar(FILA, 1)
        self.assertEqual(n["numero_agente"], 2033)
        self.assertEqual(n["matricula"], "A-2033")
        self.assertEqual(n["nombre"], "PEREZ JUAN CARLOS")
        self.assertEqual(n["correo"], "jperez@ejemplo.com.ar")
        self.assertEqual(n["provincia"], "Ciudad Autónoma de Buenos Aires")
        self.assertIsNone(ag.normalizar({**FILA, "numeroAgente": 0}, 1))   # el portal también lo saltea
        self.assertEqual(ag.normalizar({**FILA, "matricula": ""}, 5)["matricula"], "2033")

    def test_descargar_todas_las_provincias(self):
        s = _Sesion({1: [FILA, {**FILA, "numeroAgente": 0}], 24: [{**FILA, "numeroAgente": 7, "matricula": "7"}]})
        filas = ag.descargar(pausa=0, sesion=s)
        self.assertEqual(sorted(f["numero_agente"] for f in filas), [7, 2033])
        self.assertEqual(sorted(s.pedidos), sorted(ag.PROVINCIAS))

    def test_descargar_si_falla_una_provincia_no_devuelve_nada(self):
        s = _Sesion({1: [FILA]}, falla=20)
        with self.assertRaises(ag.AgentesError):
            ag.descargar(pausa=0, sesion=s)

    def test_toca_actualizar(self):
        noche = datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)      # 00:00 ART
        dia = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)       # 12:00 ART
        self.assertTrue(ag.toca_actualizar(None, 0, dia))             # vacía: ya
        self.assertFalse(ag.toca_actualizar(dia - timedelta(days=8), 2550, dia))   # de día no
        self.assertTrue(ag.toca_actualizar(noche - timedelta(days=7), 2550, noche))
        self.assertFalse(ag.toca_actualizar(noche - timedelta(days=2), 2550, noche))

    def test_comparable(self):
        self.assertEqual(ag.comparable("José  Pérez, Ñandú"), "JOSE PEREZ NANDU")
        self.assertEqual(ag.digitos("A-2033"), "2033")

    def test_condiciones_matricula_y_texto(self):
        w, p = api.condiciones(q="pérez córdoba", matricula="A-2033", provincia="5")
        self.assertIn("vigente", w)
        self.assertIn("provincia_id = %s", w)
        self.assertEqual(p[0], 5)
        self.assertEqual(p[1:3], [2033, "2033"])
        self.assertEqual(p[3:], ["%PEREZ%", "%CORDOBA%"])
        w, p = api.condiciones(bajas=True)
        self.assertEqual((w, p), ("", []))

    def test_condiciones_matricula_sin_numeros(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            api.condiciones(matricula="abc")


if __name__ == "__main__":
    unittest.main()
