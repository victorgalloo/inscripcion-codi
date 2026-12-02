"""Conciliación (port de `src/conciliacion.ts`): dado un pago CoDi recibido, encontrar a qué lead/cobro
pertenece y mover al lead a «Inscrito · Pagado». Lógica pura (sin red ni storage).

Un lead es un diccionario con las llaves del TypeScript (`id`, `familia`, `grado`, `canal`, `etapa`,
`cobro`, `cobrosAnteriores`, `pago`, `nota`…). Estado de un Mensaje de Cobro (`cobro["estado"]`):
  vigente               enviado y dentro de su vigencia (ausente en datos viejos = vigente)
  vencido_o_rechazado   llegó la vigencia sin pago (pey no distingue rechazo de vencimiento)
  sustituido            se mandó otro cobro nuevo en su lugar (p. ej. el QR de respaldo)
Un cobro que no está vigente NUNCA se reutiliza: se genera uno nuevo, con folio y referencia nuevos.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable
from typing import Any, Callable

ETAPAS = [
    {"id": "nuevo", "nombre": "Nuevo"},
    {"id": "informes", "nombre": "Informes enviados"},
    {"id": "cobro_enviado", "nombre": "Cobro CoDi enviado"},
    {"id": "pagado", "nombre": "Inscrito · Pagado"},
]

CENTAVO = 0.005

Lead = dict[str, Any]


def numero_texto(n: Any) -> str:
    """Un número como lo imprime JavaScript en una plantilla: 4850 (no 4850.0), NaN (no nan)."""
    if isinstance(n, float):
        if math.isnan(n):
            return "NaN"
        if n.is_integer():
            return str(int(n))
    return str(n)


def _ids(lead: Lead) -> list[str]:
    return [c.get("id") for c in [lead["cobro"], *(lead.get("cobrosAnteriores") or [])]]


def conciliar(leads: list[Lead], pago: dict[str, Any], ahora: int) -> dict[str, Any]:
    """Busca el lead del pago: primero por metadatos.leadId (lo mandamos al crear el cobro), luego por
    cobroContactoId, por IDC del QR o id de transacción y por último por referencia + monto.
    Devuelve `{"leads": nueva lista (no muta la original), "resultado": …}`."""
    meta = pago.get("metadatos") or {}
    con_cobro = [l for l in leads if l.get("cobro")]
    lead = (
        next((l for l in con_cobro if l["id"] == meta.get("leadId")), None)
        or next((l for l in con_cobro if l["id"] == meta.get("cobroContactoId")), None)
        or next((l for l in con_cobro if (pago.get("cobroId") or "") in _ids(l) or pago["transaccionId"] in _ids(l)), None)
        or next((l for l in con_cobro if l["cobro"]["referencia"] == pago["referencia"]
                 and abs(l["cobro"]["montoMXN"] - pago["montoMXN"]) < CENTAVO), None)
    )
    if not lead:
        return {"leads": leads, "resultado": {"tipo": "sin_cobro"}}
    if (lead.get("pago") or {}).get("transaccionId") == pago["transaccionId"]:
        return {"leads": leads, "resultado": {"tipo": "duplicado", "leadId": lead["id"]}}

    # El pago debe ser idéntico al cobro que mandamos: mismo monto y misma referencia. Si no, NO se marca
    # pagado ni se avisa al colegio como inscrito: va a revisión humana.
    cobro = lead["cobro"]
    esperado = {"montoMXN": cobro["montoMXN"], "referencia": cobro["referencia"]}
    recibido = {"montoMXN": pago["montoMXN"], "referencia": pago["referencia"]}
    motivos = []
    if lead["etapa"] == "pagado":
        motivos.append("el lead ya estaba pagado")
    # `not (x < CENTAVO)` en vez de `x >= CENTAVO`: con NaN (pey no reportó monto) también es distinto.
    if not abs(esperado["montoMXN"] - recibido["montoMXN"]) < CENTAVO:
        motivos.append("monto distinto")
    if esperado["referencia"] != recibido["referencia"]:
        motivos.append("referencia distinta")

    if motivos:
        motivo = " y ".join(motivos)
        actualizado = {
            **lead,
            "etapa": "pagado" if lead["etapa"] == "pagado" else "revision",
            "nota": (f"Pago CoDi rechazado en conciliación ({motivo}): {numero_texto(recibido['montoMXN'])} "
                     f"ref {recibido['referencia']} · esperado {numero_texto(esperado['montoMXN'])} "
                     f"ref {esperado['referencia']}. Revisar o devolver desde el banco del colegio."),
        }
        return {
            "leads": [actualizado if l["id"] == lead["id"] else l for l in leads],
            "resultado": {"tipo": "no_coincide", "leadId": lead["id"], "motivo": motivo,
                          "esperado": esperado, "recibido": recibido},
        }

    datos_pago = {
        "medio": pago["medio"], "transaccionId": pago["transaccionId"], "montoMXN": pago["montoMXN"],
        "comisionMXN": 0, "pagadoEn": pago["pagadoEn"], "claveRastreo": pago.get("claveRastreo"),
        "folioCodi": cobro["folioCodi"] if cobro.get("folioCodi") is not None else cobro["id"], "clabeOrdenante": pago.get("clabeOrdenante"),
        "conciliadoEn": ahora,
    }
    actualizado = {k: v for k, v in lead.items() if k != "nota"}
    actualizado.update(etapa="pagado", pago={k: v for k, v in datos_pago.items() if v is not None})
    return {
        "leads": [actualizado if l["id"] == lead["id"] else l for l in leads],
        "resultado": {"tipo": "conciliado", "leadId": lead["id"]},
    }


def nueva_referencia(leads: list[Lead], azar: Callable[[], float] = random.random,
                     otras: Iterable[str] = ()) -> str:
    """Referencia numérica CoDi de 7 dígitos que no choque con otra. Incluye las de cobros vencidos o
    sustituidos: una referencia nunca se reutiliza."""
    usadas = {c.get("referencia") for l in leads for c in [l.get("cobro"), *(l.get("cobrosAnteriores") or [])] if c}
    usadas.update(otras)
    while True:
        r = str(1_000_000 + int(azar() * 9_000_000))
        if r not in usadas:
            return r
