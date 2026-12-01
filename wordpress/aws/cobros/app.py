"""Lambda del plugin «Paga con CoDi» para sitios de colegios en WordPress (bounty WordPress de pey).

API Gateway (HTTP API, payload 2.0) → esta Lambda → API de pey · DynamoDB (una sola tabla).

  POST /cobros                  El sitio WordPress pide un cobro CoDi para un pedido o colegiatura.
                                Con celular → push CoDi al banco de la familia; sin celular → QR.
  GET  /cobros/{id}             Estado del cobro (el plugin lo consulta mientras la familia paga).
                                Si sigue pendiente y ya venció, se pregunta a pey (no avisa rechazos).
  POST /webhooks/pey/{sitioId}  pey avisa el pago (firma Standard Webhooks) → cobro PAGADO, idempotente,
                                y aviso firmado al sitio WordPress para que marque el pedido como pagado.

Auth del sitio: encabezados `X-Sitio` + `Authorization: Bearer <llave del sitio>`; en DynamoDB solo vive
el SHA-256 de la llave. Las llaves de pey de cada colegio viven en AWS Secrets Manager (nunca en la tabla).
Cada colegio es titular de su cuenta de pey y su CLABE: el plugin solo opera la integración.

Llaves de la tabla (pk):
  sitio#<sitioId>   → {llaveSha256, secretoArn, avisoUrl, nombre}
  cobro#<cobroId>   → el cobro
  pey#<peyId>       → {cobroId} para casar el webhook con el cobro
  evento#<webhookId>→ idempotencia de webhooks
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Callable, Protocol

try:  # Permite correr las pruebas como paquete o como módulo suelto en la Lambda.
    from . import pey
except ImportError:  # pragma: no cover
    import pey  # type: ignore[no-redef]

RETENCION_SEGUNDOS = 400 * 24 * 3600  # TTL de DynamoDB: un ciclo escolar y algo más


class Tabla(Protocol):
    def obtener(self, pk: str) -> dict[str, Any] | None: ...
    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool: ...
    def actualizar(self, pk: str, campos: dict[str, Any]) -> None: ...


class TablaDynamo:
    """Adaptador a DynamoDB con boto3 (viene incluido en el runtime de Lambda)."""

    def __init__(self, nombre: str):
        import boto3  # noqa: PLC0415

        self._t = boto3.resource("dynamodb").Table(nombre)

    def obtener(self, pk: str) -> dict[str, Any] | None:
        return _de_dynamo(self._t.get_item(Key={"pk": pk}).get("Item"))

    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool:
        from botocore.exceptions import ClientError  # noqa: PLC0415

        args: dict[str, Any] = {"Item": _a_dynamo(item)}
        if solo_si_nuevo:
            args["ConditionExpression"] = "attribute_not_exists(pk)"
        try:
            self._t.put_item(**args)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def actualizar(self, pk: str, campos: dict[str, Any]) -> None:
        nombres = {f"#c{i}": k for i, k in enumerate(campos)}
        valores = {f":v{i}": v for i, v in enumerate(_a_dynamo(campos).values())}
        expr = "SET " + ", ".join(f"#c{i} = :v{i}" for i in range(len(campos)))
        self._t.update_item(Key={"pk": pk}, UpdateExpression=expr,
                            ExpressionAttributeNames=nombres, ExpressionAttributeValues=valores)


def _a_dynamo(d: dict[str, Any]) -> dict[str, Any]:
    from decimal import Decimal  # DynamoDB no acepta float

    return {k: (Decimal(str(v)) if isinstance(v, float) else v) for k, v in d.items() if v is not None}


def _de_dynamo(d: dict[str, Any] | None) -> dict[str, Any] | None:
    if d is None:
        return None
    from decimal import Decimal

    return {k: ((int(v) if v == v.to_integral_value() else float(v)) if isinstance(v, Decimal) else v)
            for k, v in d.items()}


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

    # --- sitio ---------------------------------------------------------------------------------
    def autenticar(self, encabezados: dict[str, str]) -> dict[str, Any] | None:
        sitio_id = encabezados.get("x-sitio", "")
        auth = encabezados.get("authorization", "")
        if not sitio_id or not auth.startswith("Bearer "):
            return None
        sitio = self.tabla.obtener(f"sitio#{sitio_id}")
        if not sitio or not hmac.compare_digest(sitio.get("llaveSha256", ""), sha256(auth[7:])):
            return None
        return {**sitio, "sitioId": sitio_id}

    # --- cobros --------------------------------------------------------------------------------
    def crear_cobro(self, sitio: dict[str, Any], datos: dict[str, Any]) -> dict[str, Any]:
        pedido = str(datos.get("pedido") or "")[:64]
        if not pedido:
            raise pey.ErrorValidacion("Falta el pedido de WordPress")
        solicitud = pey.Solicitud(
            monto=datos.get("monto"), concepto=str(datos.get("concepto") or ""),
            referencia=str(datos.get("referencia") or "")[:7] or _referencia(pedido),
            vigencia=int(datos.get("vigencia") or 1800),
            metadatos={"sitio": sitio["sitioId"], "pedido": pedido},
        )
        celular = str(datos.get("celular") or "").strip()
        cli = self.cliente(self.credenciales(sitio["secretoArn"]))
        r = cli.cobro_push(celular, solicitud) if celular else cli.cobro_qr(solicitud)
        ahora = self.ahora()
        cobro = {
            "pk": f"cobro#{secrets.token_hex(10)}", "sitioId": sitio["sitioId"], "pedido": pedido,
            "medio": r["medio"], "peyId": r["peyId"], "monto": solicitud.monto, "concepto": solicitud.concepto,
            "referencia": solicitud.referencia, "estado": "PENDIENTE", "creadoEn": ahora,
            "expiraEn": ahora + solicitud.vigencia, "ttl": ahora + RETENCION_SEGUNDOS,
            "celular": pey.enmascarar_celular(celular) if celular else None, "qrString": r.get("qrString"),
        }
        self.tabla.poner(cobro)
        self.tabla.poner({"pk": f"pey#{r['peyId']}", "cobroId": cobro["pk"][6:], "ttl": cobro["ttl"]})
        return publico(cobro)

    def estado_cobro(self, sitio: dict[str, Any], cobro_id: str) -> dict[str, Any] | None:
        cobro = self.tabla.obtener(f"cobro#{cobro_id}")
        if not cobro or cobro["sitioId"] != sitio["sitioId"]:
            return None
        if cobro["estado"] == "PENDIENTE" and self.ahora() >= cobro["expiraEn"]:
            cli = self.cliente(self.credenciales(sitio["secretoArn"]))
            e = cli.estado(cobro["medio"], cobro["peyId"])
            if e["estado"] == "PAGADO":
                cobro = self._marcar_pagado(cobro, e.get("transaccionId"), e.get("pagadoEn"), e.get("claveRastreo"))
            else:
                self.tabla.actualizar(cobro["pk"], {"estado": "VENCIDO"})
                cobro = {**cobro, "estado": "VENCIDO"}
        return publico(cobro)

    # --- webhook de pey ------------------------------------------------------------------------
    def webhook(self, sitio_id: str, encabezados: dict[str, str], cuerpo: str) -> tuple[int, dict[str, Any]]:
        sitio = self.tabla.obtener(f"sitio#{sitio_id}")
        if not sitio:
            return 404, {"error": "Sitio desconocido"}
        cred = self.credenciales(sitio["secretoArn"])
        ok, dato = pey.verificar_webhook(cred["peyWebhookSecret"], encabezados, cuerpo, self.ahora())
        if not ok:
            return 401, {"error": dato}
        if not self.tabla.poner({"pk": f"evento#{dato}", "ttl": self.ahora() + 7 * 24 * 3600}, solo_si_nuevo=True):
            return 200, {"ok": True, "repetido": True}
        try:
            pago = pey.interpretar_evento(json.loads(cuerpo))
        except (ValueError, pey.ErrorValidacion) as e:
            return 200, {"ok": True, "ignorado": str(e)}  # 200 para que pey no reintente eventos ajenos
        enlace = self.tabla.obtener(f"pey#{pago['peyId']}")
        cobro = enlace and self.tabla.obtener(f"cobro#{enlace['cobroId']}")
        if not cobro or cobro["sitioId"] != sitio_id:
            return 200, {"ok": True, "ignorado": "Cobro desconocido"}
        if abs(float(pago["monto"]) - float(cobro["monto"])) > 0.005:
            self.tabla.actualizar(cobro["pk"], {"estado": "REVISAR", "montoRecibido": pago["monto"]})
            return 200, {"ok": True, "revisar": "El monto pagado no coincide"}
        if cobro["estado"] != "PAGADO":
            cobro = self._marcar_pagado(cobro, pago["transaccionId"], pago["pagadoEn"], pago["claveRastreo"])
            if sitio.get("avisoUrl"):
                self.avisar(sitio["avisoUrl"], cred["avisoSecreto"], publico(cobro))
        return 200, {"ok": True}

    def _marcar_pagado(self, cobro: dict[str, Any], tx: str | None, pagado_en: Any, rastreo: str | None) -> dict[str, Any]:
        campos = {"estado": "PAGADO", "transaccionId": tx, "pagadoEn": pagado_en or self.ahora(), "claveRastreo": rastreo}
        self.tabla.actualizar(cobro["pk"], {k: v for k, v in campos.items() if v is not None})
        return {**cobro, **{k: v for k, v in campos.items() if v is not None}}


def _referencia(pedido: str) -> str:
    digitos = "".join(c for c in pedido if c.isdigit())[-7:]
    return digitos or str(int(sha256(pedido), 16) % 10_000_000)


def publico(cobro: dict[str, Any]) -> dict[str, Any]:
    campos = ("pedido", "medio", "monto", "concepto", "referencia", "estado", "expiraEn", "celular",
              "qrString", "pagadoEn", "claveRastreo")
    return {"id": cobro["pk"][6:], **{k: cobro[k] for k in campos if cobro.get(k) is not None}}


def avisar_sitio(url: str, secreto: str, cobro: dict[str, Any]) -> None:
    """Avisa al plugin con la misma firma Standard Webhooks que usa pey. Si falla, el plugin
    igual se entera al consultar GET /cobros/{id}."""
    cuerpo = json.dumps({"type": "cobro.pagado", "cobro": cobro}, ensure_ascii=False)
    id_, ts = "aviso_" + cobro["id"], int(time.time())
    enc = {"Content-Type": "application/json", "webhook-id": id_, "webhook-timestamp": str(ts),
           "webhook-signature": pey.firmar(secreto, id_, ts, cuerpo)}
    try:
        pey.transporte_urllib("POST", url, enc, cuerpo.encode())
    except OSError:
        pass


# --- Lambda ------------------------------------------------------------------------------------

def _resp(status: int, cuerpo: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(cuerpo, ensure_ascii=False)}


def manejar(servicio: Servicio, evento: dict[str, Any]) -> dict[str, Any]:
    metodo = evento.get("requestContext", {}).get("http", {}).get("method", "")
    ruta = evento.get("rawPath", "")
    enc = {k.lower(): v for k, v in (evento.get("headers") or {}).items()}
    cuerpo = evento.get("body") or ""
    if evento.get("isBase64Encoded"):
        import base64

        cuerpo = base64.b64decode(cuerpo).decode()
    partes = [p for p in ruta.split("/") if p]
    try:
        if metodo == "POST" and partes[:2] == ["webhooks", "pey"] and len(partes) == 3:
            return _resp(*servicio.webhook(partes[2], enc, cuerpo))
        sitio = servicio.autenticar(enc)
        if not sitio:
            return _resp(401, {"error": "Sitio o llave inválidos"})
        if metodo == "POST" and partes == ["cobros"]:
            return _resp(201, servicio.crear_cobro(sitio, json.loads(cuerpo or "{}")))
        if metodo == "GET" and len(partes) == 2 and partes[0] == "cobros":
            c = servicio.estado_cobro(sitio, partes[1])
            return _resp(200, c) if c else _resp(404, {"error": "Cobro no encontrado"})
        return _resp(404, {"error": "Ruta no encontrada"})
    except (pey.ErrorValidacion, json.JSONDecodeError) as e:
        return _resp(400, {"error": str(e)})
    except pey.ErrorPey as e:
        return _resp(502, {"error": "pey rechazó el cobro", "tipo": e.tipo})


_servicio: Servicio | None = None


def _credenciales_secrets_manager() -> Callable[[str], dict[str, str]]:
    import boto3  # noqa: PLC0415

    sm, cache = boto3.client("secretsmanager"), {}

    def leer(arn: str) -> dict[str, str]:
        if arn not in cache:
            cache[arn] = json.loads(sm.get_secret_value(SecretId=arn)["SecretString"])
        return cache[arn]

    return leer


def handler(evento: dict[str, Any], _contexto: Any) -> dict[str, Any]:  # pragma: no cover
    global _servicio
    if _servicio is None:
        _servicio = Servicio(TablaDynamo(os.environ["TABLA"]), _credenciales_secrets_manager())
    return manejar(_servicio, evento)
