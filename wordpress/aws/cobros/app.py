"""Lambda del plugin «Paga con CoDi» para sitios de colegios en WordPress (bounty WordPress de pey).

API Gateway (HTTP API, payload 2.0) → esta Lambda → API de pey · DynamoDB (su propia tabla).
Es el entregable separable del bounty: vive solo en `wordpress/` y no importa nada de Inscrito (`aws/`).

  POST /cobros                  El sitio WordPress pide un cobro CoDi para un pedido o colegiatura.
                                Con celular → push CoDi al banco de la familia; sin celular → QR.
  GET  /cobros/{id}             Estado del cobro (el plugin lo consulta mientras la familia paga).
                                Si sigue pendiente y ya venció, se pregunta a pey (no avisa rechazos).
  POST /webhooks/pey/{sitioId}  pey avisa el pago (firma Standard Webhooks) → cobro PAGADO, idempotente por
                                `webhook-id`, monto comparado, y aviso firmado al sitio WordPress.

Auth del sitio: `X-Sitio` + `Authorization: Bearer <llave del sitio>`; en la tabla solo vive el SHA-256 de la
llave. Las llaves de pey de cada colegio viven en Secrets Manager (`paga-con-codi/<sitio>`), nunca en la tabla.
Cada colegio es titular de su cuenta de pey y de su CLABE: el plugin solo opera la integración.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import secrets
import time
from typing import Any, Callable

from . import firma, pey
from .tabla import Tabla, TablaDynamo

RETENCION_SEGUNDOS = 400 * 24 * 3600  # TTL: un ciclo escolar y algo más
RETENCION_EVENTOS = 7 * 24 * 3600


def sha256(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


class Servicio:
    """La lógica, sin AWS: la Lambda la arma con DynamoDB, Secrets Manager y urllib."""

    def __init__(self, tabla: Tabla, credenciales: Callable[[str], dict[str, str]],
                 cliente: Callable[[dict[str, str]], pey.ClientePey] | None = None,
                 avisar: Callable[[str, str, dict[str, Any]], None] | None = None,
                 ahora: Callable[[], int] = lambda: int(time.time())):
        self.tabla = tabla
        self.credenciales = credenciales  # secretoArn → {peyApiKey, peyWebhookSecret, bankAccountId?, avisoSecreto}
        self.cliente = cliente or (lambda c: pey.ClientePey(c["peyApiKey"], c.get("bankAccountId")))
        self.avisar = avisar or avisar_sitio
        self.ahora = ahora

    # ───────── sitio ─────────
    def autenticar(self, encabezados: dict[str, str]) -> dict[str, Any] | None:
        sitio_id = encabezados.get("x-sitio", "")
        auth = encabezados.get("authorization", "")
        if not sitio_id or not auth.startswith("Bearer "):
            return None
        sitio = self.tabla.obtener(f"sitio#{sitio_id}")
        if not sitio or not hmac.compare_digest(sitio.get("llaveSha256", ""), sha256(auth[7:])):
            return None
        return {**sitio, "sitioId": sitio_id}

    # ───────── cobros ─────────
    def crear_cobro(self, sitio: dict[str, Any], datos: dict[str, Any]) -> dict[str, Any]:
        pedido = str(datos.get("pedido") or "")[:64]
        if not pedido:
            raise pey.ErrorValidacion("Falta el pedido de WordPress")
        try:
            vigencia = int(datos.get("vigencia") or 1800)
        except (TypeError, ValueError) as e:
            raise pey.ErrorValidacion(f"La vigencia mínima es de {pey.VIGENCIA_MIN} segundos") from e
        solicitud = {
            "montoMXN": datos.get("monto"), "concepto": str(datos.get("concepto") or ""),
            "referencia": str(datos.get("referencia") or "")[:7] or _referencia(pedido),
            "vigenciaSegundos": vigencia,
            "metadatos": {"sitio": sitio["sitioId"], "pedido": pedido},
        }
        celular = str(datos.get("celular") or "").strip()
        cli = self.cliente(self.credenciales(sitio["secretoArn"]))
        if celular:
            r = cli.crear_cobro_push(celular, solicitud)
            medio, pey_id = "push", r["transaccionId"]
        else:
            r = cli.crear_cobro_qr(solicitud)
            medio, pey_id = "qr", r["id"]
        ahora = self.ahora()
        cobro = {
            "pk": f"cobro#{secrets.token_hex(10)}", "sitioId": sitio["sitioId"], "pedido": pedido,
            "medio": medio, "peyId": pey_id, "monto": solicitud["montoMXN"], "concepto": solicitud["concepto"],
            "referencia": solicitud["referencia"], "estado": "PENDIENTE", "creadoEn": ahora,
            "expiraEn": ahora + solicitud["vigenciaSegundos"], "ttl": ahora + RETENCION_SEGUNDOS,
            "celular": pey.enmascarar_celular(celular) if celular else None, "qrString": r.get("qrString"),
        }
        self.tabla.poner(cobro)
        self.tabla.poner({"pk": f"pey#{pey_id}", "cobroId": cobro["pk"][6:], "ttl": cobro["ttl"]})
        return publico(cobro)

    def estado_cobro(self, sitio: dict[str, Any], cobro_id: str) -> dict[str, Any] | None:
        cobro = self.tabla.obtener(f"cobro#{cobro_id}")
        if not cobro or cobro["sitioId"] != sitio["sitioId"]:
            return None
        if cobro["estado"] == "PENDIENTE" and self.ahora() >= cobro["expiraEn"]:
            cli = self.cliente(self.credenciales(sitio["secretoArn"]))
            e = cli.estado_cobro(cobro["medio"], cobro["peyId"])
            if e["estado"] == "PAGADO" and not montos_iguales(e.get("montoMXN"), cobro["monto"]):
                # Un pago que pey reporta sin monto, o con otro monto, no se concilia: queda para revisar.
                self.tabla.actualizar(cobro["pk"], {"estado": "REVISAR", "montoRecibido": e.get("montoMXN")})
                cobro = {**cobro, "estado": "REVISAR"}
            elif e["estado"] == "PAGADO":
                cobro = self._marcar_pagado(cobro, e.get("transaccionId"), e.get("pagadoEn"), e.get("claveRastreo"))
            else:
                self.tabla.actualizar(cobro["pk"], {"estado": "VENCIDO"})
                cobro = {**cobro, "estado": "VENCIDO"}
        return publico(cobro)

    # ───────── webhook de pey ─────────
    def webhook(self, sitio_id: str, encabezados: dict[str, str], cuerpo: str) -> tuple[int, dict[str, Any]]:
        sitio = self.tabla.obtener(f"sitio#{sitio_id}")
        if not sitio:
            return 404, {"error": "Sitio desconocido"}
        cred = self.credenciales(sitio["secretoArn"])
        v = firma.verificar(cred["peyWebhookSecret"], encabezados, cuerpo, self.ahora())
        if not v["ok"]:
            return 401, {"error": v["motivo"]}
        if self.tabla.obtener(f"evento#{v['id']}"):
            return 200, {"ok": True, "repetido": True}
        try:
            pago = pey.interpretar_evento(json.loads(cuerpo))
        except ValueError as e:  # ErrorValidacion y JSON inválido
            return 200, {"ok": True, "ignorado": str(e)}  # 200 para que pey no reintente eventos ajenos
        # El push se identifica por su transacción; el QR, por el id del QR que se pagó.
        pey_id = pago["transaccionId"] if pago["medio"] == "push" else pago.get("cobroId")
        enlace = self.tabla.obtener(f"pey#{pey_id}")
        cobro = enlace and self.tabla.obtener(f"cobro#{enlace['cobroId']}")
        if not cobro or cobro["sitioId"] != sitio_id:
            # No se marca visto: si pey lo vuelve a mandar con el cobro ya guardado, se concilia.
            return 200, {"ok": True, "ignorado": "Cobro desconocido"}
        # Visto solo cuando ya se sabe a qué cobro va; la escritura condicional frena dos entregas a la vez.
        if not self.tabla.poner({"pk": f"evento#{v['id']}", "ttl": self.ahora() + RETENCION_EVENTOS}, solo_si_nuevo=True):
            return 200, {"ok": True, "repetido": True}
        if not montos_iguales(pago["montoMXN"], cobro["monto"]):
            self.tabla.actualizar(cobro["pk"], {"estado": "REVISAR", "montoRecibido": pago["montoMXN"]})
            return 200, {"ok": True, "revisar": "El monto pagado no coincide"}
        if cobro["estado"] != "PAGADO":
            cobro = self._marcar_pagado(cobro, pago["transaccionId"], pago.get("pagadoEn"), pago.get("claveRastreo"))
            if sitio.get("avisoUrl"):
                self.avisar(sitio["avisoUrl"], cred["avisoSecreto"], publico(cobro))
        return 200, {"ok": True}

    def _marcar_pagado(self, cobro: dict[str, Any], tx: str | None, pagado_en: Any, rastreo: str | None) -> dict[str, Any]:
        campos = {k: v for k, v in {"estado": "PAGADO", "transaccionId": tx, "pagadoEn": pagado_en or self.ahora(),
                                    "claveRastreo": rastreo}.items() if v is not None}
        self.tabla.actualizar(cobro["pk"], campos)
        return {**cobro, **campos}


def montos_iguales(a: Any, b: Any) -> bool:
    """Mismo monto en centavos. Sin monto (o no numérico) nunca es igual: no se concilia."""
    if not all(isinstance(m, (int, float)) and not isinstance(m, bool) and math.isfinite(m) for m in (a, b)):
        return False
    return round(a * 100) == round(b * 100)


def _referencia(pedido: str) -> str:
    digitos = "".join(c for c in pedido if c.isdigit())[-7:]
    return digitos or str(int(sha256(pedido), 16) % 10_000_000)


def publico(cobro: dict[str, Any]) -> dict[str, Any]:
    """Lo que ve el sitio: sin llaves internas y con el celular enmascarado."""
    campos = ("pedido", "medio", "monto", "concepto", "referencia", "estado", "expiraEn", "celular",
              "qrString", "pagadoEn", "claveRastreo")
    return {"id": cobro["pk"][6:], **{k: cobro[k] for k in campos if cobro.get(k) is not None}}


def avisar_sitio(url: str, secreto: str, cobro: dict[str, Any]) -> None:
    """Avisa al plugin con la misma firma Standard Webhooks que usa pey. Si falla, el plugin igual se entera
    al consultar GET /cobros/{id}."""
    cuerpo = json.dumps({"type": "cobro.pagado", "cobro": cobro}, ensure_ascii=False)
    id_, ts = "aviso_" + cobro["id"], int(time.time())
    enc = {"Content-Type": "application/json", "webhook-id": id_, "webhook-timestamp": str(ts),
           "webhook-signature": firma.firmar(secreto, id_, ts, cuerpo)}
    try:
        pey.transporte_urllib("POST", url, enc, cuerpo.encode())
    except OSError:
        pass


# ───────── HTTP API ─────────

def _resp(status: int, cuerpo: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"Content-Type": "application/json; charset=utf-8"},
            "body": json.dumps(cuerpo, ensure_ascii=False)}


def manejar(servicio: Servicio, evento: dict[str, Any]) -> dict[str, Any]:
    metodo = evento.get("requestContext", {}).get("http", {}).get("method", "GET")
    enc = {k.lower(): v for k, v in (evento.get("headers") or {}).items()}
    cuerpo = evento.get("body") or ""
    if evento.get("isBase64Encoded"):
        cuerpo = base64.b64decode(cuerpo).decode()
    partes = [p for p in (evento.get("rawPath") or "/").split("/") if p]
    try:
        if partes[:2] == ["webhooks", "pey"] and len(partes) == 3:
            return _resp(*servicio.webhook(partes[2], enc, cuerpo)) if metodo == "POST" else _resp(405, {"error": "Usa POST"})
        if partes[:1] != ["cobros"] or len(partes) > 2:
            return _resp(404, {"error": "Ruta no encontrada"})
        sitio = servicio.autenticar(enc)
        if not sitio:
            return _resp(401, {"error": "Sitio o llave inválidos"})
        if metodo == "POST" and len(partes) == 1:
            return _resp(201, servicio.crear_cobro(sitio, json.loads(cuerpo or "{}")))
        if metodo == "GET" and len(partes) == 2:
            c = servicio.estado_cobro(sitio, partes[1])
            return _resp(200, c) if c else _resp(404, {"error": "Cobro no encontrado"})
        return _resp(404, {"error": "Ruta no encontrada"})
    except (pey.ErrorValidacion, json.JSONDecodeError) as e:
        return _resp(400, {"error": str(e)})
    except pey.ErrorPey as e:
        return _resp(502, {"error": "pey rechazó el cobro", "tipo": e.tipo})


def _credenciales_secrets_manager() -> Callable[[str], dict[str, str]]:  # pragma: no cover — solo en Lambda
    import boto3  # noqa: PLC0415

    sm, cache = boto3.client("secretsmanager"), {}

    def leer(arn: str) -> dict[str, str]:
        if arn not in cache:
            cache[arn] = json.loads(sm.get_secret_value(SecretId=arn)["SecretString"])
        return cache[arn]

    return leer


_servicio: Servicio | None = None


def handler(evento: dict[str, Any], _contexto: Any) -> dict[str, Any]:  # pragma: no cover — solo en Lambda
    global _servicio
    if _servicio is None:
        _servicio = Servicio(TablaDynamo(os.environ["TABLA"]), _credenciales_secrets_manager())
    return manejar(_servicio, evento)
