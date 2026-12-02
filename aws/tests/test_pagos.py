"""Paridad con test/pagos.test.ts (9 casos)."""

import unittest

from _base import PeyFalso
from inscrito.pagos.mock import PagosCoDiMock
from inscrito.pagos.pey import ErrorPey, PagosCoDiPey, interpretar_evento_pey
from inscrito.pagos.tipos import ErrorValidacion

SOLICITUD = {"montoMXN": 4850, "concepto": "Inscripcion 2027-28 1o primaria", "referencia": "1234567",
             "vigenciaSegundos": 1800, "metadatos": {"escuelaId": "demo-abcdefgh", "leadId": "lead-1"}}


class PruebasPagos(unittest.TestCase):
    def test_pey_crear_cobro_push_manda_post_codi_pn_con_el_contrato_de_la_openapi(self):
        falso = PeyFalso({"transactionId": "01TX", "codiId": "12345678901234567890"})
        c = PagosCoDiPey("clave-de-prueba", transporte=falso, ahora=lambda: 1000).crear_cobro_push("0000000042", SOLICITUD)
        self.assertEqual(falso.llamadas[0]["url"], "https://api.pey.mx/codi/pn")
        self.assertEqual(falso.llamadas[0]["enc"]["Authorization"], "Bearer clave-de-prueba")
        self.assertEqual(falso.llamadas[0]["cuerpo"], {
            "amount": 4850, "phoneNumber": "0000000042", "concept": "Inscripcion 2027-28 1o primaria",
            "expiration": 1800, "numRef": "1234567", "metadata": {"escuelaId": "demo-abcdefgh", "leadId": "lead-1"},
        })
        self.assertEqual(c["transaccionId"], "01TX")
        self.assertEqual(c["folioCodi"], "12345678901234567890")
        self.assertEqual(c["celular"], "•• •••• ••42")
        self.assertEqual(c["expiraEn"], 2800)

    def test_pey_con_la_clabe_del_colegio_manda_bank_account_id_y_nunca_fee(self):
        falso = PeyFalso({"transactionId": "01TX", "codiId": "1"})
        PagosCoDiPey("clave-de-prueba", cuenta_colegio="01CUENTACOLEGIO", transporte=falso).crear_cobro_push("0000000042", SOLICITUD)
        cuerpo = falso.llamadas[0]["cuerpo"]
        self.assertEqual(cuerpo["bankAccountId"], "01CUENTACOLEGIO")
        self.assertEqual(cuerpo["amount"], 4850)
        self.assertNotIn("fee", cuerpo)
        self.assertNotIn("applicationFee", cuerpo)

    def test_pey_crear_cobro_qr_manda_post_codi_qr_y_devuelve_qr_string(self):
        falso = PeyFalso({"id": "AB12CD34EF", "qrString": "{}"}, 201)
        c = PagosCoDiPey("k", transporte=falso).crear_cobro_qr(SOLICITUD)
        self.assertEqual(falso.llamadas[0]["url"], "https://api.pey.mx/codi/qr")
        self.assertIs(falso.llamadas[0]["cuerpo"]["generateImage"], False)
        self.assertEqual(c["id"], "AB12CD34EF")

    def test_pey_traduce_errores_de_la_api(self):
        falso = PeyFalso({"error": {"type": "INVALID_STATE", "message": "API key does not have CoDi enabled",
                                    "requestId": "r1"}}, 400)
        with self.assertRaises(ErrorPey) as e:
            PagosCoDiPey("k", transporte=falso).crear_cobro_push("0000000042", SOLICITUD)
        self.assertEqual(e.exception.tipo, "INVALID_STATE")

    def test_pey_consultar_transaccion_mapea_paid_a_pagado(self):
        falso = PeyFalso({"id": "01TX", "status": "PAID", "amount": 4850, "datePaid": 5})
        self.assertEqual(PagosCoDiPey("k", transporte=falso).consultar_transaccion("01TX"),
                         {"id": "01TX", "estado": "PAGADO", "montoMXN": 4850, "pagadoEn": 5})

    def test_validaciones_codi_celular_referencia_vigencia_monto(self):
        m = PagosCoDiMock()
        with self.assertRaises(ErrorValidacion):
            m.crear_cobro_push("55", SOLICITUD)
        for malo in ({"referencia": "12345678"}, {"vigenciaSegundos": 60}, {"montoMXN": 0}, {"montoMXN": 10.005}):
            with self.assertRaises(ErrorValidacion, msg=malo):
                m.crear_cobro_qr({**SOLICITUD, **malo})
        m.crear_cobro_qr({**SOLICITUD, "montoMXN": 0.1})

    def test_interpreta_el_webhook_de_ejemplo_de_la_documentacion_de_pey_push(self):
        p = interpretar_evento_pey({
            "amount": 100, "apiKeyId": "01M3QMMR6X9CBVDY1SF3G8QWNW", "concept": "(dev) Order 45", "datePaid": 1790724758,
            "metadata": {"trackingKey": "0192191042", "externalMetadata": {"orderId": "12345"}}, "numRef": "4567",
            "transactionId": "01M3QR5E7XHXMNZDEPFH3JAWS0", "type": "codi.pn.payment_received",
        })
        self.assertEqual(p["medio"], "push")
        self.assertEqual(p["claveRastreo"], "0192191042")
        self.assertEqual(p["metadatos"], {"orderId": "12345"})

    def test_rechaza_eventos_desconocidos(self):
        with self.assertRaises(ErrorValidacion):
            interpretar_evento_pey({"type": "otra.cosa", "amount": 1, "transactionId": "x"})

    def test_mock_aceptar_un_push_produce_un_webhook_con_la_forma_de_pey(self):
        m = PagosCoDiMock()
        c = m.crear_cobro_push("0000000042", SOLICITUD)
        ev = m.simular_aceptacion({"medio": "push", **c, "id": c["transaccionId"]}, SOLICITUD["metadatos"])
        self.assertEqual(ev["type"], "codi.pn.payment_received")
        self.assertEqual(ev["transactionId"], c["transaccionId"])
        p = m.interpretar_webhook(ev)
        self.assertEqual(p["montoMXN"], 4850)
        self.assertEqual(p["metadatos"]["leadId"], "lead-1")
        self.assertEqual(m.consultar_transaccion(c["transaccionId"])["estado"], "PAGADO")


if __name__ == "__main__":
    unittest.main()
