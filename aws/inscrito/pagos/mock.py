"""PagosCoDiMock: CoDi SIMULADO para la demo. Port de `src/pagos/mock.ts`.

⚠  No mueve dinero ni habla con Banxico ni con pey. Genera cobros y webhooks con la MISMA forma que la
API de pey, así el resto del sistema (firma, conciliación, tablero) corre el mismo código que en
producción. Cambiar a pey real = cambiar de clase.
"""

from __future__ import annotations

import json
import random
import time
from typing import Any, Callable

from .pey import interpretar_evento_pey
from .tipos import (
    CobroPush,
    CobroQR,
    EstadoCobro,
    EstadoTransaccion,
    PagoRecibido,
    SolicitudCobro,
    enmascarar_celular,
    validar_celular,
    validar_solicitud,
)

BASE32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def id_tipo_ulid(azar: Callable[[], float] = random.random, ahora_ms: int | None = None) -> str:
    """Id con forma de ULID (26 caracteres Crockford base32). Solo para la demo."""
    t = int(time.time() * 1000) if ahora_ms is None else int(ahora_ms)
    tiempo = ""
    for _ in range(10):
        tiempo = BASE32[t % 32] + tiempo
        t //= 32
    return tiempo + "".join(BASE32[int(azar() * 32)] for _ in range(16))


def _digitos(n: int, azar: Callable[[], float]) -> str:
    return "".join(str(int(azar() * 10)) for _ in range(n))


class PagosCoDiMock:
    proveedor = "mock"

    def __init__(self, azar: Callable[[], float] = random.random, ahora: Callable[[], int] | None = None):
        self._azar = azar
        self._ahora = ahora or (lambda: int(time.time()))
        # Cobros emitidos en esta instancia (solo para consultar_transaccion).
        self._emitidos: dict[str, dict[str, Any]] = {}

    def crear_cobro_qr(self, s: SolicitudCobro) -> CobroQR:
        validar_solicitud(s)
        # IDC simulado: 10 hex como en los ejemplos de pey, con prefijo DEMO para que nadie lo confunda.
        idc = "DEMO" + "".join("0123456789abcdef"[int(self._azar() * 16)] for _ in range(6))
        qr_string = json.dumps({"TYP": 1, "v": "01", "ic": 0, "IDC": idc, "DEMO": "CoDi simulado - no pagar"},
                               separators=(",", ":"))
        self._emitidos[idc] = {"montoMXN": s["montoMXN"]}
        return {"proveedor": "mock", "id": idc, "qrString": qr_string, "montoMXN": s["montoMXN"],
                "concepto": s["concepto"], "referencia": s["referencia"],
                "expiraEn": self._ahora() + s["vigenciaSegundos"]}

    def crear_cobro_push(self, celular: str, s: SolicitudCobro) -> CobroPush:
        validar_solicitud(s)
        validar_celular(celular)
        transaccion_id = id_tipo_ulid(self._azar, self._ahora() * 1000)
        self._emitidos[transaccion_id] = {"montoMXN": s["montoMXN"]}
        return {"proveedor": "mock", "celular": enmascarar_celular(celular), "transaccionId": transaccion_id,
                "folioCodi": _digitos(20, self._azar), "montoMXN": s["montoMXN"], "concepto": s["concepto"],
                "referencia": s["referencia"], "expiraEn": self._ahora() + s["vigenciaSegundos"]}

    def consultar_transaccion(self, id_: str) -> EstadoTransaccion:
        t = self._emitidos.get(id_)
        if not t:
            raise LookupError("Transacción no encontrada (mock)")
        r: EstadoTransaccion = {"id": id_, "estado": "PAGADO" if t.get("pagadoEn") else "PENDIENTE",
                                "montoMXN": t["montoMXN"]}
        if t.get("pagadoEn"):
            r["pagadoEn"] = t["pagadoEn"]
        return r

    def estado_cobro(self, cobro: dict[str, Any]) -> EstadoCobro:
        """Sin aceptación simulada en esta instancia responde PENDIENTE: lo mismo que pey cuando la familia
        rechazó, pospuso o no vio el cobro (pey no distingue esos casos)."""
        t = self._emitidos.get(cobro["id"])
        if not t or not t.get("pagadoEn"):
            return {"estado": "PENDIENTE"}
        return {"estado": "PAGADO", "transaccionId": cobro["id"], "montoMXN": t["montoMXN"], "pagadoEn": t["pagadoEn"]}

    def interpretar_webhook(self, payload: Any) -> PagoRecibido:
        return interpretar_evento_pey(payload)

    def simular_aceptacion(self, cobro: dict[str, Any], metadatos: dict[str, str],
                           monto_pagado: float | None = None) -> dict[str, Any]:
        """Simula que la familia ACEPTÓ el Mensaje de Cobro en su banco: produce el webhook que mandaría pey.
        Los datos bancarios son ceros. Rechazar o posponer no genera webhook, igual que en pey."""
        pagado_en = self._ahora()
        previo = self._emitidos.get(cobro["id"])
        if previo:
            previo["pagadoEn"] = pagado_en
        evento: dict[str, Any] = {
            "type": "codi.pn.payment_received" if cobro["medio"] == "push" else "codi.qr.payment_received",
            "amount": cobro["montoMXN"] if monto_pagado is None else monto_pagado,
            "apiKeyId": "DEMO0000000000000000000000",
        }
        if cobro["medio"] == "qr":
            evento["codiQrId"] = cobro["id"]
        evento.update({
            "concept": cobro["concepto"],
            "datePaid": pagado_en,
            "numRef": cobro["referencia"],
            # En push, pey reporta la misma transacción que devolvió al crear el cobro.
            "transactionId": cobro["id"] if cobro["medio"] == "push" else id_tipo_ulid(self._azar, pagado_en * 1000),
            "metadata": {
                "clabe": "000000000000000000", "bankCode": 0, "accountType": 40,
                "description": cobro["concepto"], "trackingKey": "DEMO" + _digitos(10, self._azar),
                "externalMetadata": metadatos,
            },
        })
        return evento
