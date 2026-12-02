"""Paridad con test/politica.test.ts (8 casos)."""

import json
import unittest
from datetime import datetime, timezone

from _base import sys  # noqa: F401
from inscrito.demo import CUOTA_INSCRIPCION, ESCUELA_DEMO, VIGENCIA_SEGUNDOS
from inscrito.mensajes import mensaje_antes_del_cobro
from inscrito.pagos.pey import interpretar_evento_pey
from inscrito.pagos.tipos import ErrorValidacion, enmascarar_clabe, validar_politica_cobro, validar_solicitud

S = {"montoMXN": 4850, "concepto": "Inscripcion 2027-28 1o primaria", "referencia": "1234567",
     "vigenciaSegundos": 1800, "metadatos": {}}


class PruebasPolitica(unittest.TestCase):
    def test_concepto_de_1_a_40_caracteres(self):
        validar_solicitud({**S, "concepto": "x" * 40})
        with self.assertRaisesRegex(ErrorValidacion, "40 caracteres"):
            validar_solicitud({**S, "concepto": "x" * 41})
        with self.assertRaisesRegex(ErrorValidacion, "obligatorio"):
            validar_solicitud({**S, "concepto": "  "})

    def test_referencia_numerica_solo_digitos_de_1_a_7(self):
        validar_solicitud({**S, "referencia": "1"})
        validar_solicitud({**S, "referencia": "9999999"})
        for ref in ("", "12345678", "12a4567", "-123", "1 2"):
            with self.assertRaisesRegex(ErrorValidacion, "referencia", msg=ref):
                validar_solicitud({**S, "referencia": ref})

    def test_vigencia_30_a_60_min_en_la_politica(self):
        validar_solicitud({**S, "vigenciaSegundos": 360})
        validar_politica_cobro({**S, "vigenciaSegundos": 1800}, 4850)
        validar_politica_cobro({**S, "vigenciaSegundos": 3600}, 4850)
        for v in (360, 3601):
            with self.assertRaisesRegex(ErrorValidacion, "30 a 60"):
                validar_politica_cobro({**S, "vigenciaSegundos": v}, 4850)

    def test_monto_igual_al_que_confirmo_la_familia_sin_recargo(self):
        with self.assertRaisesRegex(ErrorValidacion, "confirmó la familia"):
            validar_politica_cobro({**S, "montoMXN": 4850 + 116}, 4850)
        with self.assertRaisesRegex(ErrorValidacion, "confirmó la familia"):
            validar_politica_cobro(S, float("nan"))

    def test_concepto_sin_datos_personales(self):
        con_nombre = {**S, "concepto": "Inscripcion Sofía Pérez 1o"}
        with self.assertRaisesRegex(ErrorValidacion, "datos personales"):
            validar_politica_cobro(con_nombre, 4850, ["Sofia Perez"])
        validar_politica_cobro(S, 4850, ["Sofía Pérez"])

    def test_la_cuota_de_la_demo_cumple_la_politica_y_queda_debajo_de_1500_udis(self):
        validar_politica_cobro({**S, "montoMXN": CUOTA_INSCRIPCION["montoMXN"], "concepto": CUOTA_INSCRIPCION["concepto"],
                                "vigenciaSegundos": VIGENCIA_SEGUNDOS}, CUOTA_INSCRIPCION["montoMXN"])
        # 1,500 UDIS ≈ $13 mil (cálculo propio); se usa un tope conservador de $12,000.
        self.assertLessEqual(CUOTA_INSCRIPCION["montoMXN"], 12_000)

    def test_clabe_solo_los_ultimos_4_digitos_nunca_completa(self):
        self.assertEqual(enmascarar_clabe("012180001234567897"), "•••• •••• •••• ••7897")
        self.assertIsNone(enmascarar_clabe(None))
        p = interpretar_evento_pey({"type": "codi.pn.payment_received", "amount": 1, "transactionId": "t", "numRef": "1",
                                    "metadata": {"clabe": "012180001234567897"}})
        self.assertEqual(p["clabeOrdenante"], "•••• •••• •••• ••7897")
        self.assertNotIn("012180001234567897", json.dumps(p))

    def test_mensaje_antes_del_push(self):
        expira = int(datetime(2026, 11, 14, 21, 30, tzinfo=timezone.utc).timestamp())  # 15:30 en CDMX
        m = mensaje_antes_del_cobro({"medio": "push", "montoMXN": 4850, "concepto": S["concepto"], "referencia": "1234567",
                                     "expiraEn": expira, "celular": "•• •••• ••42"}, ESCUELA_DEMO["razonSocial"])
        for esperado in ("Beneficiario: Colegio Aurora, S.C. (demo)", "$4,850.00, sin comisión",
                         "Concepto: Inscripcion 2027-28 1o primaria", "Referencia: 1234567",
                         "Vale hasta: 14/11/2026 15:30 (hora del centro)", "Rechazarla o Posponerla", "QR o una liga de pago"):
            self.assertIn(esperado, m)


if __name__ == "__main__":
    unittest.main()
