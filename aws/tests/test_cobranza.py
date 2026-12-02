"""Paridad con test/cobranza.test.ts (10 casos)."""

import unittest
from datetime import datetime, timezone

from _base import sys  # noqa: F401
from inscrito.cobranza import (
    calendario_del_mes,
    instante_cdmx,
    mensaje_paso,
    monto_del_paso,
    pasos_pendientes,
    proxima_alarma,
    validar_plan,
)

PLAN = {"familiaId": "fam-demo", "alumno": "Sofía", "celular": "5500000000", "montoMXN": 4850, "diaDePago": 5,
        "descuentoProntoPagoMXN": 150, "codiActivo": True,
        # Con CoDi activo Y el sí de la familia, todo igual que antes (Reglas §7.3 b: test_consentimiento.py).
        "aceptoCobroCodi": True, "aceptoEn": 1_795_190_400}


def iso(unix):
    return datetime.fromtimestamp(unix, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class PruebasCobranza(unittest.TestCase):
    def test_las_9_00_de_cdmx_son_las_15_00_utc(self):
        self.assertEqual(iso(instante_cdmx(2027, 1, 5, 9)), "2027-01-05T15:00:00.000Z")

    def test_con_codi_activo_7_pasos_4_cobran_en_orden(self):
        c = calendario_del_mes(PLAN, 2027, 1)
        self.assertEqual([p["tipo"] for p in c], ["aviso_previo", "aviso_vispera", "cobro_dia", "reintento_tarde",
                                                   "reintento_siguiente", "ultimo_aviso", "escalar_colegio"])
        self.assertEqual(sum(1 for p in c if p["cobra"]), 4)
        self.assertTrue(all(i == 0 or p["en"] > c[i - 1]["en"] for i, p in enumerate(c)))

    def test_sin_codi_activo_entra_primero_el_agente_de_adopcion(self):
        c = calendario_del_mes({**PLAN, "codiActivo": False}, 2027, 1)
        self.assertEqual(c[0]["tipo"], "adopcion")
        self.assertEqual(iso(c[0]["en"]), "2026-12-31T16:00:00.000Z")  # cruza de mes y año

    def test_el_dia_de_pago_a_las_9_00_toca_el_push_y_whatsapp(self):
        ahora = instante_cdmx(2027, 1, 5, 9) + 60
        p = pasos_pendientes(PLAN, 2027, 1, {"pagado": False, "hechos": ["aviso_previo", "aviso_vispera"]}, ahora)
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["tipo"], "cobro_dia")
        self.assertEqual(p[0]["medios"], ["push", "whatsapp"])

    def test_si_ya_pago_no_hace_nada_ni_programa_alarma(self):
        ahora = instante_cdmx(2027, 1, 6, 9)
        self.assertEqual(pasos_pendientes(PLAN, 2027, 1, {"pagado": True, "hechos": ["cobro_dia"]}, ahora), [])
        self.assertIsNone(proxima_alarma(PLAN, 2027, 1, {"pagado": True, "hechos": []}, ahora))

    def test_alarma_atrasada_solo_ejecuta_el_paso_mas_reciente(self):
        ahora = instante_cdmx(2027, 1, 6, 10)
        p = pasos_pendientes(PLAN, 2027, 1, {"pagado": False, "hechos": []}, ahora)
        self.assertEqual([x["tipo"] for x in p], ["reintento_siguiente"])

    def test_proxima_alarma_es_el_siguiente_paso_no_hecho(self):
        ahora = instante_cdmx(2027, 1, 5, 9) + 60
        self.assertEqual(proxima_alarma(PLAN, 2027, 1, {"pagado": False, "hechos": ["cobro_dia"]}, ahora),
                         instante_cdmx(2027, 1, 5, 18))

    def test_descuento_por_pronto_pago_solo_el_dia_de_pago(self):
        self.assertEqual(monto_del_paso(PLAN, "cobro_dia"), 4700)
        self.assertEqual(monto_del_paso(PLAN, "reintento_tarde"), 4700)
        self.assertEqual(monto_del_paso(PLAN, "reintento_siguiente"), 4850)

    def test_mensajes_dicen_monto_alumno_y_nunca_el_celular(self):
        m = mensaje_paso(PLAN, "aviso_previo", 1)
        self.assertIn("Sofía", m)
        self.assertIn("enero", m)
        self.assertIn("4,850.00", m)
        self.assertNotIn(PLAN["celular"], m)
        self.assertIn("colegio hable", mensaje_paso(PLAN, "escalar_colegio", 1))

    def test_valida_el_plan(self):
        for malo in ({**PLAN, "diaDePago": 31}, {**PLAN, "montoMXN": 0}, {**PLAN, "descuentoProntoPagoMXN": 5000}):
            with self.assertRaises(ValueError):
                validar_plan(malo)


if __name__ == "__main__":
    unittest.main()
