"""Paridad con test/vencimiento.test.ts (8 casos)."""

import unittest

from _base import PeyFalso
from inscrito.conciliacion import conciliar
from inscrito.pagos.mock import PagosCoDiMock
from inscrito.pagos.pey import PagosCoDiPey
from inscrito.vencimiento import poner_cobro_nuevo, proximo_vencimiento, revisar_vencimiento

LEAD = {
    "id": "lead-1", "familia": "Familia Demo", "grado": "1° primaria", "canal": "WhatsApp", "etapa": "cobro_enviado",
    "cobro": {"medio": "push", "proveedor": "pey", "id": "01TX", "folioCodi": "12345678901234567890",
              "montoMXN": 4850, "concepto": "Inscripcion", "referencia": "1234567", "expiraEn": 1000,
              "creadoEn": 0, "estado": "vigente"},
}


def pey(respuesta, status=200):
    falso = PeyFalso(respuesta, status)
    return falso, PagosCoDiPey("clave-de-prueba", transporte=falso)


class PruebasVencimiento(unittest.TestCase):
    def test_antes_de_la_vigencia_no_consulta_nada(self):
        falso, pagos = pey({})
        self.assertEqual(revisar_vencimiento(LEAD, pagos, 999)["tipo"], "sin_cambio")
        self.assertEqual(falso.llamadas, [])

    def test_al_vencer_un_push_consulta_get_transaction_pending_vencido_o_rechazado(self):
        falso, pagos = pey({"id": "01TX", "status": "PENDING", "amount": 4850})
        r = revisar_vencimiento(LEAD, pagos, 1000)
        self.assertEqual(falso.urls, ["GET https://api.pey.mx/transaction/01TX"])
        self.assertEqual(r["tipo"], "vencido")
        self.assertEqual(r["lead"]["cobro"]["estado"], "vencido_o_rechazado")
        self.assertEqual(r["lead"]["etapa"], "cobro_enviado")  # no se inscribe

    def test_al_vencer_un_qr_consulta_get_transaction_codi_qr(self):
        falso, pagos = pey({"items": []})
        qr = {**LEAD, "cobro": {**LEAD["cobro"], "medio": "qr", "id": "AB12CD34EF"}}
        self.assertEqual(revisar_vencimiento(qr, pagos, 2000)["tipo"], "vencido")
        self.assertEqual(falso.urls, ["GET https://api.pey.mx/transaction/codi/qr/AB12CD34EF"])

    def test_paid_sin_webhook_se_concilia_con_lo_que_reporta_pey(self):
        _, pagos = pey({"id": "01TX", "status": "PAID", "amount": 4850, "datePaid": 990, "metadata": {"trackingKey": "R9"}})
        r = revisar_vencimiento(LEAD, pagos, 1000)
        self.assertEqual(r["tipo"], "pagado_sin_webhook")
        c = conciliar([LEAD], r["pago"], 1)
        self.assertEqual(c["resultado"]["tipo"], "conciliado")
        self.assertEqual(c["leads"][0]["pago"]["claveRastreo"], "R9")

    def test_paid_por_otro_monto_no_se_inscribe_va_a_revision(self):
        _, pagos = pey({"id": "01TX", "status": "PAID", "amount": 10})
        r = revisar_vencimiento(LEAD, pagos, 1000)
        self.assertEqual(r["tipo"], "pagado_sin_webhook")
        self.assertEqual(conciliar([LEAD], r["pago"], 1)["resultado"]["tipo"], "no_coincide")

    def test_si_la_consulta_falla_el_cobro_sigue_vigente_se_reintenta(self):
        _, pagos = pey({"error": {"type": "ERROR", "message": "caído"}}, 500)
        self.assertEqual(revisar_vencimiento(LEAD, pagos, 1000)["tipo"], "error")

    def test_mock_sin_aceptacion_simulada_vencer_da_pending_vencido(self):
        m = PagosCoDiMock()
        c = m.crear_cobro_push("0000000042", {"montoMXN": 4850, "concepto": "Inscripcion", "referencia": "1234567",
                                              "vigenciaSegundos": 1800, "metadatos": {}})
        l = {**LEAD, "cobro": {**LEAD["cobro"], "proveedor": "mock", "id": c["transaccionId"]}}
        self.assertEqual(revisar_vencimiento(l, m, 10_000_000_000)["tipo"], "vencido")
        m.simular_aceptacion({"medio": "push", **c, "id": c["transaccionId"]}, {})
        self.assertEqual(revisar_vencimiento(l, m, 10_000_000_000)["tipo"], "pagado_sin_webhook")

    def test_cobro_nuevo_tras_vencer_el_viejo_queda_en_el_historial_y_no_se_reutiliza(self):
        vencido = {**LEAD, "cobro": {**LEAD["cobro"], "estado": "vencido_o_rechazado"}}
        nuevo = poner_cobro_nuevo(vencido, {**LEAD["cobro"], "id": "01TX2", "referencia": "7654321", "expiraEn": 5000})
        self.assertEqual(nuevo["cobro"]["estado"], "vigente")
        self.assertEqual(nuevo["cobro"]["referencia"], "7654321")
        self.assertEqual([[c["id"], c["estado"]] for c in nuevo["cobrosAnteriores"]], [["01TX", "vencido_o_rechazado"]])
        # Un cobro vigente que se reemplaza (p. ej. por el QR) queda «sustituido».
        otra = poner_cobro_nuevo(nuevo, {**LEAD["cobro"], "medio": "qr", "id": "IDC", "referencia": "1111111"})
        self.assertEqual(otra["cobrosAnteriores"][-1]["estado"], "sustituido")
        self.assertEqual(proximo_vencimiento([vencido, nuevo]), 5000)


if __name__ == "__main__":
    unittest.main()
