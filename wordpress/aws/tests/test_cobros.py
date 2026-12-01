"""Pruebas del backend AWS del plugin «Paga con CoDi» (sin red ni AWS: pey y DynamoDB falsos).

Correr:  cd wordpress/aws && python3 -m unittest discover -s tests -v
"""

import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from cobros import app, pey  # noqa: E402

SECRETO_WH = "whsec_" + base64.b64encode(b"secreto-webhook-de-prueba-32bytes").decode()
SECRETO_AVISO = "whsec_" + base64.b64encode(b"secreto-aviso-al-sitio-32-bytes!").decode()
LLAVE_SITIO = "llave-del-sitio-de-prueba"
AHORA = 1_765_000_000


class TablaMemoria:
    def __init__(self):
        self.items = {}

    def obtener(self, pk):
        return dict(self.items[pk]) if pk in self.items else None

    def poner(self, item, solo_si_nuevo=False):
        if solo_si_nuevo and item["pk"] in self.items:
            return False
        self.items[item["pk"]] = {k: v for k, v in item.items() if v is not None}
        return True

    def actualizar(self, pk, campos):
        self.items[pk].update(campos)


class PeyFalso:
    """Imita las respuestas de api.pey.mx y guarda lo que se le pidió."""

    def __init__(self):
        self.llamadas = []
        self.tx_status = "PENDING"

    def __call__(self, metodo, url, enc, cuerpo):
        self.llamadas.append((metodo, url, enc, json.loads(cuerpo) if cuerpo else None))
        if url.endswith("/codi/pn"):
            return 200, json.dumps({"transactionId": "TX123", "codiId": "codi9"}).encode()
        if url.endswith("/codi/qr"):
            return 201, json.dumps({"id": "QR77", "qrString": '{"TYP":20}'}).encode()
        if "/transaction/codi/qr/" in url:
            return 200, json.dumps({"items": [{"id": "TXQ", "status": self.tx_status, "amount": 4700}]}).encode()
        if "/transaction/" in url:
            return 200, json.dumps({"id": "TX123", "status": self.tx_status, "amount": 4700,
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
    enc = {"webhook-id": id_, "webhook-timestamp": str(ts), "webhook-signature": pey.firmar(secreto, id_, ts, texto)}
    return {"rawPath": "/webhooks/pey/colegio-demo", "requestContext": {"http": {"method": "POST"}},
            "headers": enc, "body": texto}


PEDIDO = {"pedido": "wc-1042", "monto": 4700, "concepto": "Colegiatura dic 2026", "celular": "5512345678"}


class PruebasCobros(unittest.TestCase):
    def test_push_con_celular_va_a_la_cuenta_del_colegio(self):
        s, tabla, falso, _, _ = armar()
        r = app.manejar(s, evento_http("POST", "/cobros", PEDIDO))
        self.assertEqual(r["statusCode"], 201)
        c = json.loads(r["body"])
        self.assertEqual((c["medio"], c["estado"], c["referencia"]), ("push", "PENDIENTE", "1042"))
        self.assertEqual(c["celular"], "•• •••• ••78")  # nunca se guarda ni se devuelve el celular completo
        metodo, url, enc, cuerpo = falso.llamadas[0]
        self.assertEqual(url, "https://api.pey.mx/codi/pn")
        self.assertEqual(enc["Authorization"], "Bearer sk_prueba")
        self.assertEqual(cuerpo["bankAccountId"], "01CUENTA")
        self.assertNotIn("applicationFee", cuerpo)  # la familia paga exactamente el monto
        self.assertNotIn("5512345678", json.dumps(tabla.items))

    def test_sin_celular_es_qr(self):
        s, _, falso, _, _ = armar()
        c = json.loads(app.manejar(s, evento_http("POST", "/cobros", {**PEDIDO, "celular": ""}))["body"])
        self.assertEqual((c["medio"], c["qrString"]), ("qr", '{"TYP":20}'))
        self.assertEqual(falso.llamadas[0][3]["generateImage"], False)

    def test_llave_incorrecta_o_sin_sitio_da_401(self):
        s, _, falso, _, _ = armar()
        malo = {"x-sitio": "colegio-demo", "authorization": "Bearer otra"}
        self.assertEqual(app.manejar(s, evento_http("POST", "/cobros", PEDIDO, malo))["statusCode"], 401)
        self.assertEqual(app.manejar(s, evento_http("POST", "/cobros", PEDIDO, {}))["statusCode"], 401)
        self.assertEqual(falso.llamadas, [])

    def test_validaciones_dan_400(self):
        s, _, _, _, _ = armar()
        for malo in ({**PEDIDO, "monto": 0}, {**PEDIDO, "monto": 10.555}, {**PEDIDO, "concepto": "x" * 41},
                     {**PEDIDO, "celular": "55"}, {**PEDIDO, "pedido": ""}):
            self.assertEqual(app.manejar(s, evento_http("POST", "/cobros", malo))["statusCode"], 400, malo)

    def test_webhook_firmado_marca_pagado_y_avisa_al_sitio_una_sola_vez(self):
        s, tabla, _, avisos, _ = armar()
        c = json.loads(app.manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        pago = {"type": "codi.pn.payment_received", "amount": 4700, "transactionId": "TX123", "datePaid": AHORA + 30,
                "numRef": "1042", "concept": "Colegiatura dic 2026", "metadata": {"trackingKey": "RASTREO1"}}
        self.assertEqual(app.manejar(s, webhook(pago))["statusCode"], 200)
        self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "PAGADO")
        self.assertEqual(len(avisos), 1)
        self.assertEqual(avisos[0][2]["pedido"], "wc-1042")
        repetido = json.loads(app.manejar(s, webhook(pago))["body"])
        self.assertTrue(repetido.get("repetido"))
        self.assertEqual(len(avisos), 1)
        estado = json.loads(app.manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual((estado["estado"], estado["claveRastreo"]), ("PAGADO", "RASTREO1"))

    def test_webhook_de_qr_se_casa_por_el_id_del_qr(self):
        s, tabla, _, _, _ = armar()
        c = json.loads(app.manejar(s, evento_http("POST", "/cobros", {**PEDIDO, "celular": None}))["body"])
        pago = {"type": "codi.qr.payment_received", "amount": 4700, "transactionId": "TXQ", "codiQrId": "QR77"}
        app.manejar(s, webhook(pago))
        self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "PAGADO")

    def test_webhook_con_firma_mala_o_viejo_se_rechaza(self):
        s, _, _, _, _ = armar()
        pago = {"type": "codi.pn.payment_received", "amount": 4700, "transactionId": "TX123"}
        self.assertEqual(app.manejar(s, webhook(pago, secreto=SECRETO_AVISO))["statusCode"], 401)
        self.assertEqual(app.manejar(s, webhook(pago, ts=AHORA - 3600))["statusCode"], 401)

    def test_monto_distinto_queda_para_revisar(self):
        s, tabla, _, avisos, _ = armar()
        c = json.loads(app.manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        app.manejar(s, webhook({"type": "codi.pn.payment_received", "amount": 47, "transactionId": "TX123"}))
        self.assertEqual(tabla.obtener(f"cobro#{c['id']}")["estado"], "REVISAR")
        self.assertEqual(avisos, [])

    def test_vencido_se_pregunta_a_pey_porque_no_avisa_rechazos(self):
        s, _, falso, _, reloj = armar()
        c = json.loads(app.manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        estado = json.loads(app.manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual(estado["estado"], "PENDIENTE")
        self.assertEqual(len(falso.llamadas), 1)  # antes de vencer no se molesta a pey
        reloj["t"] = AHORA + 1801
        estado = json.loads(app.manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual(estado["estado"], "VENCIDO")
        self.assertTrue(falso.llamadas[-1][1].endswith("/transaction/TX123"))

    def test_vencido_pero_pagado_en_pey_queda_pagado(self):
        s, _, falso, _, reloj = armar()
        c = json.loads(app.manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        falso.tx_status, reloj["t"] = "PAID", AHORA + 1801
        estado = json.loads(app.manejar(s, evento_http("GET", f"/cobros/{c['id']}"))["body"])
        self.assertEqual(estado["estado"], "PAGADO")

    def test_un_sitio_no_ve_cobros_de_otro(self):
        s, tabla, _, _, _ = armar()
        c = json.loads(app.manejar(s, evento_http("POST", "/cobros", PEDIDO))["body"])
        tabla.poner({"pk": "sitio#otro", "llaveSha256": app.sha256("x"), "secretoArn": "arn:demo"})
        r = app.manejar(s, evento_http("GET", f"/cobros/{c['id']}", enc={"x-sitio": "otro", "authorization": "Bearer x"}))
        self.assertEqual(r["statusCode"], 404)

    def test_error_de_pey_da_502_sin_filtrar_la_llave(self):
        s, _, _, _, _ = armar()
        s.cliente = lambda c: pey.ClientePey(c["peyApiKey"], transporte=lambda *a: (
            422, b'{"error":{"type":"VALIDATION","message":"phoneNumber"}}'))
        r = app.manejar(s, evento_http("POST", "/cobros", PEDIDO))
        self.assertEqual(r["statusCode"], 502)
        self.assertNotIn("sk_prueba", r["body"])


if __name__ == "__main__":
    unittest.main()
