"""Hito 7 · «Equipo» (equipo.py y GET /api/equipo): qué hace cada agente, armado solo con lo que guarda el tablero.
Sin red ni AWS: CoDi simulado, DynamoDB en memoria, sin llave de Grok (las familias contestan con las reglas)."""

import json
import re
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito import api, embudo, equipo
from inscrito.almacen import SK_TABLERO, TablaMemoria
from inscrito.demo import CELULAR_DEMO
from inscrito.embudo import FAMILIAS_DEMO
from inscrito.ia import adopcion as ad
from test_api import SECRETO, Reloj, evento

ESCUELA = "demo-equipo123456"
COLEGIO = "Colegio Aurora (demo)"
EN = 1_800_000_000
COLUMNAS = {"trabajando", "esperando", "atorado", "necesita_persona"}
LEJOS_MS = (equipo.VENTANA_TRABAJANDO_S + 1) * 1000


def plantilla(texto, banco):
    return ad.atender(texto, None, 1, COLEGIO, banco)


def ficha(fid, familia, *guion, en=EN):
    """Una ficha llevada por las MISMAS funciones del embudo (como fichas_de_ejemplo)."""
    f = embudo.contactar(embudo.nueva_ficha(fid, familia, "Ana", "5500000099"), COLEGIO, en)
    for paso in guion:
        if paso == "pagado":
            f, _ = embudo.resultado_prueba(f, "pagado", en)
        elif paso == "primer_cobro":
            f = embudo.primer_cobro(f, True, en)
        elif paso == "avanzar":
            f, _ = embudo.avanzar(f, en)
        else:
            f, _ = embudo.responder(f, paso, en, plantilla)
    return f


def tablero(**kw):
    return {"escuela": ESCUELA, "leads": [], "contactos": [], "bitacora": [], "colegiaturas": [], "webhooks": [],
            "celulares": {}, "flowTokens": {}, "adopcion": [], **kw}


def agente(r, id_):
    return next(a for a in r["agentes"] if a["id"] == id_)


