"""Hito «activación» (A): el respaldo sin modelo entiende lo básico por palabras (ia/adopcion.py `_desde_reglas` y
`respaldo`) y contesta con las plantillas de mensajes.py. Sin red y sin llave."""

import re
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito import mensajes
from inscrito.activacion import BANCOS_CODI, LISTA_OFICIAL, PASOS_ACTIVAR, responder_banco
from inscrito.ia import adopcion as ad

COLEGIO = "Colegio Aurora (demo)"


def reglas(texto):
    return ad._desde_reglas(texto)


def plantilla(texto, banco_previo=None):
    return ad.atender(texto, None, 1, COLEGIO, banco_previo)


class PruebasIntencion(unittest.TestCase):
    def caen_en(self, frases, intencion, duda=None):
        for f in frases:
            i = reglas(f)
            self.assertEqual(i["intencion"], intencion, f)
            self.assertIsNone(i["banco"], f)
            if duda:
                self.assertEqual(i["duda"], duda, f)

    def test_duda_seguridad(self):
        self.caen_en(["¿es seguro?", "no sé, ¿es seguro?", "Me da desconfianza", "¿me pueden robar?", "FRAUDE",
                      "¿Es SEGURO???"], "duda", "seguridad")

    def test_duda_costo(self):
        self.caen_en(["¿cobra comisión?", "¿Cuánto cuesta?", "cobra comision"], "duda", "costo")

    def test_duda_que_es(self):
        self.caen_en(["¿qué es CoDi?", "¿Para qué sirve?", "que es codi"], "duda", "que_es")

    def test_duda_datos(self):
        self.caen_en(["¿qué datos me piden?", "Que datos me piden"], "duda", "datos")

    def test_atorado(self):
        self.caen_en(["no me sale", "No encuentro", "no veo la opción", "me marca error", "no me llega el código",
                      "NO ME SALE!!"], "atorado")

    def test_atorado_con_paso_solo_si_el_texto_lo_deja_claro(self):
        casos = {"no veo la opción": 1, "no encuentro la sección de CoDi": 1, "no me llega el código": 3,
                 "me pide aceptar los términos y no me deja activar": 2, "no me deja elegir la cuenta": 4,
                 "no encuentro": 1, "no me sale": None, "me marca error": None, "no me deja": None}
        for f, paso in casos.items():
            self.assertEqual(reglas(f)["paso"], paso, f)
        self.assertTrue(all(1 <= p <= len(PASOS_ACTIVAR) for p in casos.values() if p))

    def test_no_quiere(self):
        self.caen_en(["ya no quiero", "No me interesa", "mejor no", "prefiero transferencia", "Prefiero tarjeta",
                      "prefiero pagar en efectivo"], "no_quiere")

    def test_un_banco_reconocido_manda_sobre_lo_demas(self):
        self.assertEqual(reglas("Tengo Banorte"), {"banco": "Banorte", "paso": None, "duda": None, "intencion": "dice_banco"})
        self.assertEqual(reglas("tengo Banorte pero no veo la opción"),
                         {"banco": "Banorte", "paso": 1, "duda": None, "intencion": "atorado"})
        self.assertEqual(reglas("tengo BBVA, ¿es seguro?")["intencion"], "dice_banco")
        self.assertEqual(reglas("ya no quiero esperar, tengo BBVA")["intencion"], "dice_banco")
        r = plantilla("ya no quiero, tengo BBVA")
        self.assertEqual((r["paso"], r["banco"]), ("activar", "BBVA"))

    def test_palabras_comunes_no_son_un_banco(self):
        # «dónde» no es Dondé Banco ni «hey» es Hey Banco; dos bancos a la vez no se adivinan.
        self.assertIsNone(reglas("no encuentro dónde está")["banco"])
        self.assertIsNone(reglas("hey, no me sale")["banco"])
        self.assertIsNone(reglas("no sé si tengo Bancomer o Santander")["banco"])
        self.assertEqual(reglas("Dondé Banco")["banco"], "Dondé Banco")
        self.assertEqual(reglas("tengo Hey Banco")["banco"], "Hey Banco")
        self.assertEqual(reglas("uso hey")["banco"], "Hey Banco")

    def test_otro(self):
        self.caen_en(["mi banco es Banco Patito", "márcame al 55 0000 0042", "ok"], "otro")

    def test_la_duda_es_del_catalogo_cerrado(self):
        for f in ("¿es seguro?", "¿cuánto cuesta?", "¿qué es CoDi?", "¿qué datos me piden?", "hola", "no me sale"):
            self.assertIn(reglas(f)["duda"], (*ad.DUDAS_CATALOGO, None), f)
        self.assertEqual(set(ad.DUDAS_CATALOGO), {"seguridad", "costo", "que_es", "datos"})


