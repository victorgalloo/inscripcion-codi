"""Pruebas del backend del plugin «Paga con CoDi» (sin red ni AWS: pey y DynamoDB falsos).

Correr:  wordpress/aws/check.sh   (o: cd wordpress/aws && python3 -m unittest discover -s tests -v)
"""

import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "infra"))
VECTOR = os.path.join(os.path.dirname(__file__), "..", "..", "plugin", "tests", "vector-firma.json")

from cobros import app, pey  # noqa: E402
from cobros.firma import firmar  # noqa: E402
from cobros.tabla import TablaMemoria  # noqa: E402

SECRETO_WH = "whsec_" + base64.b64encode(b"secreto-webhook-de-prueba-32bytes").decode()
SECRETO_AVISO = "whsec_" + base64.b64encode(b"secreto-aviso-al-sitio-32-bytes!").decode()
LLAVE_SITIO = "llave-del-sitio-de-prueba"
AHORA = 1_765_000_000


def manejar(servicio, evento):
    return app.manejar(servicio, evento)


class PeyFalso:
    """Imita las respuestas de api.pey.mx y guarda lo que se le pidió."""

    def __init__(self):
        self.llamadas = []
        self.tx_status = "PENDING"
        self.monto = 4700

    def __call__(self, metodo, url, enc, cuerpo):
        self.llamadas.append((metodo, url, enc, json.loads(cuerpo) if cuerpo else None))
        if url.endswith("/codi/pn"):
            return 200, json.dumps({"transactionId": "TX123", "codiId": "codi9"}).encode()
        if url.endswith("/codi/qr"):
            return 201, json.dumps({"id": "QR77", "qrString": '{"TYP":20}'}).encode()
        if "/transaction/codi/qr/" in url:
            return 200, json.dumps({"items": [{"id": "TXQ", "status": self.tx_status, "amount": 4700}]}).encode()
        if "/transaction/" in url:
            return 200, json.dumps({"id": "TX123", "status": self.tx_status, "amount": self.monto,
                                    "datePaid": AHORA + 60, "metadata": {"trackingKey": "RASTREO1"}}).encode()
        return 404, b'{"error":{"type":"NOT_FOUND","message":"no"}}'


def armar():
    tabla, falso, avisos = TablaMemoria(), PeyFalso(), []
    tabla.poner({"pk": "sitio#colegio-demo", "llaveSha256": app.sha256(LLAVE_SITIO), "secretoArn": "arn:demo",
                 "avisoUrl": "https://colegio.example/wp-json/paga-con-codi/v1/aviso"})
    cred = {"arn:demo": {"peyApiKey": "sk_prueba", "peyWebhookSecret": SECRETO_WH, "avisoSecreto": SECRETO_AVISO,
                         "bankAccountId": "01CUENTA"}}
    reloj = {"t": AHORA}
    servicio = app.Servicio(
        tabla, lambda arn: cred[arn],
        cliente=lambda c: pey.ClientePey(c["peyApiKey"], c.get("bankAccountId"), transporte=falso),
        avisar=lambda url, s, c: avisos.append((url, s, c)), ahora=lambda: reloj["t"],
    )
    return servicio, tabla, falso, avisos, reloj


def evento_http(metodo, ruta, cuerpo=None, enc=None):
    base = {"x-sitio": "colegio-demo", "authorization": f"Bearer {LLAVE_SITIO}"}
    return {"rawPath": ruta, "requestContext": {"http": {"method": metodo}},
            "headers": enc if enc is not None else base, "body": json.dumps(cuerpo) if cuerpo is not None else None}


def webhook(cuerpo, id_="msg_1", ts=AHORA, secreto=SECRETO_WH):
    texto = json.dumps(cuerpo)
    enc = {"webhook-id": id_, "webhook-timestamp": str(ts), "webhook-signature": firmar(secreto, id_, ts, texto)}
    return {"rawPath": "/webhooks/pey/colegio-demo", "requestContext": {"http": {"method": "POST"}},
            "headers": enc, "body": texto}


PEDIDO = {"pedido": "wc-1042", "monto": 4700, "concepto": "Colegiatura dic 2026", "celular": "5512345678"}


