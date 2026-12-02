"""Push de colegiatura solo a quien lo aceptó (Reglas §7.3 b: «Mensajes de Cobro masivos no solicitados») y,
antes de cada push, quién cobra, cuánto y por qué concepto (§7.3 a). Sin red ni AWS: ejecutor falso, DynamoDB en
memoria y CoDi simulado."""

import json
import unittest

from _base import sys  # noqa: F401
from inscrito import api
from inscrito.activacion import interpretar_consentimiento, mensaje_tras_prueba, responder_consentimiento
from inscrito.agenda_cobranza import (
    aceptar_cobro_codi,
    activar_codi,
    avanzar,
    nueva_colegiatura,
    pedir_qr,
    resumen,
    retirar_cobro_codi,
)
from inscrito.almacen import TablaMemoria
from inscrito.cobranza import SECUENCIA, acepta_push, calendario_del_mes
from inscrito.mensajes import PREGUNTA_COBRO_CODI
from test_api import SECRETO, Reloj, evento

BASE = {"familiaId": "fam-demo", "alumno": "Sofía", "celular": "5500000042", "montoMXN": 4850, "diaDePago": 5,
        "descuentoProntoPagoMXN": 150}
SIN_CODI = {**BASE, "codiActivo": False}
CODI_SIN_SI = {**BASE, "codiActivo": True}
CON_SI = {**BASE, "codiActivo": True, "aceptoCobroCodi": True, "aceptoEn": 1_795_190_400}
PASOS_QUE_COBRAN = ["cobro_dia", "reintento_tarde", "reintento_siguiente", "ultimo_aviso"]
ESCUELA = "demo-consentim1234"


class EjecutorFalso:
    """Cuenta los push y los QR que se pidieron."""

    def __init__(self):
        self.push, self.qr, self._n = [], [], 1000

    def cobrar(self, _c, paso, monto):
        self.push.append(paso["tipo"])
        self._n += 1
        return {"referencia": str(self._n)}

    def cobrar_qr(self, _c, paso, monto):
        self.qr.append(paso["tipo"])
        self._n += 1
        return {"referencia": str(self._n), "id": f"QR{self._n}", "qrString": "{}"}


def mes_completo(plan, e):
    """Corre el mes completo, paso a paso."""
    c = nueva_colegiatura(plan, 2027, 1)
    while (r := avanzar(c, e)).get("paso"):
        c = r["colegiatura"]
    return c


