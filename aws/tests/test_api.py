"""La Lambda (api.py) de punta a punta con eventos de API Gateway (HTTP API, payload 2.0), DynamoDB en
memoria y CoDi simulado: las mismas rutas y el mismo JSON que `src/worker.ts`, sin red ni AWS."""

import base64
import json
import unittest

from _base import sys  # noqa: F401
from inscrito import api
from inscrito.almacen import TablaMemoria
from inscrito.webhooks import firmar_webhook

SECRETO = "whsec_" + base64.b64encode(b"secreto-de-la-demo-para-pruebas!").decode()
ESCUELA = "demo-pruebas1234"
AHORA_MS = 1_800_000_000_000


class Reloj:
    def __init__(self):
        self.ms = AHORA_MS

    def __call__(self):
        return self.ms


def evento(metodo, ruta, cuerpo=None, consulta="", enc=None, crudo=None):
    return {"rawPath": ruta, "rawQueryString": consulta, "requestContext": {"http": {"method": metodo}},
            "headers": enc or {"content-type": "application/json"},
            "body": crudo if crudo is not None else (json.dumps(cuerpo) if cuerpo is not None else None)}


class PruebasApi(unittest.TestCase):
    def setUp(self):
        self.reloj = Reloj()
        self.env = {"PAGOS_PROVEEDOR": "mock", "CODI_WEBHOOK_SECRET": SECRETO}
        self.app = api.App(TablaMemoria(), self.env, ahora_ms=self.reloj)

    def llamar(self, metodo, ruta, cuerpo=None, **kw):
        if cuerpo is not None and metodo == "POST":
            cuerpo = {"escuela": ESCUELA, **cuerpo}
        r = self.app.manejar(evento(metodo, ruta, cuerpo, **kw))
        self.assertEqual(r["headers"]["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(r["headers"]["Cache-Control"], "no-store")
        return r["statusCode"], json.loads(r["body"]), r["body"]

    def lead_con_cobro(self, medio="push"):
        self.llamar("POST", "/api/demo/iniciar", {})
        _, lead, _ = self.llamar("POST", "/api/leads", {})
        status, r, _ = self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "medio": medio, "montoConfirmadoMXN": 4850})
        self.assertEqual(status, 200, r)
        return lead, r

    def tablero(self):
        return self.llamar("GET", "/api/tablero", consulta=f"escuela={ESCUELA}")[1]

    def test_config_igual_que_el_worker_en_modo_mock(self):
        status, c, _ = self.llamar("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(c["proveedor"], "mock")
        self.assertEqual(c["escuela"]["razonSocial"], "Colegio Aurora, S.C. (demo)")
        self.assertEqual(c["cuota"], {"grado": "1° primaria", "montoMXN": 4850, "concepto": "Inscripcion 2027-28 1o primaria"})
        self.assertTrue(c["pushReal"])
        self.assertTrue(c["webhookConfigurado"])
        self.assertEqual(c["contactos"][0], {"id": "mariana", "nombre": "Mariana López (demo)", "celular": "•• •••• ••01"})

    def test_iniciar_crea_el_tablero_con_los_leads_de_ejemplo_y_no_lo_reinicia_al_volver(self):
        _, t, _ = self.llamar("POST", "/api/demo/iniciar", {})
        self.assertEqual([l["id"] for l in t["leads"]], ["ej-1", "ej-2", "ej-3", "ej-4"])
        self.assertEqual(t["cobranza"]["familias"], 0)
        self.llamar("POST", "/api/leads", {})
        self.assertEqual(len(self.llamar("POST", "/api/demo/iniciar", {})[1]["leads"]), 5)
        self.assertEqual(len(self.llamar("POST", "/api/demo/iniciar", {"reiniciar": True})[1]["leads"]), 4)

    def test_cobro_push_mensaje_antes_del_cobro_y_sin_el_celular_completo(self):
        lead, r = self.lead_con_cobro()
        self.assertEqual(lead["etapa"], "informes")
        self.assertEqual(r["cobro"]["medio"], "push")
        self.assertEqual(r["cobro"]["celular"], "•• •••• ••42")
        self.assertEqual(r["cobro"]["montoMXN"], 4850)
        self.assertEqual(r["beneficiario"], "Colegio Aurora, S.C. (demo)")
        self.assertIn("• Monto: $4,850.00, sin comisión", r["mensaje"])
        self.assertNotIn("qrSvg", r)
        t = self.tablero()
        self.assertNotIn("0000000042", json.dumps(t))
        self.assertEqual(t["leads"][0]["etapa"], "cobro_enviado")
        self.assertIn("vence en 30 min", t["bitacora"][-1]["texto"])

    def test_cobro_qr_trae_el_svg(self):
        _, r = self.lead_con_cobro("qr")
        self.assertTrue(r["qrSvg"].startswith('<svg version="1.1"'))
        self.assertTrue(r["cobro"]["id"].startswith("DEMO"))

    def test_politica_monto_distinto_al_confirmado_422_y_lead_pagado_409(self):
        self.llamar("POST", "/api/demo/iniciar", {})
        _, lead, _ = self.llamar("POST", "/api/leads", {})
        status, r, _ = self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "montoConfirmadoMXN": 100})
        self.assertEqual((status, r["error"]), (422, "El monto del cobro debe ser igual al que confirmó la familia"))
        self.assertEqual(self.llamar("POST", "/api/cobros", {"leadId": "nadie", "montoConfirmadoMXN": 4850})[0], 404)
        self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "montoConfirmadoMXN": 4850})
        self.llamar("POST", "/api/demo/aceptar", {"leadId": lead["id"]})
        self.assertEqual(self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "montoConfirmadoMXN": 4850})[:2],
                         (409, {"error": "ya está pagado"}))

    def test_aceptar_entrega_el_webhook_firmado_y_el_lead_queda_inscrito_y_pagado(self):
        lead, _ = self.lead_con_cobro()
        status, r, _ = self.llamar("POST", "/api/demo/aceptar", {"leadId": lead["id"]})
        self.assertEqual(status, 200)
        w = r["webhook"]
        self.assertEqual((w["status"], w["via"]), (200, "en-proceso"))
        self.assertEqual(w["cuerpo"]["resultado"], {"tipo": "conciliado", "leadId": lead["id"]})
        self.assertTrue(w["cuerpo"]["webhookId"].startswith("msg_demo_"))
        t = self.tablero()
        l = next(x for x in t["leads"] if x["id"] == lead["id"])
        self.assertEqual((l["etapa"], l["pago"]["comisionMXN"]), ("pagado", 0))
        self.assertEqual(l["pago"]["clabeOrdenante"], "•••• •••• •••• ••0000")
        # Al conciliar, el agente facturador timbra (simulado) después de guardar el pago.
        self.assertIn("conciliado → Inscrito · Pagado", t["bitacora"][-2]["texto"])
        self.assertIn("Factura CFDI 4.0 timbrada · público en general", t["bitacora"][-1]["texto"])
        self.assertEqual(w["cuerpo"]["factura"]["tipo"], "timbrada")
        self.assertEqual(l["factura"]["factura"]["uuid"], w["cuerpo"]["factura"]["uuid"])

    def test_webhook_real_firma_mala_401_repetido_duplicado_y_sin_escuela_422(self):
        lead, r = self.lead_con_cobro()
        c = r["cobro"]
        cuerpo = json.dumps({"type": "codi.pn.payment_received", "amount": 4850, "transactionId": c["id"],
                             "numRef": c["referencia"], "concept": c["concepto"], "datePaid": 1,
                             "metadata": {"externalMetadata": {"escuelaId": ESCUELA, "leadId": lead["id"]}}})
        ts = AHORA_MS // 1000

        def webhook(secreto=SECRETO, id_="msg_1", body=cuerpo):
            enc = {"webhook-id": id_, "webhook-timestamp": str(ts), "webhook-signature": firmar_webhook(secreto, id_, ts, body)}
            r = self.app.manejar(evento("POST", "/webhooks/codi", enc=enc, crudo=body))
            return r["statusCode"], json.loads(r["body"])

        otro = "whsec_" + base64.b64encode(b"otro-secreto-cualquiera-00000000").decode()
        self.assertEqual(webhook(otro), (401, {"error": "Firma inválida"}))
        self.assertEqual(webhook()[1]["resultado"]["tipo"], "conciliado")
        self.assertEqual(webhook()[1]["resultado"]["tipo"], "duplicado")
        sin_escuela = cuerpo.replace(ESCUELA, "otra")
        self.assertEqual(webhook(id_="msg_2", body=sin_escuela), (422, {"error": "metadatos.escuelaId ausente"}))
        self.assertEqual(webhook(id_="msg_3", body="{}")[0], 400)
        self.assertEqual(self.app.manejar(evento("GET", "/webhooks/codi"))["statusCode"], 405)

    def test_vencer_marca_vencido_o_rechazado_y_el_cobro_nuevo_lleva_otra_referencia(self):
        lead, r1 = self.lead_con_cobro()
        status, r, _ = self.llamar("POST", "/api/demo/vencer", {"leadId": lead["id"]})
        self.assertEqual((status, r["resultado"]), (200, "vencido"))
        self.assertEqual(r["lead"]["cobro"]["estado"], "vencido_o_rechazado")
        self.assertEqual(self.llamar("POST", "/api/demo/aceptar", {"leadId": lead["id"]})[:2],
                         (409, {"error": "el cobro ya no está vigente"}))
        _, r2, _ = self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "medio": "qr", "montoConfirmadoMXN": 4850})
        self.assertNotEqual(r2["cobro"]["referencia"], r1["cobro"]["referencia"])
        l = next(x for x in self.tablero()["leads"] if x["id"] == lead["id"])
        self.assertEqual([c["estado"] for c in l["cobrosAnteriores"]], ["vencido_o_rechazado"])

    def test_agente_de_cobranza_paso_a_paso_hasta_que_la_familia_paga(self):
        _, t, _ = self.llamar("POST", "/api/demo/colegiaturas", {})
        self.assertEqual(len(t["colegiaturas"]), 3)
        self.assertEqual(t["colegiaturas"][0]["plan"]["celular"], "••••••42")
        cid = next(c["id"] for c in t["colegiaturas"] if c["id"].startswith("fam-navarro"))
        self.assertEqual(self.llamar("POST", "/api/demo/colegiatura/aceptar", {"colegiaturaId": cid})[:2],
                         (409, {"error": "todavía no hay cobro CoDi de esta colegiatura"}))
        pasos = [self.llamar("POST", "/api/demo/colegiatura/avanzar", {"colegiaturaId": cid})[1]["paso"] for _ in range(3)]
        self.assertEqual(pasos, ["aviso_previo", "aviso_vispera", "cobro_dia"])
        _, r, _ = self.llamar("POST", "/api/demo/colegiatura/aceptar", {"colegiaturaId": cid})
        self.assertEqual(r["webhook"]["cuerpo"]["resultado"], {"tipo": "conciliado", "leadId": cid})
        t = self.tablero()
        self.assertEqual(t["cobranza"]["pagadas"], 1)
        self.assertEqual(t["cobranza"]["montoCobradoMXN"], 4700)
        self.assertEqual(self.llamar("POST", "/api/demo/colegiatura/aceptar", {"colegiaturaId": cid})[0], 409)
        ibarra = next(c["id"] for c in t["colegiaturas"] if c["id"].startswith("fam-ibarra"))
        _, r, _ = self.llamar("POST", "/api/demo/colegiatura/activar-codi", {"colegiaturaId": ibarra})
        self.assertTrue(r["colegiatura"]["plan"]["codiActivo"])
        self.assertEqual(self.llamar("POST", "/api/demo/colegiatura/avanzar", {"colegiaturaId": "nadie"})[0], 404)

    def test_activacion_guia_y_cobro_de_prueba(self):
        _, r, _ = self.llamar("POST", "/api/activacion", {"texto": "tengo bancomer"})
        self.assertEqual((r["paso"], r["banco"], r["cobroPruebaMXN"]), ("activar", "BBVA", 1))
        _, r, _ = self.llamar("POST", "/api/activacion/resultado", {"resultado": "pagado"})
        self.assertIn("tu CoDi funciona", r["mensaje"])
        self.assertEqual(self.llamar("POST", "/api/activacion/resultado", {"resultado": "x"})[0], 400)
        self.env.update(PAGOS_PROVEEDOR="pey", PEY_MONTO_PRUEBA_MXN="0.01")
        self.assertEqual(self.llamar("POST", "/api/activacion", {"texto": "santander"})[1]["cobroPruebaMXN"], 0.01)

    def test_modo_pey_sin_celular_de_prueba_no_manda_push_y_la_demo_no_simula(self):
        self.llamar("POST", "/api/demo/iniciar", {})
        _, lead, _ = self.llamar("POST", "/api/leads", {})
        self.env.update(PAGOS_PROVEEDOR="pey", PEY_API_KEY="k", PEY_MONTO_PRUEBA_MXN="0.01")
        self.assertEqual(self.llamar("GET", "/api/config")[1]["pushReal"], False)
        status, r, _ = self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "montoConfirmadoMXN": 0.01})
        self.assertEqual((status, r["error"]), (403, "en modo pey el push solo va al celular de prueba; usa QR"))
        for ruta in ("/api/demo/aceptar", "/api/demo/vencer", "/api/demo/colegiaturas"):
            self.assertEqual(self.llamar("POST", ruta, {"leadId": lead["id"]})[0], 403, ruta)

    def test_errores_comunes_escuela_invalida_metodo_y_ruta(self):
        self.assertEqual(self.llamar("GET", "/api/tablero", consulta="escuela=../x")[:2], (400, {"error": "escuela inválida"}))
        self.assertEqual(self.llamar("POST", "/api/leads", {"escuela": "otra"})[0], 400)
        self.assertEqual(self.llamar("PUT", "/api/leads")[:2], (405, {"error": "Método no permitido"}))
        self.assertEqual(self.llamar("POST", "/api/facturas", {})[:2], (400, {"error": "falta leadId"}))
        self.assertEqual(self.llamar("POST", "/api/nada", {})[:2], (404, {"error": "No encontrado"}))
        self.assertEqual(self.llamar("GET", "/")[0], 404)

    def test_numeros_como_en_javascript(self):
        self.assertEqual(api.respuesta({"a": 4700.0, "b": float("nan"), "c": 0.01})["body"], '{"a": 4700, "b": null, "c": 0.01}')


if __name__ == "__main__":
    unittest.main()