class PruebasPlantillas(unittest.TestCase):
    def test_seguridad_contesta_y_retoma_el_paso(self):
        r = plantilla("¿es seguro?")
        self.assertTrue(r["mensaje"].startswith(mensajes.DUDA_SEGURIDAD))
        self.assertEqual(r["paso"], "preguntar_banco")
        self.assertIn("¿Con qué banco pagas", r["mensaje"])
        for hecho in ("app de tu banco", "contraseña", "datos bancarios", "Banco de México", "comisión"):
            self.assertIn(hecho, mensajes.DUDA_SEGURIDAD)

    def test_es_seguro_con_banco_previo_contesta_la_duda_y_sigue_con_ese_banco(self):
        r = plantilla("no sé, ¿es seguro?", "Banorte")
        banorte = responder_banco("Banorte", 1)
        self.assertEqual(r["mensaje"], f"{mensajes.DUDA_SEGURIDAD}\n\n{banorte['mensaje']}")
        self.assertEqual((r["paso"], r["banco"], r["cobroPruebaMXN"]), ("activar", "Banorte", 1))
        self.assertEqual(r["interpretacion"]["duda"], "seguridad")

    def test_costo_y_que_es_dos_renglones_y_retoma(self):
        for texto, duda in (("¿cobra comisión?", mensajes.DUDA_COSTO), ("¿qué es CoDi?", mensajes.DUDA_QUE_ES)):
            self.assertEqual(len(duda.split("\n")), 2)
            r = plantilla(texto)
            self.assertTrue(r["mensaje"].startswith(duda))
            self.assertEqual(r["paso"], "preguntar_banco")

    def test_atorado_con_banco_da_la_ayuda_del_paso_de_ese_banco(self):
        banorte = next(b for b in BANCOS_CODI if b["nombre"] == "Banorte")
        r = plantilla("tengo Banorte pero no veo la opción")
        self.assertEqual((r["paso"], r["banco"]), ("activar", "Banorte"))
        self.assertIn(f"paso 1 en Banorte: {PASOS_ACTIVAR[0]}", r["mensaje"])
        self.assertIn(mensajes.AYUDA_PASO[1], r["mensaje"])
        self.assertIn(banorte["ayuda"], r["mensaje"])
        self.assertNotIn("cobroPruebaMXN", r)
        # con el banco que ya había dicho
        r = plantilla("no me llega el código", "BBVA")
        self.assertIn("paso 3 en BBVA", r["mensaje"])

    def test_atorado_sin_saber_el_paso_da_los_cuatro_pasos(self):
        r = plantilla("no me sale", "Santander")
        for p in PASOS_ACTIVAR:
            self.assertIn(p, r["mensaje"])
        self.assertIn("Santander", r["mensaje"])

    def test_atorado_con_un_banco_que_no_paga_sigue_lo_que_dice_ese_banco(self):
        self.assertEqual(plantilla("tengo intercam y no me sale")["mensaje"], responder_banco("intercam", 1)["mensaje"])

    def test_atorado_sin_banco_pregunta_el_banco_para_darle_los_pasos(self):
        r = plantilla("no me sale")
        self.assertEqual(r["paso"], "preguntar_banco")
        self.assertIn("pasos exactos", r["mensaje"])
        self.assertIn(LISTA_OFICIAL, r["mensaje"])

    def test_ya_no_quiero_no_vuelve_a_preguntar_el_banco(self):
        for texto, previo in (("ya no quiero", None), ("ya no quiero", "Banorte"), ("prefiero transferencia", "BBVA")):
            r = plantilla(texto, previo)
            self.assertEqual(r["paso"], "no_quiere")
            self.assertEqual(r["mensaje"], mensajes.NO_QUIERE)
            self.assertNotIn("banco", r["mensaje"].lower())
            self.assertNotIn("cobroPruebaMXN", r)
        self.assertIn("liga de pago", mensajes.NO_QUIERE)
        self.assertIn("tu lugar", mensajes.NO_QUIERE)

    def test_ninguna_plantilla_nueva_trae_dinero_seis_digitos_ni_ligas_ajenas(self):
        nuevas = [*mensajes.DUDAS.values(), mensajes.PREGUNTA_BANCO_TRAS_DUDA, mensajes.ATORADO_SIN_BANCO,
                  *mensajes.AYUDA_PASO.values(), mensajes.ATORADO_PASO, mensajes.ATORADO_TODOS,
                  mensajes.ATORADO_CIERRE_PASO, mensajes.ATORADO_CIERRE_TODOS, mensajes.NO_QUIERE]
        url = re.compile(r"https?://\S+|www\.\S+|\b[\w-]+\.(?:com|mx|org|net|io|app|inc|gob)\b")
        for t in nuevas:
            self.assertNotRegex(t, r"\$|\b(?:mxn|pesos?|usd)\b", t)
            self.assertNotRegex(t, r"\d(?:[\s.\-]?\d){5,}", t)
            self.assertEqual(url.findall(t), [], t)
        # Ya llenas: solo la lista oficial de Banxico o la guía del banco (BANCOS_CODI), las dos que pone el código.
        permitidas = {LISTA_OFICIAL, *(b["ayuda"] for b in BANCOS_CODI)}
        for texto, previo in (("¿es seguro?", None), ("¿cobra comisión?", None), ("¿qué datos me piden?", None),
                              ("no me sale", None), ("no me sale", "BBVA"), ("no veo la opción", "Banorte"),
                              ("no me llega el código", "HSBC"), ("ya no quiero", None)):
            m = plantilla(texto, previo)["mensaje"]
            self.assertTrue(set(re.findall(r"https?://\S+", m)) <= permitidas, m)
            self.assertNotRegex(m, r"\$", m)
            self.assertNotRegex(m, r"\d(?:[\s.\-]?\d){5,}", m)

    def test_con_grok_el_camino_no_cambia_y_la_fuente_sigue_siendo_plantilla_sin_llave(self):
        r = plantilla("¿es seguro?")
        self.assertEqual(r["fuente"], "plantilla")
        self.assertEqual(r["interpretacion"], {"banco": None, "paso": None, "duda": "seguridad", "intencion": "duda"})


class PruebasConGrok(unittest.TestCase):
    def test_con_grok_no_quiere_lo_decide_el_codigo_y_no_se_le_vuelve_a_preguntar_el_banco(self):
        from test_ia_adopcion import GrokFalso, atender, interp, redaccion  # noqa: PLC0415

        t = GrokFalso(interp(None, None, None, "no_quiere"), redaccion("Va, lo respeto. Tu lugar queda igual."))
        r = atender("la neta no me late", t, banco_previo="Banorte")
        self.assertEqual((r["fuente"], r["paso"]), ("grok", "no_quiere"))
        self.assertNotIn("cobroPruebaMXN", r)
        self.assertNotIn("monto", t.usuario(1)["marcadores"])
        self.assertIsNone(t.usuario(1)["banco"])


if __name__ == "__main__":
    unittest.main()
