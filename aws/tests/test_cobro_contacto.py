"""Modo «Cobrar a un contacto»: formulario del Flow → push CoDi → conciliación y vencimiento. Paridad con
test/cobro-contacto.test.ts (las 3 pruebas que quedaron pendientes en el hito 1)."""

import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito.conciliacion import conciliar, nueva_referencia
from inscrito.pagos.mock import PagosCoDiMock
from inscrito.pagos.pey import interpretar_evento_pey
from inscrito.pagos.tipos import validar_politica_cobro
from inscrito.vencimiento import proximo_vencimiento, revisar_vencimiento
from inscrito.whatsapp_flow import validar_formulario_cobro

FORM = {"monto": "350.50", "concepto": "Colegiatura noviembre", "contacto": "mariana", "vigencia": "30"}


def cobro_desde_formulario(test, mock, data):
    """Lo que hace la Lambda al recibir el data_exchange: formulario → solicitud → push → cobro guardado."""
    f = validar_formulario_cobro(data, solo_ficticios=True)
    test.assertTrue(f["ok"])
    s = {"montoMXN": f["montoMXN"], "concepto": f["concepto"], "referencia": nueva_referencia([]),
         "vigenciaSegundos": f["vigenciaSegundos"], "metadatos": {"escuelaId": "demo-abcdefgh12", "cobroContactoId": "cc-1"}}
    validar_politica_cobro(s, f["montoMXN"])
    c = mock.crear_cobro_push(f["contacto"]["celular"], s)
    return {"id": "cc-1", "tipo": "contacto", "flowToken": "t", "familia": f["contacto"]["nombre"], "grado": f["concepto"],
            "canal": "WhatsApp", "etapa": "cobro_enviado",
            "cobro": {**c, "medio": "push", "id": c["transaccionId"], "creadoEn": 0, "estado": "vigente"}}


class PruebasCobroContacto(unittest.TestCase):
    def test_el_push_lleva_el_celular_del_contacto_enmascarado_y_la_vigencia_del_formulario(self):
        cc = cobro_desde_formulario(self, PagosCoDiMock(ahora=lambda: 1000), FORM)
        self.assertEqual(cc["cobro"]["celular"], "•• •••• ••01")
        self.assertEqual(cc["cobro"]["montoMXN"], 350.5)
        self.assertEqual(cc["cobro"]["expiraEn"], 1000 + 1800)
        self.assertRegex(cc["cobro"]["referencia"], r"^\d{7}$")
        self.assertEqual(proximo_vencimiento([cc]), 2800)

    def test_el_webhook_de_pago_se_concilia_por_cobro_contacto_id_y_exige_monto_y_referencia(self):
        mock = PagosCoDiMock()
        cc = cobro_desde_formulario(self, mock, FORM)
        meta = {"escuelaId": "demo-abcdefgh12", "cobroContactoId": cc["id"]}

        bueno = interpretar_evento_pey(mock.simular_aceptacion(cc["cobro"], meta))
        r = conciliar([cc], bueno, 5)
        self.assertEqual(r["resultado"]["tipo"], "conciliado")
        self.assertEqual(r["leads"][0]["etapa"], "pagado")
        self.assertEqual(r["leads"][0]["pago"]["folioCodi"], cc["cobro"]["folioCodi"])
        # El mismo pago otra vez: duplicado, no se paga dos veces.
        self.assertEqual(conciliar(r["leads"], bueno, 6)["resultado"]["tipo"], "duplicado")

        otro_monto = interpretar_evento_pey(mock.simular_aceptacion(cc["cobro"], meta, 35.05))
        m = conciliar([cc], otro_monto, 5)
        self.assertEqual(m["resultado"]["tipo"], "no_coincide")
        self.assertEqual(m["leads"][0]["etapa"], "revision")

    def test_al_vencer_sin_pago_queda_vencido_o_rechazado(self):
        mock = PagosCoDiMock(ahora=lambda: 1000)
        cc = cobro_desde_formulario(self, mock, {**FORM, "vigencia": "60"})
        r = revisar_vencimiento(cc, mock, 1000 + 3600)
        self.assertEqual(r["tipo"], "vencido")
        self.assertEqual(r["lead"]["cobro"]["estado"], "vencido_o_rechazado")


if __name__ == "__main__":
    unittest.main()
