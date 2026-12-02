"""Backend del plugin «Paga con CoDi» para sitios de colegios en WordPress (bounty WordPress de pey).

Antes era su propia Lambda (`wordpress/aws/cobros/app.py`); ahora lo sirve la misma Lambda de Inscrito
(api.py) con el mismo cliente de pey (pagos/pey.py) y la misma tabla de DynamoDB (almacen.py).

  POST /cobros                  El sitio WordPress pide un cobro CoDi para un pedido o colegiatura.
                                Con celular → push CoDi al banco de la familia; sin celular → QR.
  GET  /cobros/{id}             Estado del cobro (el plugin lo consulta mientras la familia paga).
                                Si sigue pendiente y ya venció, se pregunta a pey (no avisa rechazos).
  POST /webhooks/pey/{sitioId}  pey avisa el pago (firma Standard Webhooks) → cobro PAGADO, idempotente,
                                y aviso firmado al sitio WordPress para que marque el pedido como pagado.

Auth del sitio: encabezados `X-Sitio` + `Authorization: Bearer <llave del sitio>`; en DynamoDB solo vive
el SHA-256 de la llave. Las llaves de pey de cada colegio viven en AWS Secrets Manager (nunca en la tabla).
Cada colegio es titular de su cuenta de pey y su CLABE: el plugin solo opera la integración.

Llaves de la tabla (pk; sk = "-"):
  sitio#<sitioId>   → {llaveSha256, secretoArn, avisoUrl, nombre}
  cobro#<cobroId>   → el cobro
  pey#<peyId>       → {cobroId} para casar el webhook con el cobro
  evento#<webhookId>→ idempotencia de webhooks (escritura condicional: solo si no existe)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Callable

from .almacen import Tabla
from .pagos import pey
from .pagos.tipos import ErrorValidacion, enmascarar_celular
from .webhooks import firmar_webhook, verificar_webhook

RETENCION_SEGUNDOS = 400 * 24 * 3600  # TTL de DynamoDB: un ciclo escolar y algo más


def sha256(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


class Servicio:
    """La lógica, sin AWS: la Lambda la arma con DynamoDB, Secrets Manager y urllib."""

    def __init__(self, tabla: Tabla, credenciales: Callable[[str], dict[str, str]],
                 cliente: Callable[[dict[str, str]], pey.PagosCoDiPey] | None = None,
                 avisar: Callable[[str, str, dict[str, Any]], None] | None = None,
                 ahora: Callable[[], int] = lambda: int(time.time())):
        self.tabla = tabla
        self.credenciales = credenciales  # secretoArn → {peyApiKey, peyWebhookSecret, bankAccountId?, avisoSecreto}
        self.cliente = cliente or (lambda c: pey.PagosCoDiPey(c["peyApiKey"], c.get("bankAccountId")))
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
            raise ErrorValidacion("Falta el pedido de WordPress")
        try:
            vigencia = int(datos.get("vigencia") or 1800)
        except (TypeError, ValueError) as e:
            raise ErrorValidacion("La vigencia mínima es de 360 segundos") from e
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
            "celular": enmascarar_celular(celular) if celular else None, "qrString": r.get("qrString"),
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
            e = cli.estado_cobro({"medio": cobro["medio"], "id": cobro["peyId"]})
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
        v = verificar_webhook(cred["peyWebhookSecret"], encabezados, cuerpo, self.ahora())
        if not v["ok"]:
            return 401, {"error": v["motivo"]}
        if not self.tabla.poner({"pk": f"evento#{v['id']}", "ttl": self.ahora() + 7 * 24 * 3600}, solo_si_nuevo=True):
            return 200, {"ok": True, "repetido": True}
        try:
            pago = pey.interpretar_evento_pey(json.loads(cuerpo))
        except ValueError as e:  # ErrorValidacion y JSON inválido
            return 200, {"ok": True, "ignorado": str(e)}  # 200 para que pey no reintente eventos ajenos
        # El push se identifica por su transacción; el QR, por el id del QR que se pagó.
        pey_id = pago["transaccionId"] if pago["medio"] == "push" else pago.get("cobroId")
        enlace = self.tabla.obtener(f"pey#{pey_id}")
        cobro = enlace and self.tabla.obtener(f"cobro#{enlace['cobroId']}")
        if not cobro or cobro["sitioId"] != sitio_id:
            return 200, {"ok": True, "ignorado": "Cobro desconocido"}
        if abs(float(pago["montoMXN"]) - float(cobro["monto"])) > 0.005:
            self.tabla.actualizar(cobro["pk"], {"estado": "REVISAR", "montoRecibido": pago["montoMXN"]})
            return 200, {"ok": True, "revisar": "El monto pagado no coincide"}
        if cobro["estado"] != "PAGADO":
            cobro = self._marcar_pagado(cobro, pago["transaccionId"], pago.get("pagadoEn") or None,
                                        pago.get("claveRastreo"))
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
    """Avisa al plugin con la misma firma Standard Webhooks que usa pey. Si falla, el plugin igual se
    entera al consultar GET /cobros/{id}."""
    cuerpo = json.dumps({"type": "cobro.pagado", "cobro": cobro}, ensure_ascii=False)
    id_, ts = "aviso_" + cobro["id"], int(time.time())
    enc = {"Content-Type": "application/json", "webhook-id": id_, "webhook-timestamp": str(ts),
           "webhook-signature": firmar_webhook(secreto, id_, ts, cuerpo)}
    try:
        pey.transporte_urllib("POST", url, enc, cuerpo.encode())
    except OSError:
        pass


# --- rutas del plugin (las llama api.py) ---------------------------------------------------------

def manejar(servicio: Servicio, metodo: str, partes: list[str], enc: dict[str, str], cuerpo: str) -> tuple[int, dict[str, Any]] | None:
    """Atiende /cobros, /cobros/{id} y /webhooks/pey/{sitioId}. None si la ruta no es del plugin."""
    es_webhook = partes[:2] == ["webhooks", "pey"] and len(partes) == 3
    es_cobro = partes[:1] == ["cobros"] and len(partes) <= 2
    if not es_webhook and not es_cobro:
        return None
    try:
        if es_webhook:
            return servicio.webhook(partes[2], enc, cuerpo) if metodo == "POST" else (405, {"error": "Usa POST"})
        sitio = servicio.autenticar(enc)
        if not sitio:
            return 401, {"error": "Sitio o llave inválidos"}
        if metodo == "POST" and len(partes) == 1:
            return 201, servicio.crear_cobro(sitio, json.loads(cuerpo or "{}"))
        if metodo == "GET" and len(partes) == 2:
            c = servicio.estado_cobro(sitio, partes[1])
            return (200, c) if c else (404, {"error": "Cobro no encontrado"})
        return 404, {"error": "Ruta no encontrada"}
    except (ErrorValidacion, json.JSONDecodeError) as e:
        return 400, {"error": str(e)}
    except pey.ErrorPey as e:
        return 502, {"error": "pey rechazó el cobro", "tipo": e.tipo}
