"""Cliente mínimo de la API pública de pey (https://docs.pey.mx) para el plugin «Paga con CoDi».

Es propio del plugin: no importa nada de Inscrito (la carpeta `wordpress/` es el entregable separable del
bounty). Solo biblioteca estándar: la Lambda no necesita dependencias.

  POST /codi/pn                   → Mensaje de Cobro push al celular (200: {transactionId, codiId})
  POST /codi/qr                   → Mensaje de Cobro en QR           (201: {id, qrString})
  GET  /transaction/{id}          → estado de un push: PENDING | PAID
  GET  /transaction/codi/qr/{id}  → transacciones que pagaron un QR
  Webhooks (firma Standard Webhooks, ver firma.py): codi.pn.payment_received · codi.qr.payment_received

El dinero cae directo en la CLABE del colegio (`bankAccountId`, su propia cuenta de pey): el plugin nunca
recibe ni concentra fondos. No se manda `fee` ni `applicationFee`: la familia paga exactamente el monto.
"""

from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import quote

PEY_API_BASE = "https://api.pey.mx"
CONCEPTO_MAX = 40  # caracteres que muestra la app bancaria
VIGENCIA_MIN = 360  # segundos (mínimo de pey)
EVENTOS_PAGO = {"codi.pn.payment_received": "push", "codi.qr.payment_received": "qr"}


class ErrorValidacion(ValueError):
    """Datos de un cobro o de un webhook inválidos: al sitio se le responde 400."""


class ErrorPey(Exception):
    def __init__(self, status: int, tipo: str, mensaje: str):
        super().__init__(f"pey {status} {tipo}: {mensaje}")
        self.status = status
        self.tipo = tipo


# (método, url, encabezados, cuerpo) → (status, cuerpo). Las pruebas pasan uno falso.
Transporte = Callable[[str, str, dict[str, str], "bytes | None"], tuple[int, bytes]]


def transporte_urllib(metodo: str, url: str, encabezados: dict[str, str], cuerpo: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=encabezados)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 (URL fija de pey o la del sitio)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# ───────── validaciones y enmascarado ─────────

def _es_numero(n: Any) -> bool:
    return isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n)


def validar_solicitud(s: dict[str, Any]) -> None:
    monto = s.get("montoMXN")
    if not (_es_numero(monto) and 0 < monto <= 1_000_000):
        raise ErrorValidacion("El monto debe ser mayor a 0 y hasta 1,000,000 MXN")
    if abs(round(monto * 100) - monto * 100) > 1e-6:
        raise ErrorValidacion("El monto admite máximo dos decimales")
    if not re.fullmatch(r"[0-9]{1,7}", str(s.get("referencia") or "")):
        raise ErrorValidacion("La referencia numérica debe tener de 1 a 7 dígitos")
    vigencia = s.get("vigenciaSegundos")
    if not isinstance(vigencia, int) or isinstance(vigencia, bool) or vigencia < VIGENCIA_MIN:
        raise ErrorValidacion(f"La vigencia mínima es de {VIGENCIA_MIN} segundos")
    concepto = str(s.get("concepto") or "")
    if not concepto.strip():
        raise ErrorValidacion("El concepto es obligatorio")
    if len(concepto) > CONCEPTO_MAX:
        raise ErrorValidacion(f"El concepto admite máximo {CONCEPTO_MAX} caracteres")
    if len(s.get("metadatos") or {}) > 50:
        raise ErrorValidacion("Máximo 50 metadatos")


def validar_celular(celular: Any) -> None:
    if not isinstance(celular, str) or not re.fullmatch(r"[0-9]{10}", celular):
        raise ErrorValidacion("El celular debe tener 10 dígitos")


def enmascarar_celular(celular: str) -> str:
    """Solo los dos últimos dígitos: el celular completo nunca se guarda ni se devuelve."""
    return "•• •••• ••" + celular[-2:]


# ───────── cliente ─────────

