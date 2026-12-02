"""Hito «hallazgos» D: en modo pey el WhatsApp Flow solo cobra al celular de prueba y hasta el monto de prueba;
lo demás es error de formulario sin llamar a pey. Cifrado de verdad, pey con transporte falso."""

import base64
import unittest

from _base import PeyFalso
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from inscrito import api
from inscrito.almacen import TablaMemoria
from inscrito.pagos.pey import PagosCoDiPey
from test_tablero import ESCUELA, Reloj


PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
CELULAR_PRUEBA = "0000000777"  # ficticio


class PruebasFlowPey(unittest.TestCase):
    def setUp(self):
        self.pey = PeyFalso({"transactionId": "01TXFLOW", "codiId": "1" * 20}, status=201)
        self.env = {"PAGOS_PROVEEDOR": "pey", "PEY_MONTO_PRUEBA_MXN": "0.01", "PEY_CELULAR_PRUEBA": CELULAR_PRUEBA,
                    "WA_FLOW_PRIVATE_KEY": PEM, "WA_APP_SECRET": "app-secret-pruebas",
                    "CODI_WEBHOOK_SECRET": "whsec_" + base64.b64encode(b"secreto-de-la-demo-para-pruebas!").decode()}
        self.app = api.App(TablaMemoria(), self.env, ahora_ms=Reloj(),
                           pagos=lambda e: PagosCoDiPey("sk_prueba", transporte=self.pey))
        t = self.app.tablero(ESCUELA)
        t.iniciar(ESCUELA)
        self.token = f"{ESCUELA}." + "a" * 32
        t.emitir_flow_token(self.token, ESCUELA)

    def enviar(self, **form):
        datos = {"concepto": "Prueba", "vigencia": "30", **form}
        return self.app.simular_cliente_whatsapp({"version": "3.0", "action": "data_exchange", "screen": "COBRO",
                                                  "flow_token": self.token, "data": datos})["respuesta"]

    def test_modo_pey_celular_distinto_al_de_prueba_es_error_y_no_llama_a_pey(self):
        for form in ({"contacto": "otro", "celular": "0000000888", "monto": "0.01"},
                     {"contacto": "mariana", "monto": "0.01"}):
            r = self.enviar(**form)
            self.assertEqual(r["screen"], "COBRO", form)
            self.assertIn(r["data"]["campo_error"], ("celular", "contacto"))
        self.assertEqual(self.pey.llamadas, [])

    def test_modo_pey_monto_mayor_al_de_prueba_es_error_y_no_llama_a_pey(self):
        r = self.enviar(contacto="otro", celular=CELULAR_PRUEBA, monto="350")
        self.assertEqual((r["screen"], r["data"]["campo_error"]), ("COBRO", "monto"))
        self.assertEqual(self.pey.llamadas, [])

    def test_modo_pey_sin_celular_de_prueba_configurado_no_llama_a_pey(self):
        del self.env["PEY_CELULAR_PRUEBA"]
        r = self.enviar(contacto="otro", celular=CELULAR_PRUEBA, monto="0.01")
        self.assertEqual(r["screen"], "COBRO")
        self.assertIn("error_message", r["data"])
        self.assertEqual(self.pey.llamadas, [])

    def test_modo_pey_celular_y_monto_de_prueba_si_cobran(self):
        r = self.enviar(contacto="otro", celular=CELULAR_PRUEBA, monto="0.01")
        self.assertEqual(r["screen"], "SUCCESS")
        self.assertEqual(len(self.pey.llamadas), 1)
        self.assertEqual(self.pey.llamadas[0]["cuerpo"]["amount"], 0.01)


if __name__ == "__main__":
    unittest.main()
