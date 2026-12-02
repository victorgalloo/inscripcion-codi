"""Paridad con test/modo.test.ts (5 casos)."""

import unittest

from _base import PeyFalso
from inscrito.demo import CUOTA_INSCRIPCION
from inscrito.modo import beneficiario_segun_modo, celular_destino, cuota_segun_modo
from inscrito.pagos.fabrica import crear_pagos, llave_pey, secreto_webhook
from inscrito.pagos.pey import PagosCoDiPey


class Boveda:
    def __init__(self, valor):
        self.valor, self.lecturas = valor, 0

    def get(self):
        self.lecturas += 1
        return self.valor


class PruebasModo(unittest.TestCase):
    def test_modo_mock_la_cuota_y_el_celular_de_la_demo_no_cambian(self):
        self.assertEqual(cuota_segun_modo({"PAGOS_PROVEEDOR": "mock", "PEY_MONTO_PRUEBA_MXN": "0.01"}), CUOTA_INSCRIPCION)
        self.assertEqual(celular_destino({"PAGOS_PROVEEDOR": "mock"}, "0000000042"), "0000000042")

    def test_modo_pey_cobra_el_monto_de_prueba_y_el_push_solo_va_al_celular_de_prueba(self):
        c = cuota_segun_modo({"PAGOS_PROVEEDOR": "pey", "PEY_MONTO_PRUEBA_MXN": "0.01"})
        self.assertEqual(c["montoMXN"], 0.01)
        self.assertLessEqual(len(c["concepto"]), 40)
        self.assertIsNone(celular_destino({"PAGOS_PROVEEDOR": "pey"}, "0000000042"))
        self.assertEqual(celular_destino({"PAGOS_PROVEEDOR": "pey", "PEY_CELULAR_PRUEBA": "55 1234 5678"}, "0000000042"),
                         "5512345678")
        with self.assertRaises(ValueError):
            cuota_segun_modo({"PAGOS_PROVEEDOR": "pey", "PEY_MONTO_PRUEBA_MXN": "-1"})

    def test_fabrica_en_modo_pey_lee_la_api_key_de_la_boveda_al_primer_uso(self):
        boveda = Boveda("llave-de-boveda")
        env = {"PAGOS_PROVEEDOR": "pey", "PEY_API_KEY_TEST": boveda}
        self.assertTrue(callable(llave_pey(env)))
        self.assertIsInstance(crear_pagos(env), PagosCoDiPey)
        self.assertEqual(boveda.lecturas, 0)
        falso = PeyFalso({"id": "01TX", "status": "PENDING", "amount": 0.01})
        PagosCoDiPey(llave_pey(env), transporte=falso).consultar_transaccion("01TX")
        self.assertEqual(falso.llamadas[0]["enc"]["Authorization"], "Bearer llave-de-boveda")
        self.assertEqual(boveda.lecturas, 1)
        self.assertEqual(llave_pey({"PAGOS_PROVEEDOR": "pey", "PEY_API_KEY": "texto", "PEY_API_KEY_TEST": boveda}), "texto")

    def test_secreto_de_webhooks_texto_primero_luego_boveda(self):
        self.assertEqual(secreto_webhook({"CODI_WEBHOOK_SECRET": "whsec_a"}), "whsec_a")
        self.assertEqual(secreto_webhook({"PEY_WEBHOOK_SECRET_TEST": Boveda("whsec_b")}), "whsec_b")
        self.assertIsNone(secreto_webhook({}))

    def test_beneficiario_en_modo_pey_es_el_titular_real_de_la_clabe(self):
        self.assertEqual(beneficiario_segun_modo({"PAGOS_PROVEEDOR": "mock"}), "Colegio Aurora, S.C. (demo)")
        self.assertEqual(beneficiario_segun_modo({"PAGOS_PROVEEDOR": "pey", "PEY_BENEFICIARIO": "Ramón"}), "Ramón")
        self.assertNotIn("Aurora", beneficiario_segun_modo({"PAGOS_PROVEEDOR": "pey"}))


if __name__ == "__main__":
    unittest.main()
