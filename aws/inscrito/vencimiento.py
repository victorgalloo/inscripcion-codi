"""Vencimiento de Mensajes de Cobro (port de `src/vencimiento.ts`).

pey solo manda webhook cuando el cobro se PAGA; no avisa si la familia lo rechaza, lo pospone o lo deja
vencer. Por eso, al llegar la vigencia sin webhook, se consulta al proveedor:
  - PAGADO    → se perdió el webhook: se concilia con lo que reporta el proveedor.
  - PENDIENTE → el cobro queda «vencido o rechazado» y el agente ofrece uno NUEVO (folio y referencia
                nuevos) o el QR. Nunca se reutiliza el vencido.

Lógica pura (sin storage): la usa el tablero desde su alarma (tablero.py).
"""

from __future__ import annotations

import math
from typing import Any

Lead = dict[str, Any]


def esta_vigente(c: dict[str, Any] | None) -> bool:
    return bool(c) and (c.get("estado") or "vigente") == "vigente"


def proximo_vencimiento(leads: list[Lead]) -> int | None:
    """Unix (s) del próximo vencimiento pendiente de revisar, si hay."""
    fechas = [l["cobro"]["expiraEn"] for l in leads if l["etapa"] != "pagado" and esta_vigente(l.get("cobro"))]
    return min(fechas) if fechas else None


def revisar_vencimiento(lead: Lead, pagos: Any, ahora: int) -> dict[str, Any]:
    """`{"tipo": "sin_cambio" | "vencido" (+lead) | "pagado_sin_webhook" (+pago) | "error" (+error)}`."""
    c = lead.get("cobro")
    if not esta_vigente(c) or lead["etapa"] == "pagado" or ahora < c["expiraEn"]:
        return {"tipo": "sin_cambio"}
    try:
        e = pagos.estado_cobro({"medio": c["medio"], "id": c["id"]})
    except Exception as err:  # noqa: BLE001 — cualquier falla del proveedor: el cobro sigue vigente
        return {"tipo": "error", "error": str(err)}
    if e["estado"] == "PAGADO":
        pago = {
            "medio": c["medio"],
            "transaccionId": e["transaccionId"] if e.get("transaccionId") is not None else c["id"],
            "cobroId": c["id"] if c["medio"] == "qr" else None,
            # Si el proveedor no reporta monto, NaN hace que la conciliación lo mande a revisión.
            "montoMXN": e["montoMXN"] if e.get("montoMXN") is not None else math.nan,
            "referencia": e.get("referencia") or c["referencia"],
            "concepto": c["concepto"],
            "pagadoEn": e["pagadoEn"] if e.get("pagadoEn") is not None else ahora,
            "claveRastreo": e.get("claveRastreo"),
            "metadatos": {"leadId": lead["id"]},
        }
        return {"tipo": "pagado_sin_webhook", "pago": {k: v for k, v in pago.items() if v is not None}}
    return {"tipo": "vencido", "lead": {**lead, "cobro": {**c, "estado": "vencido_o_rechazado"}}}


def poner_cobro_nuevo(lead: Lead, nuevo: dict[str, Any]) -> Lead:
    """Pone un cobro NUEVO en el lead. El anterior pasa al historial: si seguía vigente queda «sustituido»
    (un pago tardío de ese cobro no coincidirá en referencia y se irá a revisión, no a «pagado»)."""
    anteriores = list(lead.get("cobrosAnteriores") or [])
    if lead.get("cobro"):
        anteriores.append({**lead["cobro"], "estado": "sustituido"} if esta_vigente(lead["cobro"]) else lead["cobro"])
    actualizado = {k: v for k, v in lead.items() if k != "nota"}
    actualizado.update(etapa="cobro_enviado", cobro={**nuevo, "estado": "vigente"}, cobrosAnteriores=anteriores[-10:])
    return actualizado