class PruebasPuras(unittest.TestCase):
    def test_tablero_vacio_sin_cifras_inventadas(self):
        r = equipo.equipo(tablero(escuela=""), EN * 1000, COLEGIO)
        self.assertEqual([a["id"] for a in r["agentes"]],
                         ["campana", "seguimiento", "soporte", "cobranza", "conciliacion", "facturacion", "admisiones"])
        for a in r["agentes"]:
            self.assertEqual((a["estado"], a["familias"], a["hechos"], a["cuenta"], a["ultimoEn"]),
                             ("esperando", [], [], 0, None))
            self.assertEqual(a["ahora"], "Sin familias en este momento")
            for campo in ("id", "nombre", "papel", "estado", "ahora", "familias", "hechos", "cuenta"):
                self.assertIn(campo, a)
        self.assertEqual(r["registradas"], {"n": 0, "de": None})  # sin campaña no se sabe de cuántas
        self.assertEqual(r["embudo"], {"contactadas": 0, "activando": 0, "registradas": 0, "primerCobro": 0,
                                       "noQuieren": 0, "facturadas": None})
        self.assertEqual((r["familias"], r["actividad"], r["escuela"]), ([], [], None))
        self.assertEqual([c["id"] for c in r["columnas"]], ["trabajando", "esperando", "atorado", "necesita_persona"])
        self.assertTrue(all(c["regla"] for c in r["columnas"]))

    def test_una_familia_en_cada_paso_del_embudo(self):
        fichas = [ficha("f1", "Familia Uno"), ficha("f2", "Familia Dos", "Tengo BBVA"),
                  ficha("f3", "Familia Tres", "Tengo BBVA", "pagado"),
                  ficha("f4", "Familia Cuatro", "Tengo BBVA", "pagado", "Sí", "primer_cobro")]
        r = equipo.equipo(tablero(adopcion=fichas), EN * 1000 + LEJOS_MS)
        self.assertEqual([(f["familia"], f["etapa"]) for f in r["familias"]],
                         [("Familia Uno", "contactada"), ("Familia Dos", "activando"), ("Familia Tres", "registrada"),
                          ("Familia Cuatro", "primer_cobro")])
        self.assertEqual({k: r["embudo"][k] for k in ("contactadas", "activando", "registradas", "primerCobro")},
                         {"contactadas": 4, "activando": 3, "registradas": 2, "primerCobro": 1})
        self.assertEqual(r["registradas"], {"n": 2, "de": 4})
        # Quién la trae: la campaña a la que no ha contestado, seguimiento a las demás, nadie a la que ya terminó.
        self.assertEqual([f["agente"] for f in r["familias"]], ["campana", "seguimiento", "seguimiento", None])
        self.assertEqual(r["familias"][0]["siguiente"], embudo.siguiente(fichas[0]))
        self.assertEqual(agente(r, "campana")["ahora"], "1 familia esperando que contesten")
        self.assertEqual(agente(r, "seguimiento")["estado"], "esperando")
        self.assertEqual(len(agente(r, "seguimiento")["familias"]), 2)

    def test_una_familia_atorada_pone_a_soporte_en_atorado_y_lo_que_acaba_de_hacer_gana(self):
        f = ficha("f1", "Familia Uno", "No me aparece la opción de CoDi en la app")
        self.assertEqual((f["etapa"], f["agente"], f["pasoAtorado"]), ("activando", "soporte", 1))
        lejos = equipo.equipo(tablero(adopcion=[f]), EN * 1000 + LEJOS_MS)
        s = agente(lejos, "soporte")
        self.assertEqual((s["estado"], s["ahora"]), ("atorado", "Familia Uno: atorada en el paso 1"))
        self.assertEqual(s["familias"][0]["situacion"], "atorada")
        cerca = equipo.equipo(tablero(adopcion=[f]), EN * 1000 + 5000)
        self.assertEqual((agente(cerca, "soporte")["estado"], agente(cerca, "soporte")["ahora"]),
                         ("trabajando", "Contestó a Familia Uno"))

    def test_la_que_dijo_ya_no_quiero_sale_de_las_manos_de_todos(self):
        f = ficha("f1", "Familia Uno", "Ya no quiero")
        self.assertEqual((f["etapa"], f["agente"]), ("no_quiere", None))
        bitacora = [{"en": EN * 1000, "tipo": "crm", "ok": True,
                     "texto": "Agente de adopción · Familia Uno no quiere CoDi: sale del seguimiento"}]
        r = equipo.equipo(tablero(adopcion=[f], bitacora=bitacora), EN * 1000 + LEJOS_MS)
        self.assertEqual(r["embudo"]["noQuieren"], 1)
        self.assertEqual((r["familias"][0]["etapa"], r["familias"][0]["agente"]), ("no_quiere", None))
        self.assertTrue(all(a["familias"] == [] for a in r["agentes"]))
        # Lo contesta seguimiento (embudo.responder), no soporte.
        self.assertEqual({h["texto"] for h in agente(r, "seguimiento")["hechos"]},
                         {"Familia Uno no quiere CoDi: sale del seguimiento", "Contestó a Familia Uno"})
        self.assertEqual(agente(r, "soporte")["hechos"], [])

    def test_necesita_a_una_persona_gana_a_todo(self):
        f = ficha("f1", "Familia Uno", "avanzar", "avanzar")  # 2 recordatorios sin respuesta
        self.assertIn("le toca al colegio", embudo.siguiente(f))
        r = equipo.equipo(tablero(adopcion=[f]), EN * 1000)  # acaba de mandar el recordatorio
        c = agente(r, "campana")
        self.assertEqual(c["estado"], "necesita_persona")
        self.assertTrue(c["ahora"].startswith("1 caso le toca al colegio. Familia Uno: Sin respuesta"))

    def test_regla_de_columnas(self):
        atorada = [{"situacion": "atorada"}]
        colegio = [{"situacion": "para_el_colegio"}]
        nuevo, viejo_mal = [{"en": 1000, "ok": True}], [{"en": 0, "ok": False}]
        ahora = 1000 + equipo.VENTANA_TRABAJANDO_S * 1000
        self.assertEqual(equipo.estado_agente([], [], ahora), "esperando")
        self.assertEqual(equipo.estado_agente([], nuevo, ahora), "trabajando")
        self.assertEqual(equipo.estado_agente([], nuevo, ahora + 1), "esperando")
        self.assertEqual(equipo.estado_agente(atorada, nuevo, ahora), "trabajando")
        self.assertEqual(equipo.estado_agente(atorada, nuevo, ahora + 1), "atorado")
        self.assertEqual(equipo.estado_agente([], viejo_mal, ahora), "atorado")
        self.assertEqual(equipo.estado_agente(colegio, nuevo, ahora), "necesita_persona")
        self.assertEqual(equipo.estado_agente([], [], ahora, rechazos=1), "necesita_persona")

    def test_la_bitacora_sale_sin_montos_ligas_ni_celulares(self):
        casos = {
            "Agente de cobranza · cobro_dia · push CoDi nuevo a ••••••42 · $4,700.00 · ref 1234567":
                ("cobranza", "Mandó una solicitud de cobro CoDi nueva al banco de la familia (cobro del día)"),
            "Mensaje de Cobro nuevo (push CoDi a ••••••42) · ref 1234567 · vence en 30 min":
                ("admisiones", "Mandó el cobro CoDi de la inscripción al banco de la familia"),
            "Factura CFDI 4.0 timbrada · XAXX010101000 · 4850.00 MXN IVA exento · UUID abc":
                ("facturacion", "Factura timbrada (a nombre de la familia)"),
            "Webhook codi.qr.payment_received · firma ✓ · RECHAZADO (monto distinto): 1 ref 1 ≠ 4850 ref 2 → revisión":
                ("conciliacion", "Un pago CoDi no coincide con su cobro: pasa a revisión"),
        }
        tipos = {"Mensaje": "cobro", "Agente": "cobro", "Factura": "factura", "Webhook": "webhook"}
        for texto, (quien, esperado) in casos.items():
            h = equipo.de_bitacora({"en": 1, "tipo": tipos[texto.split()[0]], "texto": texto, "ok": True})
            self.assertEqual((h["agente"], h["texto"]), (quien, esperado))
        self.assertEqual(equipo._limpiar("pagó $4,850 al 5500000011 https://x.mx/a, RFC GOMA800101AB1"),
                         "pagó (monto) al •• (liga) RFC (RFC)")


