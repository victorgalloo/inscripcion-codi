"""Rutas del hito 2 en la Lambda (api.py) de punta a punta: /api/config como el Worker, avisos por ntfy y factura
al conciliar, WhatsApp Flow (cifrado de verdad, cliente simulado), facturas, webhook de facturación y la puerta
para agentes. DynamoDB en memoria, CoDi y timbrado simulados, ntfy con transporte falso: sin red ni AWS."""

import base64
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from _base import sys  # noqa: F401 — agrega aws/ al path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from inscrito import api
from inscrito.almacen import TablaMemoria
from inscrito.facturacion.mock import FacturacionMock
from inscrito.facturacion.proveedor_http import ErrorFacturacion
from inscrito.webhooks import firmar_webhook

SECRETO = "whsec_" + base64.b64encode(b"secreto-de-la-demo-para-pruebas!").decode()
SECRETO_FACTURAS = "whsec_" + base64.b64encode(b"secreto-facturas-para-pruebas-00").decode()
ESCUELA = "demo-pruebas1234"
AHORA_MS = 1_800_000_000_000
PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
HOST = "d111111abcdef8.cloudfront.net"
ORIGEN_SECRETO = "origen-secreto-de-pruebas-0123456789"


class NtfyFalso:
    def __init__(self, status=200):
        self.status, self.avisos = status, []

    def __call__(self, metodo, url, enc, cuerpo, timeout):
        u = urlsplit(url)
        self.avisos.append({"url": f"{u.scheme}://{u.netloc}{u.path}", "q": {k: v[0] for k, v in parse_qs(u.query).items()},
                            "mensaje": cuerpo.decode(), "enc": enc})
        return self.status, json.dumps({"id": f"n{len(self.avisos)}"}).encode()


class FacturacionCaida(FacturacionMock):
    def emitir(self, s):
        raise ErrorFacturacion(503, "Proveedor de facturación HTTP 503")


def evento(metodo, ruta, cuerpo=None, consulta="", enc=None, crudo=None):
    return {"rawPath": ruta, "rawQueryString": consulta, "requestContext": {"http": {"method": metodo}},
            "headers": {"content-type": "application/json", "host": "abc123.execute-api.us-east-1.amazonaws.com",
                        "x-host-publico": HOST, api.ENCABEZADO_ORIGEN: ORIGEN_SECRETO, **(enc or {})},
            "body": crudo if crudo is not None else (json.dumps(cuerpo) if cuerpo is not None else None)}


class Base(unittest.TestCase):
    def setUp(self):
        self.ntfy = NtfyFalso()
        self.env = {"PAGOS_PROVEEDOR": "mock", "CODI_WEBHOOK_SECRET": SECRETO, "NTFY_TEMA": "inscrito-pruebas",
                    "NTFY_BASE": "https://ntfy.ejemplo.invalid", "WA_FLOW_PRIVATE_KEY": PEM, "WA_APP_SECRET": "app-secret-pruebas",
                    "FACTURACION_WEBHOOK_SECRET": SECRETO_FACTURAS, "ORIGEN_SECRETO": ORIGEN_SECRETO}
        self.armar()

    def armar(self, **kw):
        self.app = api.App(TablaMemoria(), self.env, ahora_ms=lambda: AHORA_MS, transporte_ntfy=self.ntfy,
                           esperar=lambda ms: None, **kw)

    def crudo(self, metodo, ruta, cuerpo=None, **kw):
        if cuerpo is not None and metodo == "POST" and "escuela" not in cuerpo:
            cuerpo = {"escuela": ESCUELA, **cuerpo}
        return self.app.manejar(evento(metodo, ruta, cuerpo, **kw))

    def llamar(self, metodo, ruta, cuerpo=None, **kw):
        r = self.crudo(metodo, ruta, cuerpo, **kw)
        return r["statusCode"], json.loads(r["body"])

    def tablero(self):
        return self.llamar("GET", "/api/tablero", consulta=f"escuela={ESCUELA}")[1]

    def lead_pagado(self):
        self.llamar("POST", "/api/demo/iniciar", {})
        _, lead = self.llamar("POST", "/api/leads", {})
        self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "montoConfirmadoMXN": 4850})
        _, r = self.llamar("POST", "/api/demo/aceptar", {"leadId": lead["id"]})
        return lead, r["webhook"]