class ClientePey:
    def __init__(self, api_key: str, cuenta_colegio: str | None = None, base: str = PEY_API_BASE,
                 transporte: Transporte = transporte_urllib):
        if not api_key:
            raise ValueError("Falta la llave de pey del colegio")
        self._api_key = api_key
        self._cuenta = cuenta_colegio or None
        self._base = base
        self._transporte = transporte

    def crear_cobro_push(self, celular: str, s: dict[str, Any]) -> dict[str, Any]:
        validar_solicitud(s)
        validar_celular(celular)
        r = self._llamar("POST", "/codi/pn", {
            "amount": s["montoMXN"], "phoneNumber": celular, "concept": s["concepto"],
            "expiration": s["vigenciaSegundos"], "numRef": s["referencia"],
            **self._cuenta_colegio(), "metadata": s["metadatos"],
        })
        return {"transaccionId": r["transactionId"], "folioCodi": r.get("codiId")}

    def crear_cobro_qr(self, s: dict[str, Any]) -> dict[str, Any]:
        validar_solicitud(s)
        r = self._llamar("POST", "/codi/qr", {
            "amount": s["montoMXN"], "concept": s["concepto"], "expiration": s["vigenciaSegundos"],
            "numRef": s["referencia"], "generateImage": False,  # el plugin dibuja el QR con qrString
            **self._cuenta_colegio(), "metadata": s["metadatos"],
        })
        return {"id": r["id"], "qrString": r["qrString"]}

    def estado_cobro(self, medio: str, id_: str) -> dict[str, Any]:
        """pey no avisa cuando un push se rechaza o vence: al llegar la vigencia se pregunta."""
        if medio == "push":
            tx = self._llamar("GET", f"/transaction/{quote(id_, safe='')}")
        else:
            r = self._llamar("GET", f"/transaction/codi/qr/{quote(id_, safe='')}")
            tx = next((t for t in (r.get("items") or []) if t.get("status") == "PAID"), None)
        if not tx or tx.get("status") != "PAID":
            return {"estado": "PENDIENTE"}
        return _sin_nulos({"estado": "PAGADO", "transaccionId": tx.get("id"), "montoMXN": tx.get("amount"),
                           "pagadoEn": tx.get("datePaid"), "claveRastreo": (tx.get("metadata") or {}).get("trackingKey")})

    def _cuenta_colegio(self) -> dict[str, str]:
        return {"bankAccountId": self._cuenta} if self._cuenta else {}

    def _llamar(self, metodo: str, ruta: str, cuerpo: dict[str, Any] | None = None) -> dict[str, Any]:
        enc = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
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
            e = ((j or {}).get("error") or {}) if isinstance(j, dict) else {}
            raise ErrorPey(status, e.get("type", "ERROR"), e.get("message", texto[:200].decode(errors="replace")))
        return j if isinstance(j, dict) else {}


def interpretar_evento(payload: Any) -> dict[str, Any]:
    """Normaliza un webhook de pey (ya verificado): {medio, transaccionId, cobroId?, montoMXN, pagadoEn?, claveRastreo?}."""
    if not payload or not isinstance(payload, dict):
        raise ErrorValidacion("Webhook vacío")
    tipo = payload.get("type")
    if tipo not in EVENTOS_PAGO:
        raise ErrorValidacion(f"Evento no soportado: {tipo}")
    monto = payload.get("amount")
    if not _es_numero(monto) or not isinstance(payload.get("transactionId"), str):
        raise ErrorValidacion("Webhook incompleto: falta amount o transactionId")
    return _sin_nulos({
        "medio": EVENTOS_PAGO[tipo], "transaccionId": payload["transactionId"], "cobroId": payload.get("codiQrId"),
        "montoMXN": monto, "pagadoEn": payload.get("datePaid") or None,
        "claveRastreo": (payload.get("metadata") or {}).get("trackingKey"),
    })


def _sin_nulos(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}
