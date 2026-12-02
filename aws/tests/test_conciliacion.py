"""Paridad con test/conciliacion.test.ts (10 casos)."""

import unittest

from _base import sys  # noqa: F401
from inscrito.conciliacion import conciliar, nueva_referencia

LEAD = {
    "id": "lead-1", "familia": "Familia Demo", "grado": "1° primaria", "canal": "WhatsApp", "etapa": "cobro_enviado",
    "cobro": {"medio": "push", "proveedor": "mock", "id": "01TX", "montoMXN": 4850, "concepto": "Inscripcion",
              "referencia": "1234567", "expiraEn": 0, "creadoEn": 0},
}
OTRO = {"id": "lead-2", "familia": "Otra", "grado": "2°", "canal": "WhatsApp", "etapa": "informes"}
PAGO = {"medio": "push", "transaccionId": "01TX", "montoMXN": 4850, "referencia": "1234567",
        "concepto": "Inscripcion", "pagadoEn": 10, "claveRastreo": "R1", "metadatos": {}}


class PruebasConciliacion(unittest.TestCase):
    def test_concilia_por_transaccion_y_mueve_a_pagado_con_comision_0(self):
        r = conciliar([OTRO, LEAD], PAGO, 99)
        self.assertEqual(r["resultado"], {"tipo": "conciliado", "leadId": "lead-1"})
        l = next(x for x in r["leads"] if x["id"] == "lead-1")
        self.assertEqual(l["etapa"], "pagado")
        self.assertEqual(l["pago"]["comisionMXN"], 0)
        self.assertEqual(l["pago"]["claveRastreo"], "R1")
        self.assertEqual(next(x for x in r["leads"] if x["id"] == "lead-2")["etapa"], "informes")

    def test_concilia_por_referencia_y_monto_si_cambio_el_id_fallback_qr(self):
        r = conciliar([LEAD], {**PAGO, "medio": "qr", "transaccionId": "OTRA", "cobroId": "IDC"}, 1)
        self.assertEqual(r["resultado"]["tipo"], "conciliado")

    def test_un_webhook_repetido_no_se_aplica_dos_veces(self):
        una = conciliar([LEAD], PAGO, 1)["leads"]
        self.assertEqual(conciliar(una, PAGO, 2)["resultado"]["tipo"], "duplicado")

    def test_monto_distinto_se_rechaza_va_a_revision_no_a_pagado(self):
        r = conciliar([LEAD], {**PAGO, "montoMXN": 100, "metadatos": {"leadId": "lead-1"}}, 1)
        self.assertEqual(r["resultado"]["tipo"], "no_coincide")
        self.assertEqual(r["leads"][0]["etapa"], "revision")
        self.assertNotIn("pago", r["leads"][0])
        self.assertRegex(r["leads"][0]["nota"], "monto distinto")

    def test_referencia_distinta_se_rechaza_aunque_el_monto_y_el_lead_coincidan(self):
        r = conciliar([LEAD], {**PAGO, "referencia": "7654321", "metadatos": {"leadId": "lead-1"}}, 1)
        self.assertEqual(r["resultado"], {
            "tipo": "no_coincide", "leadId": "lead-1", "motivo": "referencia distinta",
            "esperado": {"montoMXN": 4850, "referencia": "1234567"},
            "recibido": {"montoMXN": 4850, "referencia": "7654321"},
        })
        self.assertEqual(r["leads"][0]["etapa"], "revision")

    def test_un_pago_tardio_de_un_cobro_sustituido_no_marca_pagado(self):
        con_qr = {**LEAD, "cobro": {**LEAD["cobro"], "medio": "qr", "id": "IDC-NUEVO", "referencia": "2222222"},
                  "cobrosAnteriores": [{**LEAD["cobro"], "estado": "sustituido"}]}
        r = conciliar([con_qr], PAGO, 1)  # llega el webhook del push viejo (01TX, ref 1234567)
        self.assertEqual(r["resultado"]["tipo"], "no_coincide")
        self.assertEqual(r["leads"][0]["etapa"], "revision")

    def test_al_conciliar_guarda_el_folio_y_la_clabe_ya_enmascarada(self):
        l = {**LEAD, "cobro": {**LEAD["cobro"], "folioCodi": "12345678901234567890"}}
        p = conciliar([l], {**PAGO, "clabeOrdenante": "•••• •••• •••• ••0000"}, 1)["leads"][0]["pago"]
        self.assertEqual(p["folioCodi"], "12345678901234567890")
        self.assertEqual(p["clabeOrdenante"], "•••• •••• •••• ••0000")

    def test_pago_sin_cobro_conocido_no_toca_nada(self):
        r = conciliar([LEAD, OTRO], {**PAGO, "transaccionId": "X", "referencia": "7654321"}, 1)
        self.assertEqual(r["resultado"]["tipo"], "sin_cobro")
        self.assertEqual(r["leads"][1]["etapa"], "informes")

    def test_referencias_de_7_digitos_sin_repetir(self):
        n = iter([0.0, 0.0, 0.5] * 10)  # primero choca con 1000000, luego da otra
        ya = {**LEAD, "cobro": {**LEAD["cobro"], "referencia": "1000000"}}
        r = nueva_referencia([ya], lambda: next(n))
        self.assertRegex(r, r"^[0-9]{7}$")
        self.assertNotEqual(r, "1000000")

    def test_tampoco_reutiliza_la_referencia_de_un_cobro_vencido(self):
        n = iter([0.0, 0.5] * 10)
        vencido = {**{k: v for k, v in LEAD.items() if k != "cobro"},
                   "cobrosAnteriores": [{**LEAD["cobro"], "referencia": "1000000", "estado": "vencido_o_rechazado"}]}
        self.assertNotEqual(nueva_referencia([vencido], lambda: next(n)), "1000000")


if __name__ == "__main__":
    unittest.main()
