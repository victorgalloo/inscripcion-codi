"""Backend local del banco de pruebas: el MISMO código de `wordpress/aws/cobros/` detrás de un servidor HTTP
mínimo, con la tabla en memoria y un pey falso. No sale nada a internet: ni pey ni AWS.

  :443   HTTPS (certificado de una CA de prueba)  → cobros.app.manejar(), como lo haría API Gateway (payload 2.0)
  :8100  HTTP, solo dentro del contenedor          → pey falso: /codi/pn, /codi/qr, /transaction/…
  :8000  HTTP de control (publicado en 127.0.0.1)  → lo usa pruebas.mjs:
           GET  /_banco/alta       el sitio dado de alta (llave del sitio y secreto del aviso, ficticios)
           GET  /_banco/pey        lo que pey falso recibió (cobros con su monto, celular y concepto)
           GET  /_banco/avisos     los avisos que el backend mandó al sitio (para repetirlos tal cual)
           POST /_banco/pagar      {cobro, monto?, sinAviso?}: pey falso «paga» y manda su webhook firmado al
                                   backend (por HTTPS, a /webhooks/pey/<sitio>); el backend avisa al sitio
           POST /_banco/repetir    {cobro}: vuelve a mandar al backend el MISMO webhook de pey (mismo webhook-id)

El sitio se da de alta con `armar_alta()` de `infra/alta_sitio.py` (la misma función del alta real); solo se
cambia la URL del aviso a la del contenedor de WordPress (http, red interna de Docker).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/banco")
sys.path.insert(0, "/banco/infra")
from alta_sitio import armar_alta  # noqa: E402
from cobros import app, firma, pey  # noqa: E402
from cobros.tabla import TablaMemoria  # noqa: E402

SITIO = "colegio-prueba"
AVISO_URL = os.environ.get("AVISO_URL", "http://wordpress/wp-json/paga-con-codi/v1/aviso")
PEY_BASE = "http://127.0.0.1:8100"
CERTS = os.environ.get("CERTS", "/pcc-certs")

alta = armar_alta(SITIO, "https://colegio.example/wp-json/paga-con-codi/v1/aviso", "Colegio Ejemplo (ficticio)")
CRED = {**alta["secreto"], "peyApiKey": "sk_prueba_" + secrets.token_hex(8),
        "peyWebhookSecret": "whsec_" + base64.b64encode(secrets.token_bytes(24)).decode(),
        "bankAccountId": "cuenta-ficticia"}
tabla = TablaMemoria()
tabla.poner({**alta["item"], "avisoUrl": AVISO_URL, "secretoArn": "arn:ficticio:" + alta["nombreSecreto"]})

candado = threading.Lock()
PEY: dict[str, dict] = {}       # peyId → {medio, monto, celular, concepto, pagado, ...}
WEBHOOKS: dict[str, dict] = {}  # cobroId → último webhook de pey (para repetirlo)
AVISOS: list[dict] = []         # avisos que el backend mandó al sitio
SIN_AVISO: set[str] = set()     # cobros cuyo aviso al sitio «se pierde» (para probar el cron)


def avisar(url: str, secreto: str, cobro: dict) -> None:
    """Envuelve app.avisar_sitio: registra el aviso exacto (encabezados y cuerpo) y luego lo manda de verdad."""
    if cobro["id"] in SIN_AVISO:
        AVISOS.append({"cobro": cobro["id"], "perdido": True})
        return
    original = pey.transporte_urllib

    def registrar(metodo, url_, enc, cuerpo):
        status, r = original(metodo, url_, enc, cuerpo)
        AVISOS.append({"cobro": cobro["id"], "url": url_, "encabezados": enc, "cuerpo": cuerpo.decode(),
                       "status": status, "respuesta": r.decode(errors="replace")})
        return status, r

    pey.transporte_urllib = registrar
    try:
        app.avisar_sitio(url, secreto, cobro)
    finally:
        pey.transporte_urllib = original


servicio = app.Servicio(
    tabla, lambda _arn: CRED,
    cliente=lambda c: pey.ClientePey(c["peyApiKey"], c.get("bankAccountId"), base=PEY_BASE),
    avisar=avisar,
)


class Base(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: D401
        sys.stderr.write(f"[{self.__class__.__name__}] {fmt % args}\n")

    def leer(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def responder(self, status: int, cuerpo, tipo="application/json; charset=utf-8"):
        datos = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)


class Backend(Base):
    """Lo que haría API Gateway: arma el evento de payload 2.0 y llama al handler de la Lambda."""

    def _evento(self):
        cuerpo = self.leer()
        ruta = self.path.split("?")[0]
        evento = {"rawPath": ruta, "headers": {k: v for k, v in self.headers.items()},
                  "requestContext": {"http": {"method": self.command, "path": ruta}},
                  "body": cuerpo.decode() if cuerpo else None, "isBase64Encoded": False}
        r = app.manejar(servicio, evento)
        self.responder(r["statusCode"], r["body"].encode())

    do_GET = do_POST = _evento


class PeyFalso(Base):
    def do_POST(self):
        if self.headers.get("Authorization") != f"Bearer {CRED['peyApiKey']}":
            return self.responder(401, {"error": {"type": "AUTH", "message": "llave"}})
        d = json.loads(self.leer() or b"{}")
        if self.path == "/codi/pn":
            tx = "tx_" + secrets.token_hex(6)
            with candado:
                PEY[tx] = {"medio": "push", "monto": d["amount"], "celular": d["phoneNumber"],
                           "concepto": d["concept"], "metadatos": d.get("metadata"), "pagado": False, "creado": time.time()}
            return self.responder(200, {"transactionId": tx, "codiId": "codi_" + tx[3:]})
        if self.path == "/codi/qr":
            qid = "qr_" + secrets.token_hex(6)
            with candado:
                PEY[qid] = {"medio": "qr", "monto": d["amount"], "celular": None, "concepto": d["concept"],
                            "metadatos": d.get("metadata"), "pagado": False, "creado": time.time()}
            qr = json.dumps({"TYP": 19, "v": {"DEV": "00000000000000000000"}, "ic": {"IDC": qid, "SER": 1}, "nota": "QR ficticio de prueba"})
            return self.responder(201, {"id": qid, "qrString": qr})
        self.responder(404, {"error": {"type": "NOT_FOUND", "message": self.path}})

    def do_GET(self):
        partes = self.path.strip("/").split("/")
        if partes[:3] == ["transaction", "codi", "qr"] and len(partes) == 4:
            c = PEY.get(partes[3])
            items = [{"id": c["tx"], "status": "PAID", "amount": c["montoPagado"]}] if c and c["pagado"] else []
            return self.responder(200, {"items": items})
        if partes[:1] == ["transaction"] and len(partes) == 2:
            c = PEY.get(partes[1])
            if not c:
                return self.responder(404, {"error": {"type": "NOT_FOUND", "message": "tx"}})
            return self.responder(200, {"id": partes[1], "status": "PAID" if c["pagado"] else "PENDING",
                                        **({"amount": c["montoPagado"]} if c["pagado"] else {})})
        self.responder(404, {"error": {"type": "NOT_FOUND", "message": self.path}})


def mandar_webhook(cuerpo: str, id_: str) -> dict:
    ts = int(time.time())
    enc = {"Content-Type": "application/json", "webhook-id": id_, "webhook-timestamp": str(ts),
           "webhook-signature": firma.firmar(CRED["peyWebhookSecret"], id_, ts, cuerpo)}
    ctx = ssl.create_default_context(cafile=f"{CERTS}/ca.pem")
    req = urllib.request.Request(f"https://backend/webhooks/pey/{SITIO}", data=cuerpo.encode(), headers=enc, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20, context=ctx) as r:  # noqa: S310
            return {"status": r.status, "respuesta": json.loads(r.read() or b"{}")}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "respuesta": json.loads(e.read() or b"{}")}


class Control(Base):
    def do_GET(self):
        if self.path == "/_banco/alta":
            return self.responder(200, {"sitio": SITIO, "llave": alta["llaveSitio"], "avisoSecreto": alta["secretoAviso"]})
        if self.path == "/_banco/pey":
            return self.responder(200, PEY)
        if self.path == "/_banco/avisos":
            return self.responder(200, AVISOS)
        if self.path == "/_banco/salud":
            return self.responder(200, {"ok": True})
        self.responder(404, {"error": "ruta"})

    def do_POST(self):
        d = json.loads(self.leer() or b"{}")
        cobro = tabla.obtener(f"cobro#{d.get('cobro', '')}")
        if not cobro:
            return self.responder(404, {"error": "cobro desconocido"})
        if self.path == "/_banco/pagar":
            c = PEY[cobro["peyId"]]
            monto = d.get("monto", c["monto"])
            tx = cobro["peyId"] if c["medio"] == "push" else "tx_" + secrets.token_hex(6)
            with candado:
                c.update(pagado=True, montoPagado=monto, tx=tx)
            if d.get("sinAviso"):
                SIN_AVISO.add(d["cobro"])
            evento = {"type": f"codi.{'pn' if c['medio'] == 'push' else 'qr'}.payment_received", "transactionId": tx,
                      "amount": monto, "datePaid": "2026-12-02T10:00:00Z", "metadata": {"trackingKey": "RASTREO" + tx[-6:].upper()}}
            if c["medio"] == "qr":
                evento["codiQrId"] = cobro["peyId"]
            if d.get("soloPey"):  # pagado en pey, pero el webhook nunca llega al backend
                return self.responder(200, {"pagado": True, "webhook": None})
            cuerpo, id_ = json.dumps(evento), "msg_" + secrets.token_hex(8)
            WEBHOOKS[d["cobro"]] = {"cuerpo": cuerpo, "id": id_}
            return self.responder(200, {"pagado": True, "webhook": mandar_webhook(cuerpo, id_)})
        if self.path == "/_banco/repetir":
            w = WEBHOOKS.get(d["cobro"])
            if not w:
                return self.responder(404, {"error": "sin webhook"})
            return self.responder(200, {"webhook": mandar_webhook(w["cuerpo"], w["id"])})
        self.responder(404, {"error": "ruta"})


def servir(clase, puerto: int, tls: bool = False) -> ThreadingHTTPServer:
    s = ThreadingHTTPServer(("0.0.0.0", puerto), clase)
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(f"{CERTS}/backend.pem", f"{CERTS}/backend.key")
        s.socket = ctx.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


if __name__ == "__main__":
    servir(PeyFalso, 8100)
    servir(Backend, 443, tls=True)
    print("backend listo: https :443, pey falso :8100, control :8000", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8000), Control).serve_forever()