class PruebasConsentimiento(unittest.TestCase):
    def test_sin_consentimiento_no_hay_push_en_ningun_paso(self):
        e = EjecutorFalso()
        c = mes_completo(SIN_CODI, e)
        self.assertEqual(e.push, [])
        self.assertEqual(c["cobros"], [])
        self.assertIn("adopcion", c["hechos"])  # el agente de adopción sigue saliendo para quien no tiene CoDi
        for m in c["mensajes"]:
            self.assertNotIn("push", m["medios"])
            if m["tipo"] in PASOS_QUE_COBRAN:
                self.assertIn("qr", m["medios"])  # ofrece el QR (se genera solo si lo pide)
                self.assertIn("$", m["texto"])  # y dice el monto
                self.assertNotIn("Te envío una solicitud", m["texto"])
        self.assertEqual(e.qr, [])  # nadie pidió el QR: no se generó ninguno

    def test_con_codi_activo_pero_sin_aceptar_tampoco_hay_push(self):
        for plan in (CODI_SIN_SI, {**CODI_SIN_SI, "aceptoCobroCodi": False}, {**CODI_SIN_SI, "aceptoCobroCodi": "sí"}):
            e = EjecutorFalso()
            c = mes_completo(plan, e)
            self.assertEqual(e.push, [], plan)
            self.assertFalse(acepta_push(plan))
            self.assertNotIn("adopcion", c["hechos"])  # ya tiene CoDi: no le toca la guía
            self.assertFalse(any("push" in p["medios"] for p in calendario_del_mes(plan, 2027, 1)))

    def test_al_retirar_el_consentimiento_a_medio_mes_los_pasos_siguientes_no_mandan_push(self):
        e = EjecutorFalso()
        c = nueva_colegiatura(CON_SI, 2027, 1)
        for _ in range(4):  # aviso_previo, aviso_vispera, cobro_dia (push) y reintento_tarde (push)
            c = avanzar(c, e)["colegiatura"]
        self.assertEqual(e.push, ["cobro_dia", "reintento_tarde"])
        c = retirar_cobro_codi(c, c["reloj"])
        self.assertFalse(c["plan"]["aceptoCobroCodi"])
        self.assertEqual(c["plan"]["aceptoEn"], CON_SI["aceptoEn"])  # se conserva cuándo aceptó
        while (r := avanzar(c, e)).get("paso"):
            c = r["colegiatura"]
            self.assertNotIn("push", r["paso"]["medios"])
        self.assertEqual(e.push, ["cobro_dia", "reintento_tarde"])  # cero pushes desde el retiro
        self.assertEqual(c["hechos"][-1], "escalar_colegio")

    def test_con_codi_activo_y_consentimiento_todo_igual_que_hoy(self):
        e = EjecutorFalso()
        c = mes_completo(CON_SI, e)
        self.assertEqual(e.push, PASOS_QUE_COBRAN)
        esperado = {r["tipo"]: r["medios"] for r in SECUENCIA if r["tipo"] != "adopcion"}
        self.assertEqual({p["tipo"]: p["medios"] for p in calendario_del_mes(CON_SI, 2027, 1)}, esperado)
        self.assertEqual([x["tipo"] for x in c["cobros"]], PASOS_QUE_COBRAN)
        self.assertEqual(resumen([c])["conCodi"], 1)

    def test_el_cobro_de_prueba_pagado_no_basta_hace_falta_el_si(self):
        self.assertTrue(mensaje_tras_prueba("pagado").endswith(PREGUNTA_COBRO_CODI))
        c = activar_codi(nueva_colegiatura(SIN_CODI, 2027, 1))
        self.assertTrue(c["plan"]["codiActivo"])
        self.assertFalse(acepta_push(c["plan"]))
        with self.assertRaises(ValueError):
            aceptar_cobro_codi(nueva_colegiatura(SIN_CODI, 2027, 1), 1)  # sin CoDi no hay a dónde mandar push
        self.assertTrue(acepta_push(aceptar_cobro_codi(c, 1)["plan"]))

    def test_respuestas_al_consentimiento(self):
        for texto, esperado in (("Sí", "si"), ("si, quiero recibirla por CoDi", "si"), ("No, gracias", "no"),
                                ("Ya no quiero el cobro por CoDi", "retira"), ("no me manden cobros por codi", "retira"),
                                ("¿cuánto es?", None), ("", None)):
            self.assertEqual(interpretar_consentimiento(texto), esperado, texto)
        self.assertIsNone(responder_consentimiento("hola")["acepta"])
        self.assertFalse(responder_consentimiento("ya no quiero el cobro por CoDi")["acepta"])

    def test_sin_push_el_qr_solo_se_genera_cuando_la_familia_lo_pide(self):
        e = EjecutorFalso()
        c = nueva_colegiatura(CODI_SIN_SI, 2027, 1)
        with self.assertRaises(ValueError):
            pedir_qr(c, e)  # todavía no toca cobrar
        for _ in range(3):
            c = avanzar(c, e)["colegiatura"]
        self.assertEqual((c["hechos"][-1], c["cobros"], e.qr), ("cobro_dia", [], []))
        r = pedir_qr(c, e)
        self.assertEqual((r["cobro"]["medio"], r["cobro"]["tipo"], r["cobro"]["montoMXN"]), ("qr", "cobro_dia", 4700))
        self.assertEqual(pedir_qr(r["colegiatura"], e)["cobro"], r["cobro"])  # pedirlo otra vez no genera otro
        self.assertEqual((e.qr, e.push), (["cobro_dia"], []))


