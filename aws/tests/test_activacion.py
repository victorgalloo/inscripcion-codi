"""Paridad con test/activacion.test.ts (10 casos)."""

import re
import unittest

from _base import sys  # noqa: F401
from inscrito.activacion import BANCOS_CODI, PREGUNTA_BANCO, identificar_banco, mensaje_tras_prueba, normalizar, responder_banco


def nombre(texto):
    b = identificar_banco(texto)
    return b["nombre"] if b else None


class PruebasActivacion(unittest.TestCase):
    def test_normalizar_quita_acentos_mayusculas_y_signos(self):
        self.assertEqual(normalizar("  BanBajío!! "), "banbajio")
        self.assertEqual(normalizar("Ve por Más"), "ve por mas")

    def test_identifica_el_banco_por_sus_apodos_dentro_de_una_frase(self):
        self.assertEqual(nombre("tengo Bancomer"), "BBVA")
        self.assertEqual(nombre("uso citibanamex y nu"), "Banamex")
        self.assertEqual(nombre("banco azteca"), "Banco Azteca")
        self.assertEqual(nombre("Hey banco"), "Hey Banco")

    def test_no_confunde_palabras_que_contienen_el_apodo(self):
        self.assertIsNone(identificar_banco("chevrolet heyday"))
        self.assertIsNone(identificar_banco("santanderino"))

    def test_banco_con_codi_pasos_guia_oficial_y_cobro_de_prueba(self):
        r = responder_banco("BBVA")
        self.assertEqual(r["paso"], "activar")
        self.assertEqual(r["cobroPruebaMXN"], 1)
        self.assertIn("BBVA sí tiene CoDi", r["mensaje"])
        self.assertIn("mismo con el que me escribes", r["mensaje"])
        self.assertIn("bbva.mx", r["mensaje"])
        self.assertIn("$1", r["mensaje"])

    def test_con_la_cuenta_de_pruebas_de_pey_el_cobro_es_de_un_centavo(self):
        r = responder_banco("santander", 0.01)
        self.assertEqual(r["cobroPruebaMXN"], 0.01)
        self.assertIn("$0.01", r["mensaje"])

    def test_banco_fuera_de_la_lista_oficial_no_inventa_ofrece_alternativa(self):
        r = responder_banco("Nu")
        self.assertEqual(r["paso"], "alternativa")
        self.assertNotIn("cobroPruebaMXN", r)
        self.assertIn("lista oficial", r["mensaje"])
        self.assertIn("liga de pago", r["mensaje"])

    def test_bancos_sin_codi_hoy_o_solo_para_cobrar_no_reciben_cobro_de_prueba(self):
        for n in ("Intercam", "multiva", "Invex"):
            r = responder_banco(n)
            self.assertEqual(r["paso"], "alternativa", n)
            self.assertNotIn("cobroPruebaMXN", r, n)

    def test_sin_respuesta_se_vuelve_a_preguntar_el_banco(self):
        self.assertEqual(responder_banco("  "), {"paso": "preguntar_banco", "mensaje": PREGUNTA_BANCO})

    def test_toda_la_lista_trae_liga_https_o_la_pagina_oficial_y_alias_normalizados(self):
        for banco in BANCOS_CODI:
            self.assertRegex(banco["ayuda"], r"^https?://", banco["nombre"])
            for a in banco["alias"]:
                self.assertEqual(normalizar(a), a, f"{banco['nombre']}: {a}")

    def test_mensaje_tras_la_prueba(self):
        self.assertTrue(re.search("tu CoDi funciona", mensaje_tras_prueba("pagado")))
        self.assertTrue(re.search("vuelvo a mandar", mensaje_tras_prueba("vencido")))


if __name__ == "__main__":
    unittest.main()
