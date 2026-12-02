"""Paridad con test/agenda-cobranza.test.ts (10 casos)."""

import unittest

from _base import sys  # noqa: F401
from inscrito.agenda_cobranza import (
    activar_codi,
    avanzar,
    ejecutar,
    marcar_pagada,
    nueva_colegiatura,
    publica,
    resumen,
    siguiente_paso,
)
from inscrito.cobranza import instante_cdmx

PLAN = {"familiaId": "fam-navarro", "alumno": "Sofía", "celular": "5500000042", "montoMXN": 4850, "diaDePago": 5,
        "descuentoProntoPagoMXN": 150, "codiActivo": True,
        # Con CoDi activo Y el sí de la familia, todo igual que antes (Reglas §7.3 b: test_consentimiento.py).
        "aceptoCobroCodi": True, "aceptoEn": 1_795_190_400}


class EjecutorFalso:
    def __init__(self):
        self.llamadas, self._n = [], 1000000

    def cobrar(self, _c, paso, monto_mxn):
        self.llamadas.append({"tipo": paso["tipo"], "monto": monto_mxn})
        self._n += 1
        return {"referencia": str(self._n - 1)}


def tres_pasos(e):
    c = nueva_colegiatura(PLAN, 2027, 1)
    for _ in range(3):
        c = avanzar(c, e)["colegiatura"]
    return c


class PruebasAgendaCobranza(unittest.TestCase):
    def test_arranca_antes_del_primer_aviso_y_el_id_lleva_familia_y_mes(self):
        c = nueva_colegiatura(PLAN, 2027, 1)
        self.assertEqual(c["id"], "fam-navarro-2027-01")
        self.assertEqual(siguiente_paso(c)["tipo"], "aviso_previo")
        self.assertLess(c["reloj"], instante_cdmx(2027, 1, 2, 10))

    def test_sin_codi_el_primer_paso_es_el_agente_de_adopcion_al_activarlo_se_salta(self):
        c = nueva_colegiatura({**PLAN, "codiActivo": False}, 2027, 1)
        self.assertEqual(siguiente_paso(c)["tipo"], "adopcion")
        self.assertEqual(siguiente_paso(activar_codi(c))["tipo"], "aviso_previo")

    def test_los_avisos_no_cobran_el_dia_de_pago_manda_push_codi_con_el_descuento(self):
        e = EjecutorFalso()
        c = tres_pasos(e)
        self.assertEqual(c["hechos"], ["aviso_previo", "aviso_vispera", "cobro_dia"])
        self.assertEqual(e.llamadas, [{"tipo": "cobro_dia", "monto": 4700}])
        self.assertEqual(len(c["cobros"]), 1)
        self.assertIn("Aceptar", c["mensajes"][-1]["texto"])

    def test_si_paga_el_cobro_del_dia_se_detiene(self):
        e = EjecutorFalso()
        c = tres_pasos(e)
        r = marcar_pagada(c, c["cobros"][0]["referencia"], 4700, instante_cdmx(2027, 1, 5, 9) + 80)
        self.assertEqual(r["tipo"], "conciliado")
        self.assertEqual(r["colegiatura"]["pagadaCon"], "cobro_dia")
        self.assertIsNone(siguiente_paso(r["colegiatura"]))
        self.assertNotIn("paso", avanzar(r["colegiatura"], e))
        self.assertEqual(len(e.llamadas), 1)
        self.assertEqual(marcar_pagada(r["colegiatura"], c["cobros"][0]["referencia"], 4700, 0)["tipo"], "duplicado")

    def test_el_pago_no_se_concilia_con_otra_referencia_ni_con_otro_monto(self):
        c = tres_pasos(EjecutorFalso())
        self.assertEqual(marcar_pagada(c, "9999999", 4700, 0)["tipo"], "no_coincide")
        self.assertEqual(marcar_pagada(c, c["cobros"][0]["referencia"], 4850, 0)["tipo"], "no_coincide")

    def test_sin_pago_4_cobros_codi_nuevos_y_al_final_pasa_al_colegio(self):
        e = EjecutorFalso()
        c = nueva_colegiatura(PLAN, 2027, 1)
        while siguiente_paso(c):
            c = avanzar(c, e)["colegiatura"]
        self.assertEqual([l["tipo"] for l in e.llamadas], ["cobro_dia", "reintento_tarde", "reintento_siguiente", "ultimo_aviso"])
        self.assertEqual(len({x["referencia"] for x in c["cobros"]}), 4)
        self.assertEqual(c["hechos"][-1], "escalar_colegio")
        self.assertEqual(resumen([c])["paraElColegio"], 1)

    def test_alarma_atrasada_ejecuta_solo_el_paso_mas_reciente_y_no_repite_los_saltados(self):
        e = EjecutorFalso()
        r = ejecutar(nueva_colegiatura(PLAN, 2027, 1), instante_cdmx(2027, 1, 6, 10), e)
        self.assertEqual(r["paso"]["tipo"], "reintento_siguiente")
        self.assertEqual(len(e.llamadas), 1)
        self.assertEqual(siguiente_paso(r["colegiatura"])["tipo"], "ultimo_aviso")

    def test_resumen_familias_con_codi_pagadas_a_la_primera_y_monto_cobrado(self):
        a = tres_pasos(EjecutorFalso())
        r = marcar_pagada(a, a["cobros"][0]["referencia"], 4700, 1)
        self.assertEqual(r["tipo"], "conciliado")
        b = nueva_colegiatura({**PLAN, "familiaId": "fam-ibarra", "codiActivo": False}, 2027, 1)
        self.assertEqual(resumen([r["colegiatura"], b]), {"familias": 2, "conCodi": 1, "pagadas": 1, "pagadasALaPrimera": 1,
                                                         "cobrosCodi": 1, "montoCobradoMXN": 4700, "paraElColegio": 0})

    def test_al_navegador_el_celular_va_enmascarado(self):
        self.assertEqual(publica(nueva_colegiatura(PLAN, 2027, 1))["plan"]["celular"], "••••••42")

    def test_el_aviso_de_la_vispera_dice_el_mismo_monto_que_trae_el_push_del_dia(self):
        e = EjecutorFalso()
        c = tres_pasos(e)
        self.assertIn("$4,700", c["mensajes"][1]["texto"])
        self.assertEqual(e.llamadas[0]["monto"], 4700)


if __name__ == "__main__":
    unittest.main()