class PruebasCobros(unittest.TestCase):
    def test_push_con_celular_va_a_la_cuenta_del_colegio(self):
        s, tabla, falso, _, _ = armar()
        r = manejar(s, evento_http("POST", "/cobros", PEDIDO))
        self.assertEqual(r["statusCode"], 201)
        c = json.loads(r["body"])
        self.assertEqual((c["medio"], c["estado"], c["referencia"]), ("push", "PENDIENTE", "1042"))
        self.assertEqual(c["celular"], "•• •••• ••78")  # nunca se guarda ni se devuelve el celular completo
        metodo, url, enc, cuerpo = falso.llamadas[0]
        self.assertEqual(url, "https://api.pey.mx/codi/pn")
        self.assertEqual(enc["Authorization"], "Bearer sk_prueba")
        self.assertEqual(cuerpo["bankAccountId"], "01CUENTA")
        self.assertNotIn("applicationFee", cuerpo)  # la familia paga exactamente el monto
        self.assertNotIn("5512345678", json.dumps(list(tabla.items.values())))

    def test_sin_celular_es_qr(self):
        s, _, falso, _, _ = armar()
        c = json.loads(manejar(s, evento_http("POST", "/cobros", {**PEDIDO, "celular": ""}))["body"])
        self.assertEqual((c["medio"], c["qrString"]), ("qr", '{"TYP":20}'))
        self.assertEqual(falso.llamadas[0][3]["generateImage"], False)

    def test_llave_incorrecta_o_sin_sitio_da_401(self):
        s, _, falso, _, _ = armar()
        malo = {"x-sitio": "colegio-demo", "authorization": "Bearer otra"}
        self.assertEqual(manejar(s, evento_http("POST", "/cobros", PEDIDO, malo))["statusCode"], 401)
        self.assertEqual(manejar(s, evento_http("POST", "/cobros", PEDIDO, {}))["statusCode"], 401)
        self.assertEqual(falso.llamadas, [])

    def test_validaciones_dan_400(self):
        s, _, _, _, _ = armar()
        for malo in ({**PEDIDO, "monto": 0}, {**PEDIDO, "monto": 10.555}, {**PEDIDO, "concepto": "x" * 41},
                     {**PEDIDO, "celular": "55"}, {**PEDIDO, "pedido": ""}):
            self.assertEqual(manejar(s, evento_http("POST", "/cobros", malo))["statusCode"], 400, malo)

    def test_webhook_firmado_marca_pagado_y_avisa_al_sitio_una_sola_vez(self):
        s, tabla, _, avisos, _ = armar()
        c = json.loads(manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        pago = {"type": "codi.pn.payment_received", "amount": 4700, "transactionId": "TX123", "datePaid": AHORA + 30,
                "numRef": "1042", "concept": "Colegiatura dic 2026", "metadata": {"trackingKey": "RASTREO1"}}
        self.assertEqual(manejar(s, webhook(pago))["statusCode"], 200)
        self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "PAGADO")
        self.assertEqual(len(avisos), 1)
        self.assertEqual(avisos[0][2]["pedido"], "wc-1042")
        repetido = json.loads(manejar(s, webhook(pago))["body"])
        self.assertTrue(repetido.get("repetido"))
        self.assertEqual(len(avisos), 1)
        estado = json.loads(manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual((estado["estado"], estado["claveRastreo"]), ("PAGADO", "RASTREO1"))

    def test_webhook_de_qr_se_casa_por_el_id_del_qr(self):
        s, tabla, _, _, _ = armar()
        c = json.loads(manejar(s, evento_http("POST", "/cobros", {**PEDIDO, "celular": None}))["body"])
        pago = {"type": "codi.qr.payment_received", "amount": 4700, "transactionId": "TXQ", "codiQrId": "QR77"}
        manejar(s, webhook(pago))
        self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "PAGADO")

    def test_webhook_con_firma_mala_o_viejo_se_rechaza(self):
        s, _, _, _, _ = armar()
        pago = {"type": "codi.pn.payment_received", "amount": 4700, "transactionId": "TX123"}
        self.assertEqual(manejar(s, webhook(pago, secreto=SECRETO_AVISO))["statusCode"], 401)
        self.assertEqual(manejar(s, webhook(pago, ts=AHORA - 3600))["statusCode"], 401)

    def test_monto_distinto_queda_para_revisar(self):
        s, tabla, _, avisos, _ = armar()
        c = json.loads(manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        manejar(s, webhook({"type": "codi.pn.payment_received", "amount": 47, "transactionId": "TX123"}))
        self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "REVISAR")
        self.assertEqual(avisos, [])

    def test_vencido_se_pregunta_a_pey_porque_no_avisa_rechazos(self):
        s, _, falso, _, reloj = armar()
        c = json.loads(manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        estado = json.loads(manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual(estado["estado"], "PENDIENTE")
        self.assertEqual(len(falso.llamadas), 1)  # antes de vencer no se molesta a pey
        reloj["t"] = AHORA + 1801
        estado = json.loads(manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual(estado["estado"], "VENCIDO")
        self.assertTrue(falso.llamadas[-1][1].endswith("/transaction/TX123"))

    def test_vencido_pero_pagado_en_pey_queda_pagado(self):
        s, _, falso, _, reloj = armar()
        c = json.loads(manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        falso.tx_status, reloj["t"] = "PAID", AHORA + 1801
        estado = json.loads(manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual(estado["estado"], "PAGADO")

    def test_un_sitio_no_ve_cobros_de_otro(self):
        s, tabla, _, _, _ = armar()
        c = json.loads(manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        tabla.poner({"pk": "sitio#otro", "llaveSha256": app.sha256("x"), "secretoArn": "arn:demo"})
        r = manejar(s, evento_http("GET", f"/cobros/{c['id']}", enc={"x-sitio": "otro", "authorization": "Bearer x"}))
        self.assertEqual(r["statusCode"], 404)

    def test_error_de_pey_da_502_sin_filtrar_la_llave(self):
        s, _, _, _, _ = armar()
        s.cliente = lambda c: pey.ClientePey(c["peyApiKey"], transporte=lambda *a: (
            422, b'{"error":{"type":"VALIDATION","message":"phoneNumber"}}'))
        r = manejar(s, evento_http("POST", "/cobros", PEDIDO))
        self.assertEqual(r["statusCode"], 502)
        self.assertNotIn("sk_prueba", r["body"])

    def test_vencido_pagado_en_pey_sin_monto_o_con_otro_monto_queda_para_revisar(self):
        for monto in (None, 47):
            s, tabla, falso, _, reloj = armar()
            c = json.loads(manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
            falso.tx_status, reloj["t"] = "PAID", AHORA + 1801
            falso.monto = monto
            estado = json.loads(manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
            self.assertEqual(estado["estado"], "REVISAR", monto)
            self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "REVISAR")

    def test_aviso_de_pey_sin_cobro_no_queda_visto_y_el_reintento_concilia(self):
        s, tabla, _, avisos, _ = armar()
        pago = {"type": "codi.pn.payment_received", "amount": 4700, "transactionId": "TX123"}
        r = json.loads(manejar(s, webhook(pago))["body"])
        self.assertEqual(r.get("ignorado"), "Cobro desconocido")
        self.assertIsNone(tabla.obtener("evento#msg_1"))
        c = json.loads(manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])  # el cobro ya guardado
        self.assertEqual(json.loads(manejar(s, webhook(pago))["body"]), {"ok": True})
        self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "PAGADO")
        self.assertEqual(len(avisos), 1)

    def test_montos_iguales_en_centavos_y_sin_monto_nunca(self):
        self.assertTrue(app.montos_iguales(4850, 4850.0))
        self.assertTrue(app.montos_iguales(0.1 + 0.2, 0.3))
        self.assertFalse(app.montos_iguales(4850, 4850.01))
        for malo in (None, "4850", True, float("nan")):
            self.assertFalse(app.montos_iguales(malo, 4850), malo)

    def test_aviso_al_sitio_da_la_misma_firma_que_verifica_el_plugin_php(self):
        with open(VECTOR, encoding="utf-8") as f:
            v = json.load(f)
        self.assertEqual(firmar(v["secreto"], v["webhookId"], v["timestamp"], v["cuerpo"]), v["firma"])
        self.assertEqual(json.loads(v["cuerpo"])["type"], "cobro.pagado")


class PruebasAltaSitio(unittest.TestCase):
    def test_alta_genera_llaves_y_guarda_solo_el_sha256(self):
        import alta_sitio  # noqa: PLC0415 — vive en infra/

        a = alta_sitio.armar_alta("colegio-demo", "https://colegio.example/wp-json/paga-con-codi/v1/aviso",
                                  azar=lambda n: b"\x01" * n)
        self.assertEqual(a["nombreSecreto"], "paga-con-codi/colegio-demo")
        self.assertEqual(a["item"]["llaveSha256"], app.sha256(a["llaveSitio"]))
        self.assertNotIn(a["llaveSitio"], json.dumps(a["item"]))
        self.assertEqual(a["secreto"]["avisoSecreto"], a["secretoAviso"])
        self.assertTrue(a["secretoAviso"].startswith("whsec_"))
        self.assertEqual(set(a["secreto"]), {"peyApiKey", "peyWebhookSecret", "bankAccountId", "avisoSecreto"})
        self.assertEqual(a["webhookPey"], "/webhooks/pey/colegio-demo")
        # El servicio acepta la llave generada.
        s, tabla, _, _, _ = armar()
        tabla.poner({**a["item"], "secretoArn": "arn:demo"})
        enc = {"x-sitio": "colegio-demo", "authorization": f"Bearer {a['llaveSitio']}"}
        self.assertEqual(manejar(s, evento_http("POST", "/cobros", PEDIDO, enc))["statusCode"], 201)

    def test_alta_rechaza_sitio_o_url_invalidos(self):
        import alta_sitio  # noqa: PLC0415

        for sitio, url in (("Colegio Demo", "https://c.example/a"), ("ok-sitio", "http://c.example/a"),
                           ("ok-sitio", "https://usuario:clave@c.example/a"), ("-x", "https://c.example/a")):
            with self.assertRaises(ValueError, msg=(sitio, url)):
                alta_sitio.armar_alta(sitio, url)


if __name__ == "__main__":
    unittest.main()