class PruebasRuta(unittest.TestCase):
    def setUp(self):
        self.reloj = Reloj()
        self.tabla = TablaMemoria()
        self.app = api.App(self.tabla, {"PAGOS_PROVEEDOR": "mock", "CODI_WEBHOOK_SECRET": SECRETO}, ahora_ms=self.reloj)

    def post(self, ruta, cuerpo=None):
        r = self.app.manejar(evento("POST", ruta, {"escuela": ESCUELA, **(cuerpo or {})}))
        self.assertEqual(r["statusCode"], 200, r["body"])
        return json.loads(r["body"])

    def equipo(self):
        r = self.app.manejar(evento("GET", "/api/equipo", consulta=f"escuela={ESCUELA}"))
        self.assertEqual(r["statusCode"], 200, r["body"])
        return json.loads(r["body"]), r["body"]

    def demo(self):
        self.post("/api/demo/iniciar")
        self.post("/api/demo/adopcion/iniciar")

    def test_escuela_invalida_y_tablero_vacio(self):
        r = self.app.manejar(evento("GET", "/api/equipo", consulta="escuela=otra"))
        self.assertEqual(r["statusCode"], 400)
        e, _ = self.equipo()
        self.assertEqual(len(e["agentes"]), 7)
        self.assertEqual(e["actividad"], [])

    def test_solo_lee_no_guarda_nada(self):
        self.demo()
        antes = dict(self.tabla.obtener(f"escuela#{ESCUELA}", SK_TABLERO))
        self.equipo()
        self.equipo()
        self.assertEqual(self.tabla.obtener(f"escuela#{ESCUELA}", SK_TABLERO), antes)

    def test_las_familias_de_ejemplo_salen_del_codigo(self):
        self.demo()
        self.reloj.ms += LEJOS_MS
        e, _ = self.equipo()
        self.assertEqual(len(e["familias"]), len(FAMILIAS_DEMO))
        self.assertEqual(e["registradas"], {"n": 3, "de": 6})
        self.assertEqual(agente(e, "soporte")["estado"], "atorado")
        self.assertEqual(agente(e, "campana")["familias"][0]["familia"], "Familia Quintero")
        self.assertEqual(e["actividad"][0]["texto"], "Se cargaron 6 familias de ejemplo")
        self.assertIsNone(e["actividad"][0]["agente"])

    def test_cada_boton_de_la_demo_mueve_una_tarjeta(self):
        self.demo()
        self.reloj.ms += LEJOS_MS
        columnas = lambda e: {a["id"]: a["estado"] for a in e["agentes"]}  # noqa: E731
        inicio = columnas(self.equipo()[0])
        self.assertTrue(set(inicio.values()) <= COLUMNAS)
        # «Una familia contesta»
        self.post("/api/demo/adopcion/respuesta", {"familiaId": "fam-quintero", "texto": "Tengo BBVA"})
        e = self.equipo()[0]
        self.assertEqual((inicio["seguimiento"], columnas(e)["seguimiento"]), ("esperando", "trabajando"))
        self.assertEqual(e["actividad"][0]["texto"], "Contestó a Familia Quintero")
        # «Una familia se atora»
        self.post("/api/demo/adopcion/respuesta", {"familiaId": "fam-quintero",
                                                   "texto": "No me aparece la opción de CoDi en la app"})
        self.assertEqual((inicio["soporte"], columnas(self.equipo()[0])["soporte"]), ("atorado", "trabajando"))
        # «Llega el día de la colegiatura»: el reloj de Navarro avanza hasta su cobro CoDi
        pasos = []
        col = next(c for c in self.post("/api/demo/iniciar")["colegiaturas"] if c["plan"]["familiaId"] == "fam-navarro")
        while "cobro_dia" not in pasos:
            pasos.append(self.post("/api/demo/colegiatura/avanzar", {"colegiaturaId": col["id"]})["paso"])
        e = self.equipo()[0]
        self.assertEqual((inicio["cobranza"], columnas(e)["cobranza"]), ("esperando", "trabajando"))
        self.assertEqual(agente(e, "conciliacion")["ahora"], "1 familia esperando su pago CoDi")
        # «Llega un pago»: conciliación lo casa y Navarro llega a primer cobro
        self.post("/api/demo/colegiatura/aceptar", {"colegiaturaId": col["id"]})
        e = self.equipo()[0]
        self.assertEqual((inicio["conciliacion"], columnas(e)["conciliacion"]), ("esperando", "trabajando"))
        self.assertEqual(next(f for f in e["familias"] if f["id"] == "fam-navarro")["etapa"], "primer_cobro")
        self.assertEqual(e["embudo"]["primerCobro"], 2)
        # Pasado el minuto y medio, cada quien vuelve a su columna de fondo.
        self.reloj.ms += LEJOS_MS
        self.assertEqual(columnas(self.equipo()[0])["soporte"], "atorado")

    def test_colegiatura_cobrada_e_inscripcion_cobrada_y_facturada(self):
        self.demo()
        col = next(c for c in self.post("/api/demo/iniciar")["colegiaturas"] if c["plan"]["familiaId"] == "fam-salas")
        while not self.post("/api/demo/colegiatura/avanzar", {"colegiaturaId": col["id"]})["colegiatura"]["cobros"]:
            pass
        self.post("/api/demo/colegiatura/aceptar", {"colegiaturaId": col["id"]})
        lead = self.post("/api/leads")
        self.post("/api/cobros", {"leadId": lead["id"], "medio": "qr", "montoConfirmadoMXN": 4850})
        self.post("/api/demo/aceptar", {"leadId": lead["id"]})
        e, crudo = self.equipo()
        textos = [h["texto"] for h in agente(e, "conciliacion")["hechos"]]
        self.assertIn("Casó el pago CoDi de la colegiatura de Lucía con su cobro: pagada", textos)
        self.assertIn("Casó un pago CoDi con su cobro: inscripción pagada", textos)
        self.assertEqual(agente(e, "facturacion")["hechos"][0]["texto"], "Factura timbrada (público en general)")
        self.assertEqual(e["embudo"]["facturadas"], 1)
        self.assertIn("Mandó el cobro CoDi de la inscripción con QR en el chat",
                      [h["texto"] for h in agente(e, "admisiones")["hechos"]])
        self.assertEqual(agente(e, "facturacion")["cuenta"], 1)
        # La colegiatura no se factura en el código: facturación solo trae la inscripción.
        self.assertEqual(len(agente(e, "facturacion")["hechos"]), 1)

    def test_nada_de_montos_clabe_ligas_ni_celulares_en_la_respuesta(self):
        self.demo()
        col = next(c for c in self.post("/api/demo/iniciar")["colegiaturas"] if c["plan"]["familiaId"] == "fam-navarro")
        for _ in range(8):
            self.post("/api/demo/colegiatura/avanzar", {"colegiaturaId": col["id"]})
        self.post("/api/demo/colegiatura/aceptar", {"colegiaturaId": col["id"]})
        lead = self.post("/api/leads")
        self.post("/api/cobros", {"leadId": lead["id"], "medio": "push", "montoConfirmadoMXN": 4850})
        self.post("/api/demo/aceptar", {"leadId": lead["id"]})
        self.post("/api/demo/adopcion/respuesta", {"familiaId": "fam-quintero", "texto": "márcame al 55 1234 5678, uso BBVA"})
        e, crudo = self.equipo()
        self.assertGreater(len(e["actividad"]), 10)
        for prohibido in ("$", "http", "4850", "4,850", "4700", "5200", "MXN", "clabe", "CLABE", '"celular"', "ref ",
                          "XAXX", CELULAR_DEMO, *(c for *_, c, _ in FAMILIAS_DEMO), "12345678"):
            self.assertNotIn(prohibido, crudo, prohibido)
        self.assertIsNone(re.search(r"\d{8,}", re.sub(r'"(en|generadoEn|ultimoEn)": \d+', "", crudo)))
        # Las mismas familias que /api/tablero, sin su conversación.
        self.assertNotIn("conversacion", crudo)


if __name__ == "__main__":
    unittest.main()