class PruebasConfigYWebhook(Base):
    def test_config_responde_como_el_worker_ntfy_flow_facturacion_y_agente(self):
        _, c = self.llamar("GET", "/api/config")
        self.assertEqual({k: c["ntfy"][k] for k in ("tema", "servidor", "url")},
                         {"tema": "inscrito-pruebas", "servidor": "https://ntfy.ejemplo.invalid",
                          "url": "https://ntfy.ejemplo.invalid/inscrito-pruebas"})
        self.assertTrue(c["ntfy"]["qr"].startswith("<svg"))
        self.assertIs(c["flowConfigurado"], True)
        self.assertEqual(c["facturacion"], {"proveedor": "mock", "webhookConfigurado": True})
        self.assertEqual(c["agente"], {"protocolo": "x402-codi-mxn", "ofertaUrl": "/agente/oferta.json", "llmsTxtUrl": "/llms.txt",
                                       "apartarUrl": "/api/agente/apartar", "inscripcionUrl": "/api/inscripcion"})
        for k in ("NTFY_TEMA", "WA_FLOW_PRIVATE_KEY", "FACTURACION_WEBHOOK_SECRET"):
            del self.env[k]
        _, c = self.llamar("GET", "/api/config")
        self.assertEqual((c["ntfy"], c["flowConfigurado"], c["facturacion"]["webhookConfigurado"]), (None, False, False))

    def test_webhook_conciliado_factura_y_avisa_al_colegio_y_a_la_familia_por_ntfy(self):
        lead, w = self.lead_pagado()
        c = w["cuerpo"]
        self.assertEqual(c["resultado"], {"tipo": "conciliado", "leadId": lead["id"]})
        self.assertEqual(c["factura"]["tipo"], "timbrada")
        self.assertEqual(c["ntfy"], [{"status": 200, "id": "n1"}, {"status": 200, "id": "n2"}])
        colegio, familia = self.ntfy.avisos
        self.assertEqual(colegio["url"], "https://ntfy.ejemplo.invalid/inscrito-pruebas")
        self.assertEqual(colegio["q"]["title"], "Colegio · Familia Demo (tú) inscrita y pagada")
        self.assertEqual(colegio["q"]["click"], f"https://{HOST}/?escuela={ESCUELA}")
        self.assertIn("$4,850.00 por CoDi push", colegio["mensaje"])
        self.assertEqual(familia["q"]["title"], "Familia · Colegio Aurora, S.C. (demo) recibió tu pago")
        self.assertIn("desde CLABE •••• •••• •••• ••0000", familia["mensaje"])
        textos = [e["texto"] for e in self.tablero()["bitacora"]]
        self.assertIn("ntfy → colegio · HTTP 200", textos)
        self.assertIn("ntfy → familia · HTTP 200", textos)
        # El mismo pago otra vez: ni factura nueva ni avisos.
        _, otra = self.llamar("POST", "/api/demo/aceptar", {"leadId": lead["id"]})
        self.assertEqual(otra["webhook"]["cuerpo"]["resultado"]["tipo"], "duplicado")
        self.assertNotIn("factura", otra["webhook"]["cuerpo"])
        self.assertEqual(len(self.ntfy.avisos), 2)

    def test_si_el_timbrado_falla_el_cobro_sigue_pagado_y_se_avisa_al_colegio(self):
        self.armar(facturacion=lambda e: FacturacionCaida())
        lead, w = self.lead_pagado()
        self.assertEqual(w["cuerpo"]["resultado"]["tipo"], "conciliado")
        self.assertEqual(w["cuerpo"]["factura"], {"tipo": "escalada"})
        self.assertEqual(self.ntfy.avisos[-1]["q"]["title"], "Colegio · factura sin timbrar")
        l = next(x for x in self.tablero()["leads"] if x["id"] == lead["id"])
        self.assertEqual((l["etapa"], l["factura"]["estado"], l["factura"]["intentos"]), ("pagado", "error", 3))

    def test_sin_tema_de_ntfy_no_hay_avisos_ni_red(self):
        del self.env["NTFY_TEMA"]
        _, w = self.lead_pagado()
        self.assertEqual(w["cuerpo"]["ntfy"], [])
        self.assertEqual(self.ntfy.avisos, [])


