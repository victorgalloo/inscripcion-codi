"""Hito «activación» (B): el embudo de adopción por familia (embudo.py, tablero.py y /api/demo/adopcion/*).
contactada → activando → registrada → primer_cobro, y aparte no_quiere. Las transiciones las decide el código.
Sin red ni AWS: CoDi simulado, DynamoDB en memoria, sin llave de Grok."""

import json
import re
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito import api, embudo
from inscrito.activacion import mensaje_tras_prueba
from inscrito.almacen import TablaMemoria
from inscrito.ia import adopcion as ad
from inscrito.mensajes import CAMPANA_PRIMERO, CAMPANA_RECORDATORIO, CONSENTIMIENTO_SI, NO_QUIERE
from inscrito.tablero import Tablero
from test_api import SECRETO, Reloj, evento
from test_tablero import TablaConIntruso

ESCUELA = "demo-embudo12345"
COLEGIO = "Colegio Aurora (demo)"
EN = 1_800_000_000


def plantilla(texto, banco):
    return ad.atender(texto, None, 1, COLEGIO, banco)


def ficha_contactada(alumno="Ana"):
    return embudo.contactar(embudo.nueva_ficha("fam-x", "Familia X", alumno, "5500000099"), COLEGIO, EN)


def responder(f, texto):
    return embudo.responder(f, texto, EN, plantilla)


