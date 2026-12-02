"""PagosCoDiPey: cliente de la API pública de pey (https://docs.pey.mx). Port de `src/pagos/pey.ts`.

Es el cliente de pey de Inscrito (api.py, tablero.py, agente.py). El plugin de WordPress tiene el suyo
(es un entregable aparte y no comparte código con Inscrito).

  POST /codi/pn                   → Mensaje de Cobro push al celular (200: {transactionId, codiId})
  POST /codi/qr                   → Mensaje de Cobro en QR           (201: {id, qrString})
  GET  /transaction/{id}          → estado PENDING | PAID (al vencer un push)
  GET  /transaction/codi/qr/{id}  → transacciones de un QR (al vencer un QR)
  Webhooks firmados con Standard Webhooks (webhooks.py): codi.pn.payment_received · codi.qr.payment_received

El cobro cae DIRECTO en la CLABE del colegio (`bankAccountId`); SuperLeads nunca recibe ni concentra
fondos (Reglas del SPEI, regla 9a. Bis 1). No se manda `fee` ni `applicationFee`: la familia paga
exactamente el monto confirmado. Solo biblioteca estándar: la Lambda no necesita dependencias.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import quote

from .tipos import (
    CobroPush,
    CobroQR,
    ErrorValidacion,
    EstadoCobro,
    EstadoTransaccion,
    PagoRecibido,
    SolicitudCobro,
    enmascarar_celular,
    enmascarar_clabe,
    validar_celular,
    validar_solicitud,
)

PEY_API_BASE = "https://api.pey.mx"
EVENTOS_PAGO = {"codi.pn.payment_received": "push", "codi.qr.payment_received": "qr"}


class ErrorPey(Exception):
    def __init__(self, status: int, tipo: str, mensaje: str, request_id: str | None = None):
        super().__init__(f"Pey {status} {tipo}: {mensaje}")
        self.status = status
        self.tipo = tipo
        self.request_id = request_id


# (método, url, encabezados, cuerpo) → (status, cuerpo). Las pruebas pasan uno falso.
Transporte = Callable[[str, str, dict[str, str], "bytes | None"], tuple[int, bytes]]


def transporte_urllib(metodo: str, url: str, encabezados: dict[str, str], cuerpo: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=encabezados)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 (URL fija de pey o del sitio)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class PagosCoDiPey:
    proveedor = "pey"

    def __init__(self, api_key: str | Callable[[], str], cuenta_colegio: str | None = None,
                 base: str = PEY_API_BASE, transporte: Transporte = transporte_urllib,
                 ahora: Callable[[], int] = lambda: int(time.time())):
        """`api_key`: la llave o una función que la lee al primer uso (p. ej. de Secrets Manager)."""
        if not api_key:
            raise ValueError("Falta PEY_API_KEY")
        self._api_key = api_key
        self._cuenta = cuenta_colegio or None
        self._base = base
        self._transporte = transporte
        self._ahora = ahora

    def crear_cobro_qr(self, s: SolicitudCobro) -> CobroQR:
        validar_solicitud(s)
        r = self._llamar("POST", "/codi/qr", {
            "amount": s["montoMXN"], "concept": s["concepto"], "expiration": s["vigenciaSegundos"],
            "numRef": s["referencia"],
            "generateImage": False,  # el QR lo dibujamos nosotros a partir de qrString
            **self._cuenta_colegio(), "metadata": s["metadatos"],
        })
        return {"proveedor": "pey", "id": r["id"], "qrString": r["qrString"], "montoMXN": s["montoMXN"],
                "concepto": s["concepto"], "referencia": s["referencia"],
                "expiraEn": self._ahora() + s["vigenciaSegundos"]}

    def crear_cobro_push(self, celular: str, s: SolicitudCobro) -> CobroPush:
        validar_solicitud(s)
        validar_celular(celular)
        r = self._llamar("POST", "/codi/pn", {
            "amount": s["montoMXN"], "phoneNumber": celular, "concept": s["concepto"],
            "expiration": s["vigenciaSegundos"], "numRef": s["referencia"],
            **self._cuenta_colegio(), "metadata": s["metadatos"],
        })
        return {"proveedor": "pey", "celular": enmascarar_celular(celular), "transaccionId": r["transactionId"],
                "folioCodi": r.get("codiId"), "montoMXN": s["montoMXN"], "concepto": s["concepto"],
                "referencia": s["referencia"], "expiraEn": self._ahora() + s["vigenciaSegundos"]}

    def consultar_transaccion(self, id_: str) -> EstadoTransaccion:
        r = self._llamar("GET", f"/transaction/{quote(id_, safe='')}")
        return _sin_nulos({"id": r.get("id"), "estado": "PAGADO" if r.get("status") == "PAID" else "PENDIENTE",
                           "montoMXN": r.get("amount"), "pagadoEn": r.get("datePaid")})

    def estado_cobro(self, cobro: dict[str, Any]) -> EstadoCobro:
        """Pey no avisa cuando un push se rechaza o vence: al llegar la vigencia hay que preguntar."""
        if cobro["medio"] == "push":
            tx = self._llamar("GET", f"/transaction/{quote(cobro['id'], safe='')}")
        else:
            # Un QR no es una transacción: se consultan las transacciones que lo pagaron.
            r = self._llamar("GET", f"/transaction/codi/qr/{quote(cobro['id'], safe='')}")
            tx = next((t for t in (r.get("items") or []) if t.get("status") == "PAID"), None)
        if not tx or tx.get("status") != "PAID":
            return {"estado": "PENDIENTE"}
        meta = tx.get("metadata") or {}
        return _sin_nulos({"estado": "PAGADO", "transaccionId": tx.get("id"), "montoMXN": tx.get("amount"),
                           "referencia": str(meta["numRef"]) if meta.get("numRef") is not None else None,
                           "pagadoEn": tx.get("datePaid"), "claveRastreo": meta.get("trackingKey")})

    def interpretar_webhook(self, payload: Any) -> PagoRecibido:
        return interpretar_evento_pey(payload)

    def _cuenta_colegio(self) -> dict[str, str]:
        return {"bankAccountId": self._cuenta} if self._cuenta else {}

    def _llamar(self, metodo: str, ruta: str, cuerpo: dict[str, Any] | None = None) -> dict[str, Any]:
        llave = self._api_key if isinstance(self._api_key, str) else self._api_key()
        enc = {"Authorization": f"Bearer {llave}", "Accept": "application/json"}
        datos = None
        if cuerpo is not None:
            enc["Content-Type"] = "application/json"
            datos = json.dumps(cuerpo).encode()
        status, texto = self._transporte(metodo, self._base + ruta, enc, datos)
        try:
            j = json.loads(texto) if texto else None
        except ValueError:
            j = None
        if status >= 400:
            e = (j or {}).get("error") or {} if isinstance(j, dict) else {}
            raise ErrorPey(status, e.get("type", "ERROR"),
                           e.get("message", texto[:200].decode(errors="replace")), e.get("requestId"))
        return j if isinstance(j, dict) else {}


def interpretar_evento_pey(payload: Any) -> PagoRecibido:
    """Normaliza un webhook de pey (ya verificado) a PagoRecibido. Pura y sin red."""
    if not payload or not isinstance(payload, dict):
        raise ErrorValidacion("Webhook vacío")
    tipo = payload.get("type")
    if tipo not in EVENTOS_PAGO:
        raise ErrorValidacion(f"Evento no soportado: {tipo}")
    monto = payload.get("amount")
    if not isinstance(monto, (int, float)) or isinstance(monto, bool) or not isinstance(payload.get("transactionId"), str):
        raise ErrorValidacion("Webhook incompleto: falta amount o transactionId")
    meta = payload.get("metadata") or {}
    externos = meta.get("externalMetadata") or {}
    return _sin_nulos({
        "medio": EVENTOS_PAGO[tipo],
        "transaccionId": payload["transactionId"],
        "cobroId": payload.get("codiQrId"),
        "montoMXN": monto,
        "referencia": str(payload["numRef"]) if payload.get("numRef") is not None else "0",
        "concepto": payload.get("concept") or "",
        "pagadoEn": payload.get("datePaid") or 0,
        "claveRastreo": meta.get("trackingKey"),
        "clabeOrdenante": enmascarar_clabe(meta.get("clabe")),
        "metadatos": {k: _texto_js(v) for k, v in externos.items()},
    })


def _texto_js(v: Any) -> str:
    """`String(v)` de JavaScript para los metadatos (1 → "1", True → "true")."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _sin_nulos(d: dict[str, Any]) -> dict[str, Any]:
    """Como `JSON.stringify`: las llaves `undefined` no existen."""
    return {k: v for k, v in d.items() if v is not None}