class PruebasFlow(Base):
    def flow(self, token, action="data_exchange", data=None):
        return self.llamar("POST", "/api/demo/flow", {"flowToken": token, "action": action, "data": data or {}})

    def test_flow_de_punta_a_punta_cifrado_cobro_al_contacto_y_pago(self):
        self.llamar("POST", "/api/demo/iniciar", {})
        _, r = self.llamar("POST", "/api/contactos/flow", {})
        token = r["flowToken"]
        self.assertTrue(token.startswith(ESCUELA + "."))
        _, init = self.flow(token, "INIT")
        self.assertEqual((init["status"], init["via"], init["respuesta"]["screen"]), (200, "en-proceso", "COBRO"))
        self.assertEqual(init["respuesta"]["data"]["contactos"][-1]["id"], "otro")
        self.assertTrue(init["transporte"]["X-Hub-Signature-256"].startswith("sha256="))
        self.assertTrue(init["transporte"]["respuesta_cifrada"].endswith("…"))

        _, malo = self.flow(token, data={"monto": "abc", "concepto": "Colegiatura", "contacto": "mariana", "vigencia": "30"})
        self.assertEqual(malo["respuesta"]["data"]["campo_error"], "monto")

        form = {"monto": "350.50", "concepto": "Colegiatura noviembre", "contacto": "mariana", "vigencia": "30"}
        _, ok = self.flow(token, data=form)
        p = ok["respuesta"]["data"]["extension_message_response"]["params"]
        self.assertEqual(ok["respuesta"]["screen"], "SUCCESS")
        self.assertEqual((p["celular"], p["monto"], p["contacto"]), ("•• •••• ••01", 350.5, "Mariana López (demo)"))
        # El mismo formulario otra vez: 427, no cobra dos veces.
        _, otra = self.flow(token, data=form)
        self.assertEqual((otra["status"], otra["respuesta"]), (427, {"error_msg": "Este cobro ya se envió."}))

        t = self.tablero()
        self.assertEqual(t["contactos"][0]["id"], p["cobro_id"])
        self.assertIn("X-Hub-Signature-256 ✓ · descifrado ✓", t["bitacora"][-1]["texto"])
        _, r = self.llamar("POST", "/api/demo/aceptar", {"cobroContactoId": p["cobro_id"]})
        self.assertEqual(r["webhook"]["cuerpo"]["resultado"]["tipo"], "conciliado")
        self.assertNotIn("factura", r["webhook"]["cuerpo"])  # los cobros a contactos no se facturan (igual que el TS)
        self.assertEqual(self.ntfy.avisos[-1]["q"]["title"], "Cobro CoDi pagado · Mariana López (demo)")
        self.assertEqual(self.ntfy.avisos[-1]["q"]["click"], f"https://{HOST}/?modo=contacto")

    def test_flow_token_de_otra_sesion_firma_mala_llave_publica_y_sin_configurar(self):
        self.assertEqual(self.llamar("POST", "/api/demo/flow", {"flowToken": "demo-otraescuela." + "0" * 32})[1],
                         {"error": "flow_token de otra sesión"})
        r = self.crudo("POST", "/webhooks/whatsapp-flow", crudo="{}", enc={"x-hub-signature-256": "sha256=00"})
        self.assertEqual((r["statusCode"], json.loads(r["body"])), (432, {"error": "X-Hub-Signature-256 inválida"}))
        self.assertEqual(self.crudo("GET", "/webhooks/whatsapp-flow")["statusCode"], 405)
        pem = self.crudo("GET", "/api/whatsapp-flow/llave-publica")
        self.assertEqual(pem["headers"]["Content-Type"], "text/plain; charset=utf-8")
        self.assertTrue(pem["body"].startswith("-----BEGIN PUBLIC KEY-----\n"))
        self.assertTrue(pem["body"].endswith("-----END PUBLIC KEY-----\n"))
        del self.env["WA_APP_SECRET"]
        self.assertEqual(self.llamar("POST", "/api/contactos/flow", {}),
                         (500, {"error": "WA_FLOW_PRIVATE_KEY / WA_APP_SECRET no configurados"}))