class PruebasTransiciones(unittest.TestCase):
    def test_contactada_al_salir_el_primer_mensaje_de_la_campana(self):
        f = embudo.nueva_ficha("fam-x", "Familia X", "Ana", "5500000099")
        self.assertIsNone(f["etapa"])
        f = embudo.contactar(f, COLEGIO, EN)
        self.assertEqual((f["etapa"], f["agente"]), ("contactada", "campana"))
        self.assertEqual(f["conversacion"], [{"de": "agente", "agente": "campana", "fuente": "plantilla", "en": EN,
                                              "texto": CAMPANA_PRIMERO.format(colegio=COLEGIO, alumno="Ana")}])
        with self.assertRaises(ValueError):
            embudo.contactar(f, COLEGIO, EN)

    def test_activando_cuando_dice_un_banco_con_codi(self):
        f, s = responder(ficha_contactada(), "Tengo Banorte")
        self.assertEqual((f["etapa"], f["banco"], f["agente"], s["agente"]), ("activando", "Banorte", "seguimiento", "seguimiento"))

    def test_activando_cuando_pide_ayuda_con_un_paso(self):
        f, s = responder(ficha_contactada(), "no me llega el código")
        self.assertEqual((f["etapa"], f["pasoAtorado"], f["agente"]), ("activando", 3, "soporte"))
        self.assertIsNone(f["banco"])

    def test_un_banco_que_no_paga_o_una_duda_no_la_pasan_a_activando(self):
        f, _ = responder(ficha_contactada(), "tengo intercam")
        self.assertEqual((f["etapa"], f["banco"]), ("contactada", "Intercam"))
        f, s = responder(ficha_contactada(), "¿es seguro?")
        self.assertEqual((f["etapa"], f["duda"], s["agente"]), ("contactada", "seguridad", "soporte"))

    def test_registrada_al_pagar_el_cobro_de_prueba_y_se_hace_la_pregunta_del_si(self):
        f, _ = responder(ficha_contactada(), "Tengo BBVA")
        f, s = embudo.resultado_prueba(f, "pagado", EN)
        self.assertEqual((f["etapa"], f["pregunta"], s["pregunta"]), ("registrada", "aceptoCobroCodi", "aceptoCobroCodi"))
        self.assertEqual(s["mensaje"], mensaje_tras_prueba("pagado"))
        self.assertIsNone(f["aceptoCobroCodi"])  # el cobro de prueba pagado no es un sí
        f, s = responder(f, "Sí")
        self.assertEqual((s["consentimiento"], f["aceptoCobroCodi"], s["mensaje"]), ("si", True, CONSENTIMIENTO_SI))

    def test_cobro_de_prueba_rechazado_o_sin_banco(self):
        f, _ = responder(ficha_contactada(), "Tengo BBVA")
        f, s = embudo.resultado_prueba(f, "rechazado", EN)
        self.assertEqual((f["etapa"], s["agente"]), ("activando", "soporte"))
        for g in (ficha_contactada(), responder(ficha_contactada(), "no me sale")[0],
                  responder(ficha_contactada(), "tengo intercam")[0]):
            with self.assertRaises(ValueError):
                embudo.resultado_prueba(g, "pagado", EN)

    def test_primer_cobro_no_se_alcanza_sin_consentimiento(self):
        f, _ = responder(ficha_contactada(), "Tengo BBVA")
        f, _ = embudo.resultado_prueba(f, "pagado", EN)
        self.assertEqual(embudo.primer_cobro(f, False, EN)["etapa"], "registrada")
        f, s = responder(f, "No")
        self.assertEqual((s["consentimiento"], f["aceptoCobroCodi"]), ("no", False))
        self.assertEqual(embudo.primer_cobro(f, False, EN)["etapa"], "registrada")
        self.assertEqual(embudo.primer_cobro(ficha_contactada(), True, EN)["etapa"], "contactada")
        self.assertEqual(embudo.primer_cobro(f, True, EN)["etapa"], "primer_cobro")

    def test_no_quiere_cuando_lo_dice(self):
        for texto in ("ya no quiero", "prefiero transferencia", "No me interesa"):
            f, s = responder(responder(ficha_contactada(), "Tengo Banorte")[0], texto)
            self.assertEqual((f["etapa"], f["agente"], s["mensaje"]), ("no_quiere", None, NO_QUIERE), texto)

    def test_no_quiere_no_recibe_mas_mensajes_al_avanzar(self):
        f, _ = responder(ficha_contactada(), "ya no quiero")
        n = len(f["conversacion"])
        for _ in range(5):
            f, s = embudo.avanzar(f, EN)
            self.assertIsNone(s["mensaje"])
        self.assertEqual(len(f["conversacion"]), n)

    def test_campana_manda_dos_recordatorios_a_quien_no_contesta(self):
        f = ficha_contactada()
        mensajes = []
        for _ in range(4):
            f, s = embudo.avanzar(f, EN)
            mensajes.append((s["agente"], s["mensaje"]))
        self.assertEqual(mensajes, [("campana", CAMPANA_RECORDATORIO)] * 2 + [(None, None)] * 2)
        self.assertIn("le toca al colegio", embudo.siguiente(f))

    def test_seguimiento_lleva_su_banco_y_su_paso(self):
        f, _ = responder(responder(ficha_contactada(), "Tengo Banorte")[0], "no veo la opción")
        f, s = embudo.avanzar(f, EN)
        self.assertEqual(s["agente"], "seguimiento")
        self.assertIn("paso 1 en Banorte", s["mensaje"])
        f, _ = responder(ficha_contactada(), "Tengo HSBC")
        self.assertIn("HSBC", embudo.avanzar(f, EN)[1]["mensaje"])

    def test_registrada_que_ya_no_quiere_el_cobro_por_codi_retira_su_si(self):
        f, _ = responder(ficha_contactada(), "Tengo BBVA")
        f, _ = embudo.resultado_prueba(f, "pagado", EN)
        f, _ = responder(f, "Sí")
        f, s = responder(f, "Ya no quiero el cobro por CoDi")
        self.assertEqual((f["etapa"], s["consentimiento"], f["aceptoCobroCodi"]), ("registrada", "retira", False))
        # «no me sale» de una registrada no es un «no»
        g, _ = embudo.resultado_prueba(responder(ficha_contactada(), "Tengo BBVA")[0], "pagado", EN)
        self.assertNotIn("consentimiento", responder(g, "no me sale")[1])

    def test_embudo_acumulado(self):
        a = ficha_contactada()
        b, _ = responder(ficha_contactada(), "Tengo BBVA")
        c, _ = embudo.resultado_prueba(b, "pagado", EN)
        d = embudo.primer_cobro(responder(c, "Sí")[0], True, EN)
        e, _ = responder(b, "ya no quiero")
        self.assertEqual(embudo.embudo([a, b, c, d, e]),
                         {"contactadas": 5, "activando": 4, "registradas": 2, "primerCobro": 1, "noQuieren": 1})

    def test_lo_que_escribe_la_familia_se_guarda_sin_numeros_largos(self):
        f, _ = responder(ficha_contactada(), "márcame al 55 0000 0042 o al 5500000042")
        self.assertEqual(f["conversacion"][1]["texto"], "márcame al •• •••• ••42 o al •• •••• ••42")


