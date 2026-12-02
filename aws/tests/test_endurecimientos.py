"""Endurecimientos del hito 4: x-host-publico solo con el secreto de origen de CloudFront y escuela inválida en
/llms.txt y /agente/oferta.json → 400 (el Worker de TS responde 500)."""

import json
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito import api
from inscrito.almacen import TablaMemoria

SECRETO = "origen-secreto-de-pruebas-0123456789"
HOST_API = "abc123.execute-api.us-east-1.amazonaws.com"
PUBLICO = "d111111abcdef8.cloudfront.net"


def evento(ruta, enc, consulta=""):
    return {"rawPath": ruta, "rawQueryString": consulta, "requestContext": {"http": {"method": "GET"}},
            "headers": {"host": HOST_API, **enc}}


class PruebasHostPublico(unittest.TestCase):
    def setUp(self):
        self.app = api.App(TablaMemoria(), {"PAGOS_PROVEEDOR": "mock", "ORIGEN_SECRETO": SECRETO})

    def apartar_url(self, enc):
        r = self.app.manejar(evento("/agente/oferta.json", enc))
        return json.loads(r["body"])["endpoints"]["apartar"]

    def test_con_el_secreto_de_cloudfront_se_usa_x_host_publico(self):
        enc = {"x-host-publico": PUBLICO, api.ENCABEZADO_ORIGEN: SECRETO}
        self.assertEqual(self.apartar_url(enc), f"https://{PUBLICO}/api/agente/apartar")

    def test_sin_secreto_o_con_otro_valor_se_usa_el_host_de_la_peticion(self):
        for enc in ({"x-host-publico": "atacante.invalid"},
                    {"x-host-publico": "atacante.invalid", api.ENCABEZADO_ORIGEN: "adivinado"},
                    {"x-host-publico": "atacante.invalid", api.ENCABEZADO_ORIGEN: ""}):
            self.assertEqual(self.apartar_url(enc), f"https://{HOST_API}/api/agente/apartar", enc)

    def test_sin_secreto_configurado_nunca_se_cree_x_host_publico(self):
        app = api.App(TablaMemoria(), {"PAGOS_PROVEEDOR": "mock"})
        for valor in ("", "cualquiera"):
            r = app.manejar(evento("/agente/oferta.json", {"x-host-publico": "atacante.invalid",
                                                           api.ENCABEZADO_ORIGEN: valor}))
            self.assertIn(HOST_API, json.loads(r["body"])["endpoints"]["apartar"])

    def test_de_cloudfront(self):
        self.assertTrue(api.de_cloudfront({api.ENCABEZADO_ORIGEN: SECRETO}, SECRETO))
        self.assertFalse(api.de_cloudfront({api.ENCABEZADO_ORIGEN: SECRETO}, None))
        self.assertFalse(api.de_cloudfront({}, SECRETO))
        self.assertFalse(api.de_cloudfront({api.ENCABEZADO_ORIGEN: SECRETO + "x"}, SECRETO))


class PruebasEscuelaAgente(unittest.TestCase):
    def test_escuela_invalida_en_llms_txt_y_oferta_es_400_con_mensaje(self):
        app = api.App(TablaMemoria(), {"PAGOS_PROVEEDOR": "mock"})
        for ruta in ("/llms.txt", "/agente/oferta.json", "/api/agente/oferta.json"):
            for escuela in ("nada", "demo-x", "demo-%3Cscript%3E"):
                r = app.manejar(evento(ruta, {}, f"escuela={escuela}"))
                self.assertEqual(r["statusCode"], 400, (ruta, escuela))
                self.assertIn("escuela inválida", json.loads(r["body"])["error"])
            self.assertEqual(app.manejar(evento(ruta, {}, "escuela=demo-agente01"))["statusCode"], 200, ruta)


if __name__ == "__main__":
    unittest.main()
