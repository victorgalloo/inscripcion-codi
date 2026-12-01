"""Cliente mínimo de la API pública de pey (https://docs.pey.mx) para el plugin de WordPress.

Mismo contrato que `src/pagos/pey.ts` del Worker de Inscrito, reescrito en Python para correr en
AWS Lambda (requisito técnico de los bounties de pey):

  POST /codi/pn                   → cobro push al celular  (200: {transactionId, codiId})
  POST /codi/qr                   → cobro en QR            (201: {id, qrString})
  GET  /transaction/{id}          → estado de un push      (PENDING | PAID)
  GET  /transaction/codi/qr/{id}  → transacciones de un QR
  Webhooks firmados con Standard Webhooks: codi.pn.payment_received · codi.qr.payment_received

El dinero cae directo en la CLABE del colegio (su propia cuenta de pey); el plugin nunca concentra fondos.
Solo usa la biblioteca estándar: la Lambda no necesita dependencias.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

PEY_API_BASE = "https://api.pey.mx"
CONCEPTO_MAX = 40
VIGENCIA_MIN = 360
TOLERANCIA_WEBHOOK = 5 * 60
EVENTOS_PAGO = {"codi.pn.payment_received": "push", "codi.qr.payment_received": "qr"}


class ErrorValidacion(ValueError):
    """Datos del cobro inválidos: se responde 400 al sitio."""


class ErrorPey(Exception):
    def __init__(self, status: int, tipo: str, mensaje: str):
        super().__init__(f"pey {status} {tipo}: {mensaje}")
        self.status = status
        self.tipo = tipo


@dataclass
class Solicitud:
    monto: float
    concepto: str
    referencia: str
    vigencia: int = 1800
    metadatos: dict[str, str] | None = None


def validar_solicitud(s: Solicitud) -> None:
    if not isinstance(s.monto, (int, float)) or isinstance(s.monto, bool) or not (0 < s.monto <= 1_000_000):
        raise ErrorValidacion("El monto debe ser mayor a 0 y hasta 1,000,000 MXN")
    if abs(round(s.monto * 100) - s.monto * 100) > 1e-6:
        raise ErrorValidacion("El monto admite máximo dos decimales")
    if not re.fullmatch(r"[0-9]{1,7}", s.referencia or ""):
        raise ErrorValidacion("La referencia numérica debe tener de 1 a 7 dígitos")
    if not isinstance(s.vigencia, int) or s.vigencia < VIGENCIA_MIN:
        raise ErrorValidacion(f"La vigencia mínima es de {VIGENCIA_MIN} segundos")
    if not (s.concepto or "").strip():
        raise ErrorValidacion("El concepto es obligatorio")
    if len(s.concepto) > CONCEPTO_MAX:
        raise ErrorValidacion(f"El concepto admite máximo {CONCEPTO_MAX} caracteres")
    if s.metadatos and len(s.metadatos) > 50:
        raise ErrorValidacion("Máximo 50 metadatos")


def validar_celular(celular: str) -> None:
    if not re.fullmatch(r"[0-9]{10}", celular or ""):
        raise ErrorValidacion("El celular debe tener 10 dígitos")


def enmascarar_celular(celular: str) -> str:
    return "•• •••• ••" + celular[-2:]


Transporte = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def transporte_urllib(metodo: str, url: str, encabezados: dict[str, str], cuerpo: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=encabezados)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class ClientePey:
    def __init__(self, api_key: str, cuenta_colegio: str | None = None, base: str = PEY_API_BASE,
                 transporte: Transporte = transporte_urllib):
        if not api_key:
            raise ValueError("Falta la API key de pey del colegio")
        self._api_key = api_key
        self._cuenta = cuenta_colegio or None
        self._base = base
        self._transporte = transporte

    def cobro_push(self, celular: str, s: Solicitud) -> dict[str, Any]:
        validar_solicitud(s)
        validar_celular(celular)
        r = self._llamar("POST", "/codi/pn", {
            "amount": s.monto, "phoneNumber": celular, "concept": s.concepto,
            "expiration": s.vigencia, "numRef": s.referencia, **self._extra(s),
        })
        return {"medio": "push", "peyId": r["transactionId"], "folioCodi": r.get("codiId")}

    def cobro_qr(self, s: Solicitud) -> dict[str, Any]:
        validar_solicitud(s)
        r = self._llamar("POST", "/codi/qr", {
            "amount": s.monto, "concept": s.concepto, "expiration": s.vigencia,
            "numRef": s.referencia, "generateImage": False, **self._extra(s),
        })
        return {"medio": "qr", "peyId": r["id"], "qrString": r["qrString"]}

    def estado(self, medio: str, pey_id: str) -> dict[str, Any]:
        """Respaldo del webhook: pey no avisa cuando un push se rechaza o vence."""
        from urllib.parse import quote
        if medio == "push":
            tx = self._llamar("GET", f"/transaction/{quote(pey_id, safe='')}")
        else:
            r = self._llamar("GET", f"/transaction/codi/qr/{quote(pey_id, safe='')}")
            tx = next((t for t in (r.get("items") or []) if t.get("status") == "PAID"), None)
        if not tx or tx.get("status") != "PAID":
            return {"estado": "PENDIENTE"}
        return {
            "estado": "PAGADO", "transaccionId": tx.get("id"), "monto": tx.get("amount"),
            "pagadoEn": tx.get("datePaid"), "claveRastreo": (tx.get("metadata") or {}).get("trackingKey"),
        }

    def _extra(self, s: Solicitud) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if self._cuenta:
            extra["bankAccountId"] = self._cuenta
        if s.metadatos:
            extra["metadata"] = s.metadatos
        return extra

    def _llamar(self, metodo: str, ruta: str, cuerpo: dict[str, Any] | None = None) -> dict[str, Any]:
        enc = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        datos = None
        if cuerpo is not None:
            enc["Content-Type"] = "application/json"
            datos = json.dumps(cuerpo).encode()
        status, texto = self._transporte(metodo, self._base + ruta, enc, datos)
        try:
            j = json.loads(texto) if texto else {}
        except ValueError:
            j = {}
        if status >= 400:
            e = (j or {}).get("error") or {}
            raise ErrorPey(status, e.get("type", "ERROR"), e.get("message", texto[:200].decode(errors="replace")))
        return j


# --- Webhooks (Standard Webhooks) -------------------------------------------------------------

def _llave(secreto: str) -> bytes:
    return base64.b64decode(secreto[6:] if secreto.startswith("whsec_") else secreto)


def firmar(secreto: str, id_: str, timestamp: int, cuerpo: str) -> str:
    mac = hmac.new(_llave(secreto), f"{id_}.{timestamp}.{cuerpo}".encode(), hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def verificar_webhook(secreto: str, encabezados: dict[str, str], cuerpo: str,
                      ahora: int | None = None) -> tuple[bool, str]:
    """Devuelve (True, webhook-id) o (False, motivo). Encabezados en minúsculas."""
    ahora = int(time.time()) if ahora is None else ahora
    id_ = encabezados.get("webhook-id")
    ts = encabezados.get("webhook-timestamp")
    firmas = encabezados.get("webhook-signature")
    if not id_ or not ts or not firmas:
        return False, "Faltan encabezados webhook-*"
    try:
        timestamp = int(ts)
    except ValueError:
        return False, "webhook-timestamp inválido"
    if abs(ahora - timestamp) > TOLERANCIA_WEBHOOK:
        return False, "webhook-timestamp fuera de tolerancia"
    esperada = firmar(secreto, id_, timestamp, cuerpo)
    for f in firmas.split(" "):
        if hmac.compare_digest(f.strip(), esperada):
            return True, id_
    return False, "Firma inválida"


def interpretar_evento(evento: dict[str, Any]) -> dict[str, Any]:
    """Normaliza un webhook de pago de pey (ya verificado)."""
    tipo = evento.get("type")
    if tipo not in EVENTOS_PAGO:
        raise ErrorValidacion(f"Evento no soportado: {tipo}")
    if not isinstance(evento.get("amount"), (int, float)) or not isinstance(evento.get("transactionId"), str):
        raise ErrorValidacion("Webhook incompleto: falta amount o transactionId")
    medio = EVENTOS_PAGO[tipo]
    return {
        "medio": medio,
        # El push se identifica por su transacción; el QR, por el id del QR que se pagó.
        "peyId": evento["transactionId"] if medio == "push" else evento.get("codiQrId"),
        "transaccionId": evento["transactionId"],
        "monto": evento["amount"],
        "pagadoEn": evento.get("datePaid"),
        "claveRastreo": (evento.get("metadata") or {}).get("trackingKey"),
    }