class PruebasFacturas(Base):
    def test_facturas_por_la_api_consulta_pdf_datos_fiscales_y_webhook_del_proveedor(self):
        lead, w = self.lead_pagado()
        f = next(x for x in self.tablero()["leads"] if x["id"] == lead["id"])["factura"]["factura"]
        self.assertEqual(f["uuid"], w["cuerpo"]["factura"]["uuid"])
        status, g = self.llamar("GET", f"/api/facturas/{f['id']}", consulta=f"escuela={ESCUELA}")
        self.assertEqual((status, g["leadId"]), (200, lead["id"]))
        self.assertEqual(g["ligas"]["pdf"], f"https://{HOST}/api/facturas/{f['id']}/pdf?escuela={ESCUELA}")
        pdf = self.crudo("GET", f"/api/facturas/{f['id']}/pdf", consulta=f"escuela={ESCUELA}")
        self.assertEqual(pdf["headers"]["Content-Disposition"], f'inline; filename="factura-{f["uuid"]}.pdf"')
        self.assertTrue(base64.b64decode(pdf["body"]).startswith(b"%PDF-1.4"))
        # Repetir no timbra otra.
        self.assertEqual(self.llamar("POST", "/api/facturas", {"leadId": lead["id"]})[1]["resultado"]["tipo"], "ya_facturada")
        status, s = self.llamar("POST", "/api/facturas/datos-fiscales", {"leadId": lead["id"], "rfc": "GOMA800101AB1",
                                "nombre": "Ana Gomez Demo", "codigoPostal": "03100", "regimenFiscal": "605", "usoCfdi": "D10"})
        self.assertEqual((status, s["resultado"]["tipo"]), (201, "sustituida"))
        nueva = s["resultado"]["registro"]["factura"]

        cuerpo = json.dumps({"tipo": "factura.cancelada", "factura": {**nueva, "estado": "cancelada", "motivoCancelacion": "03"}})
        ts = AHORA_MS // 1000
        enc = {"webhook-id": "msg_fac_1", "webhook-timestamp": str(ts),
               "webhook-signature": firmar_webhook(SECRETO_FACTURAS, "msg_fac_1", ts, cuerpo)}
        r = self.crudo("POST", "/webhooks/facturacion", enc=enc, crudo=cuerpo)
        self.assertEqual((r["statusCode"], json.loads(r["body"])["resultado"]["tipo"]), (200, "actualizada"))
        r = self.crudo("POST", "/webhooks/facturacion", enc=enc, crudo=cuerpo)
        self.assertEqual(json.loads(r["body"])["resultado"], {"tipo": "duplicado"})
        l = next(x for x in self.tablero()["leads"] if x["id"] == lead["id"])
        self.assertEqual(l["factura"]["estado"], "cancelada")
        self.assertEqual(self.crudo("GET", "/webhooks/facturacion")["statusCode"], 405)


class PruebasAgente(Base):
    def test_llms_txt_y_oferta_con_el_origen_publico_de_cloudfront(self):
        r = self.crudo("GET", "/llms.txt")
        self.assertEqual(r["headers"]["Content-Type"], "text/plain; charset=utf-8")
        self.assertIn(f"- Oferta estructurada (JSON): https://{HOST}/agente/oferta.json", r["body"])
        _, o = self.llamar("GET", "/agente/oferta.json")
        self.assertEqual(o["endpoints"]["apartar"], f"https://{HOST}/api/agente/apartar")
        self.assertEqual(self.llamar("GET", "/api/agente/oferta.json")[1]["schema"], "inscrito.agent-offer.v1")
        self.assertEqual(self.crudo("POST", "/llms.txt", {})["statusCode"], 405)

    def test_apartar_402_aceptar_con_payment_token_y_poll_200(self):
        status, r = self.llamar("POST", "/api/agente/apartar", {"escuela": None, "familia": "Familia Ejemplo", "grado": "Kínder 2"})
        self.assertEqual((status, r["escuela"], r["amount_mxn"]), (402, "demo-agente01", 4200))
        self.assertEqual(r["poll_url"], f"https://{HOST}/api/agente/apartar/demo-agente01.{r['lead_id']}")
        self.assertEqual(r["demo_accept_url"], f"https://{HOST}/api/demo/aceptar")
        token = r["payment_token"]
        self.assertEqual(self.llamar("GET", f"/api/agente/apartar/{token}")[0], 402)
        # La demo «acepta» con el payment_token (sin escuela en el cuerpo), como lo haría el agente.
        _, a = self.llamar("POST", "/api/demo/aceptar", {"escuela": None, "payment_token": token})
        self.assertEqual(a["webhook"]["cuerpo"]["resultado"]["tipo"], "conciliado")
        self.assertEqual(a["webhook"]["cuerpo"]["factura"]["tipo"], "timbrada")
        status, ok = self.llamar("GET", "/api/inscripcion", consulta=f"payment_token={token}")
        self.assertEqual((status, ok["status"], ok["pago"]["amount_mxn"]), (200, "inscrito", 4200))
        self.assertEqual(self.llamar("GET", "/api/agente/apartar"), (400, {"error": "falta payment_token"}))


if __name__ == "__main__":
    unittest.main()