class PruebasRutas(unittest.TestCase):
    def setUp(self):
        self.reloj = Reloj()
        self.tabla = TablaConIntruso()
        self.env = {"PAGOS_PROVEEDOR": "mock", "CODI_WEBHOOK_SECRET": SECRETO}
        self.app = api.App(self.tabla, self.env, ahora_ms=self.reloj)

    def llamar(self, ruta, cuerpo=None, metodo="POST"):
        if metodo == "POST":
            cuerpo = {"escuela": ESCUELA, **(cuerpo or {})}
        r = self.app.manejar(evento(metodo, ruta, cuerpo, consulta=f"escuela={ESCUELA}" if metodo == "GET" else ""))
        return r["statusCode"], json.loads(r["body"]), r["body"]

    def tablero(self):
        return self.llamar("/api/tablero", metodo="GET")[1]

    def ficha(self, fid):
        return next(f for f in self.tablero()["adopcion"]["familias"] if f["familiaId"] == fid)

    def colegiatura(self, fid):
        return next(c for c in self.tablero()["colegiaturas"] if c["plan"]["familiaId"] == fid)

    def iniciar(self):
        status, r, _ = self.llamar("/api/demo/adopcion/iniciar")
        self.assertEqual(status, 200, r)
        return r["adopcion"]

    def test_familias_de_ejemplo_una_por_etapa_ficticias(self):
        a = self.iniciar()
        fs = a["familias"]
        self.assertEqual(len(fs), 6)
        self.assertEqual({f["etapa"] for f in fs}, set(embudo.ETAPAS))
        self.assertTrue(any(f["etapa"] == "activando" and f["pasoAtorado"] for f in fs))
        self.assertEqual(a["embudo"], {"contactadas": 6, "activando": 4, "registradas": 3, "primerCobro": 1, "noQuieren": 1})
        self.assertTrue({f["familiaId"] for f in fs} >= {"fam-navarro", "fam-ibarra", "fam-salas"})
        self.assertTrue(all(f["celular"].startswith("••") for f in fs))
        self.assertTrue(all(re.fullmatch(r"55000000\d\d", cel) for _, _, _, cel, _ in embudo.FAMILIAS_DEMO))
        crudo = json.dumps(self.tablero(), ensure_ascii=False)
        self.assertNotRegex(crudo, r"\b\d{18}\b")  # ninguna CLABE
        self.assertIn(COLEGIO, json.dumps(fs, ensure_ascii=False))
        # la conversación previa existe y cada mensaje dice de quién es
        for f in fs:
            self.assertGreaterEqual(len(f["conversacion"]), 1)
            for m in f["conversacion"]:
                self.assertIn(m["de"], ("familia", "agente"))
                if m["de"] == "agente":
                    self.assertIn(m["agente"], embudo.AGENTES)

    def test_respuesta_devuelve_ficha_interpretacion_mensaje_fuente_agente_y_embudo(self):
        self.iniciar()
        status, r, _ = self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-quintero", "texto": "Tengo Banorte"})
        self.assertEqual(status, 200, r)
        self.assertTrue({"ficha", "interpretacion", "mensaje", "fuente", "agente", "embudo"} <= set(r))
        self.assertEqual((r["ficha"]["etapa"], r["fuente"], r["agente"]), ("activando", "plantilla", "seguimiento"))
        self.assertEqual(r["interpretacion"]["banco"], "Banorte")
        self.assertEqual(r["embudo"]["activando"], 5)
        self.assertEqual(r["ficha"]["conversacion"][-2:], [
            {"de": "familia", "texto": "Tengo Banorte", "en": EN_S(self)},
            {"de": "agente", "agente": "seguimiento", "fuente": "plantilla", "texto": r["mensaje"], "en": EN_S(self)}])

    def test_usa_el_banco_que_ya_dijo(self):
        self.iniciar()
        _, r, _ = self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-ibarra", "texto": "¿Es seguro?"})
        self.assertIn("Banorte", r["mensaje"])
        self.assertEqual((r["interpretacion"]["duda"], r["agente"]), ("seguridad", "soporte"))

    def test_registrarse_activa_codi_en_su_plan_y_su_si_lo_acepta(self):
        self.iniciar()
        self.assertFalse(self.colegiatura("fam-ibarra")["plan"]["codiActivo"])
        status, r, _ = self.llamar("/api/demo/adopcion/prueba", {"familiaId": "fam-ibarra", "resultado": "pagado"})
        self.assertEqual((status, r["ficha"]["etapa"], r["pregunta"]), (200, "registrada", "aceptoCobroCodi"))
        plan = self.colegiatura("fam-ibarra")["plan"]
        self.assertEqual((plan["codiActivo"], plan["aceptoCobroCodi"]), (True, False))
        _, r, _ = self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-ibarra", "texto": "Sí"})
        self.assertEqual(r["ficha"]["aceptoCobroCodi"], True)
        self.assertTrue(self.colegiatura("fam-ibarra")["plan"]["aceptoCobroCodi"])
        _, r, _ = self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-ibarra", "texto": "ya no quiero el cobro por CoDi"})
        plan = self.colegiatura("fam-ibarra")["plan"]
        self.assertEqual((plan["aceptoCobroCodi"], "retiroEn" in plan), (False, True))

    def pagar_primera_colegiatura(self, fid, qr=False):
        cid = self.colegiatura(fid)["id"]
        for _ in range(3):  # aviso previo, víspera y día de pago
            self.llamar("/api/demo/colegiatura/avanzar", {"colegiaturaId": cid})
        if qr:
            self.assertEqual(self.llamar("/api/demo/colegiatura/qr", {"colegiaturaId": cid})[0], 200)
        status, r, _ = self.llamar("/api/demo/colegiatura/aceptar", {"colegiaturaId": cid})
        self.assertEqual((status, r["webhook"]["cuerpo"]["resultado"]["tipo"]), (200, "conciliado"), r)

    def test_primer_cobro_cuando_acepto_y_se_concilio_su_primera_colegiatura(self):
        self.iniciar()
        self.llamar("/api/demo/adopcion/prueba", {"familiaId": "fam-ibarra", "resultado": "pagado"})
        self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-ibarra", "texto": "Sí"})
        self.pagar_primera_colegiatura("fam-ibarra")
        self.assertEqual(self.ficha("fam-ibarra")["etapa"], "primer_cobro")
        self.assertEqual(self.tablero()["adopcion"]["embudo"]["primerCobro"], 2)

    def test_primer_cobro_no_se_alcanza_sin_consentimiento_aunque_pague(self):
        self.iniciar()
        self.llamar("/api/demo/adopcion/prueba", {"familiaId": "fam-ibarra", "resultado": "pagado"})
        self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-ibarra", "texto": "No"})
        self.pagar_primera_colegiatura("fam-ibarra", qr=True)
        self.assertEqual(self.ficha("fam-ibarra")["etapa"], "registrada")
        # y si retira el sí en Colegiaturas, la ficha lo refleja y su pago tampoco cuenta
        cid = self.colegiatura("fam-navarro")["id"]
        self.llamar("/api/demo/colegiatura/consentimiento", {"colegiaturaId": cid, "texto": "Ya no quiero el cobro por CoDi"})
        self.assertFalse(self.ficha("fam-navarro")["aceptoCobroCodi"])
        self.pagar_primera_colegiatura("fam-navarro", qr=True)
        self.assertEqual(self.ficha("fam-navarro")["etapa"], "registrada")

    def test_no_quiere_no_recibe_mas_mensajes_al_avanzar(self):
        self.iniciar()
        antes = self.ficha("fam-rendon")["conversacion"]
        _, r, _ = self.llamar("/api/demo/adopcion/avanzar", {"familiaId": "fam-rendon"})
        self.assertIsNone(r["mensaje"])
        self.assertEqual(r["ficha"]["conversacion"], antes)

    def test_avanzar_corre_el_siguiente_paso_del_agente(self):
        self.iniciar()
        _, r, _ = self.llamar("/api/demo/adopcion/avanzar", {"familiaId": "fam-quintero"})
        self.assertEqual((r["agente"], r["mensaje"]), ("campana", CAMPANA_RECORDATORIO))
        _, r, _ = self.llamar("/api/demo/adopcion/avanzar", {"familiaId": "fam-ibarra"})
        self.assertEqual(r["agente"], "seguimiento")
        self.assertIn("paso 1", r["mensaje"])

    def test_dos_respuestas_a_la_vez_no_pierden_mensajes(self):
        self.iniciar()
        otra_lambda = api.App(self.tabla, self.env, ahora_ms=self.reloj)
        segunda = {}
        self.tabla.intruso = lambda: segunda.update(json.loads(otra_lambda.manejar(evento(
            "POST", "/api/demo/adopcion/respuesta",
            {"escuela": ESCUELA, "familiaId": "fam-quintero", "texto": "¿Es seguro?"}))["body"]))
        _, r, _ = self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-quintero", "texto": "Tengo BBVA"})
        self.assertEqual(self.tabla.fallidas, 1)  # la primera perdió la escritura condicional y repitió
        textos = [m["texto"] for m in self.ficha("fam-quintero")["conversacion"] if m["de"] == "familia"]
        self.assertEqual(sorted(textos), ["Tengo BBVA", "¿Es seguro?"])
        self.assertEqual(len(self.ficha("fam-quintero")["conversacion"]), 5)
        self.assertEqual(self.ficha("fam-quintero")["etapa"], "activando")

    def test_el_agente_se_llama_una_vez_aunque_se_repita_la_escritura(self):
        llamadas = []
        t = Tablero(self.tabla, ESCUELA, self.env, ahora_ms=self.reloj)
        t.iniciar_adopcion(2027, 1, plantilla)
        self.tabla.intruso = lambda: Tablero(self.tabla, ESCUELA, self.env, ahora_ms=self.reloj).anotar("crm", "x", True)
        t.respuesta_adopcion("fam-quintero", "Tengo BBVA", lambda tx, b: llamadas.append(tx) or plantilla(tx, b))
        self.assertEqual((self.tabla.fallidas, llamadas), (1, ["Tengo BBVA"]))

    def test_las_rutas_responden_403_fuera_de_modo_simulado(self):
        app = api.App(TablaMemoria(), {"PAGOS_PROVEEDOR": "pey", "PEY_API_KEY": "x"}, ahora_ms=self.reloj)
        for ruta in ("iniciar", "respuesta", "prueba", "avanzar"):
            r = app.manejar(evento("POST", f"/api/demo/adopcion/{ruta}",
                                   {"escuela": ESCUELA, "familiaId": "fam-ibarra", "texto": "hola", "resultado": "pagado"}))
            self.assertEqual(r["statusCode"], 403, ruta)

    def test_errores_de_la_ruta(self):
        self.iniciar()
        self.assertEqual(self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "nadie", "texto": "hola"})[0], 404)
        self.assertEqual(self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-ibarra", "texto": " "})[0], 400)
        self.assertEqual(self.llamar("/api/demo/adopcion/respuesta", {"texto": "hola"})[0], 400)
        self.assertEqual(self.llamar("/api/demo/adopcion/prueba", {"familiaId": "fam-ibarra", "resultado": "x"})[0], 400)
        self.assertEqual(self.llamar("/api/demo/adopcion/prueba", {"familiaId": "fam-quintero", "resultado": "pagado"})[0], 409)
        self.assertEqual(self.llamar("/api/demo/adopcion/otra", {"familiaId": "fam-ibarra"})[0], 404)

    def test_el_celular_nunca_sale_completo(self):
        self.iniciar()
        _, r, crudo1 = self.llamar("/api/demo/adopcion/respuesta", {"familiaId": "fam-ibarra", "texto": "márcame al 55 0000 0042"})
        _, _, crudo2 = self.llamar("/api/tablero", metodo="GET")
        for crudo in (crudo1, crudo2):
            for _, _, _, cel, _ in embudo.FAMILIAS_DEMO:
                self.assertNotIn(cel, crudo)
            self.assertNotRegex(crudo, r"55 ?0000 ?00\d\d")
        self.assertEqual(r["ficha"]["celular"], "•• •••• ••12")

    def test_iniciar_la_demo_conserva_el_embudo(self):
        self.iniciar()
        self.llamar("/api/demo/iniciar", {"reiniciar": True})
        self.assertEqual(len(self.tablero()["adopcion"]["familias"]), 6)

    def test_el_tablero_trae_el_bloque_adopcion_aunque_este_vacio(self):
        self.assertEqual(self.tablero()["adopcion"],
                         {"embudo": {"contactadas": 0, "activando": 0, "registradas": 0, "primerCobro": 0, "noQuieren": 0},
                          "familias": []})


def EN_S(prueba):  # noqa: N802 — el instante (s) del reloj de la prueba
    return prueba.reloj() // 1000


if __name__ == "__main__":
    unittest.main()
