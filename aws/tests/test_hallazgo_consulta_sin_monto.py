"""Hito «hallazgos» B: consultar el apartado no concilia sin el monto del proveedor (va a revisión, como
vencimiento.py) y la referencia sale de pey (metadata.numRef) cuando viene. pey con transporte falso."""

import json
import unittest

from _base import PeyFalso  # noqa: F401 — agrega aws/ al path
from inscrito.agente import AlmacenMemoria, consultar_apartado_agente, procesar_apartado_agente
from inscrito.pagos.pey import PagosCoDiPey


class PeyQrPagado:
    """pey falso: crea el QR y luego lo reporta PAID con lo que se le ponga en `pagada`."""

    def __init__(self, pagada):
        self.pagada, self.pagado = pagada, False

    def __call__(self, metodo, url, enc, cuerpo):
        if url.endswith("/codi/qr") and metodo == "POST":
            return 201, json.dumps({"id": "357b2f0d9d", "qrString": '{"IDC":"357b2f0d9d"}'}).encode()
        if "/transaction/codi/qr/357b2f0d9d" in url:
            items = [{"id": "01TXPEYPRUEBA", "status": "PAID", **self.pagada}] if self.pagado else []
            return 200, json.dumps({"items": items}).encode()
        return 404, b"{}"


ENV_PEY = {"PAGOS_PROVEEDOR": "pey", "PEY_MONTO_PRUEBA_MXN": "0.01", "PEY_BENEFICIARIO": "Titular Ficticio"}
ORIGEN = "https://inscrito.ejemplo.invalid"


class PruebasConsultaSinMonto(unittest.TestCase):
    def apartar_y_pagar(self, pagada):
        almacen, transporte = AlmacenMemoria(), PeyQrPagado(pagada)
        pey = PagosCoDiPey("sk_prueba", transporte=transporte)
        r = procesar_apartado_agente({}, {"familia": "Familia Prueba", "grado": "Kínder 2"}, {}, ORIGEN, ENV_PEY,
                                     lambda _e: almacen, pey)
        token = json.loads(r["body"])["payment_token"]
        transporte.pagado = True
        r = consultar_apartado_agente(token, ENV_PEY, ORIGEN, lambda _e: almacen, pey)
        lead = next(l for l in almacen.estado()["leads"] if l["familia"] == "Familia Prueba")
        return r["statusCode"], lead

    def test_pagado_sin_monto_del_proveedor_no_queda_pagado_queda_en_revision(self):
        status, lead = self.apartar_y_pagar({"datePaid": 1795000000})
        self.assertEqual(status, 402)
        self.assertEqual(lead["etapa"], "revision")
        self.assertNotIn("pago", lead)
        self.assertIn("monto distinto", lead["nota"])

    def test_referencia_del_proveedor_distinta_a_la_del_cobro_va_a_revision(self):
        status, lead = self.apartar_y_pagar({"amount": 0.01, "datePaid": 1795000000, "metadata": {"numRef": "9999999"}})
        self.assertEqual((status, lead["etapa"]), (402, "revision"))
        self.assertIn("referencia distinta", lead["nota"])

    def test_con_monto_y_referencia_del_proveedor_concilia(self):
        _, lead = self.apartar_y_pagar({"amount": 0.01, "datePaid": 1795000000})
        self.assertEqual(lead["etapa"], "pagado")


if __name__ == "__main__":
    unittest.main()