class PruebasConsentimientoEnLaDemo(unittest.TestCase):
    """La Lambda de punta a punta: tablero, avisos antes del push y QR a pedido."""

    def setUp(self):
        self.app = api.App(TablaMemoria(), {"PAGOS_PROVEEDOR": "mock", "CODI_WEBHOOK_SECRET": SECRETO}, ahora_ms=Reloj())
        self.llamar("POST", "/api/demo/iniciar", {})
        self.llamar("POST", "/api/demo/colegiaturas", {})

    def llamar(self, metodo, ruta, cuerpo=None, consulta=""):
        if cuerpo is not None:
            cuerpo = {"escuela": ESCUELA, **cuerpo}
        r = self.app.manejar(evento(metodo, ruta, cuerpo, consulta=consulta))
        return r["statusCode"], json.loads(r["body"])

    def tablero(self):
        return self.llamar("GET", "/api/tablero", consulta=f"escuela={ESCUELA}")[1]

    def id_de(self, familia):
        return next(c["id"] for c in self.tablero()["colegiaturas"] if c["id"].startswith(familia))

    def avanzar(self, cid, veces):
        return [self.llamar("POST", "/api/demo/colegiatura/avanzar", {"colegiaturaId": cid})[1] for _ in range(veces)]

    def test_antes_de_cada_push_el_mensaje_dice_quien_cobra_cuanto_y_el_concepto(self):
        cid = self.id_de("fam-navarro")
        r = self.avanzar(cid, 7)[-1]["colegiatura"]
        con_push = [m for m in r["mensajes"] if "push" in m["medios"]]
        self.assertEqual([m["tipo"] for m in con_push], PASOS_QUE_COBRAN)
        for m, cobro in zip(con_push, r["cobros"]):
            self.assertIn("Beneficiario: Colegio Aurora, S.C. (demo)", m["texto"])
            self.assertIn(f"Monto: ${cobro['montoMXN']:,.2f}, sin comisión", m["texto"])
            self.assertIn("Concepto: Colegiatura ", m["texto"])
            self.assertIn(f"Referencia: {cobro['referencia']}", m["texto"])
            self.assertIn("/privacidad", m["texto"])

    def test_ibarra_sin_codi_solo_recibe_mensajes_y_el_qr_cuando_lo_pide(self):
        t = self.tablero()
        self.assertEqual((t["cobranza"]["conCodi"], t["cobranza"]["familias"]), (2, 3))  # cuentan las que aceptaron
        ibarra = next(c for c in t["colegiaturas"] if c["id"].startswith("fam-ibarra"))
        self.assertEqual((ibarra["plan"]["codiActivo"], ibarra["plan"]["aceptoCobroCodi"]), (False, False))
        cid = ibarra["id"]
        pasos = self.avanzar(cid, 4)
        self.assertEqual([p["paso"] for p in pasos], ["adopcion", "aviso_previo", "aviso_vispera", "cobro_dia"])
        c = pasos[-1]["colegiatura"]
        self.assertEqual(c["cobros"], [])
        self.assertNotIn("push", c["mensajes"][-1]["medios"])
        self.assertIn("$4,700.00", c["mensajes"][-1]["texto"])
        self.assertEqual(self.llamar("POST", "/api/demo/colegiatura/aceptar", {"colegiaturaId": cid})[0], 409)
        status, r = self.llamar("POST", "/api/demo/colegiatura/qr", {"colegiaturaId": cid})
        self.assertEqual((status, r["cobro"]["medio"]), (200, "qr"))
        self.assertTrue(r["qrSvg"].startswith("<svg"))
        self.assertIn("Beneficiario: Colegio Aurora, S.C. (demo)", r["colegiatura"]["mensajes"][-1]["texto"])
        _, r = self.llamar("POST", "/api/demo/colegiatura/aceptar", {"colegiaturaId": cid})
        self.assertEqual(r["webhook"]["cuerpo"]["resultado"], {"tipo": "conciliado", "leadId": cid})
        # Solo se movió Ibarra: en la bitácora no hay ni un push.
        self.assertNotIn("push CoDi nuevo", json.dumps(self.tablero()["bitacora"], ensure_ascii=False))

    def test_activar_codi_no_basta_el_si_en_el_chat_enciende_el_push_y_el_retiro_lo_apaga(self):
        cid = self.id_de("fam-ibarra")
        self.llamar("POST", "/api/demo/colegiatura/activar-codi", {"colegiaturaId": cid})
        self.assertEqual(self.tablero()["cobranza"]["conCodi"], 2)  # activó CoDi, pero todavía no dice que sí
        _, r = self.llamar("POST", "/api/demo/colegiatura/consentimiento", {"colegiaturaId": cid, "texto": "Sí"})
        self.assertEqual((r["consentimiento"], r["colegiatura"]["plan"]["aceptoCobroCodi"]), ("si", True))
        self.assertIsInstance(r["colegiatura"]["plan"]["aceptoEn"], int)
        self.assertEqual(self.tablero()["cobranza"]["conCodi"], 3)
        c = self.avanzar(cid, 3)[-1]["colegiatura"]  # aviso_previo, aviso_vispera, cobro_dia
        self.assertEqual([(x["tipo"], x["medio"]) for x in c["cobros"]], [("cobro_dia", "push")])
        _, r = self.llamar("POST", "/api/demo/colegiatura/consentimiento",
                           {"colegiaturaId": cid, "texto": "Ya no quiero el cobro por CoDi"})
        self.assertEqual((r["consentimiento"], r["colegiatura"]["plan"]["aceptoCobroCodi"]), ("retira", False))
        c = self.avanzar(cid, 3)[-1]["colegiatura"]
        self.assertEqual(len(c["cobros"]), 1)  # ningún push después del retiro
        self.assertEqual(self.tablero()["cobranza"]["conCodi"], 2)

    def test_consentimiento_sin_codi_o_sin_texto(self):
        cid = self.id_de("fam-ibarra")
        self.assertEqual(self.llamar("POST", "/api/demo/colegiatura/consentimiento", {"colegiaturaId": cid, "texto": "sí"})[0], 409)
        self.assertEqual(self.llamar("POST", "/api/demo/colegiatura/consentimiento", {"colegiaturaId": cid})[0], 400)
        _, r = self.llamar("POST", "/api/activacion/resultado", {"resultado": "pagado"})
        self.assertEqual(r["pregunta"], "aceptoCobroCodi")
        _, r = self.llamar("POST", "/api/activacion/consentimiento", {"texto": "no gracias"})
        self.assertEqual((r["consentimiento"], r["acepta"]), ("no", False))


if __name__ == "__main__":
    unittest.main()
