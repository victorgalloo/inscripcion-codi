"""Agenda del agente de cobranza (port de `src/agenda-cobranza.ts`): lleva una colegiatura del mes de una
familia de principio a fin sobre el calendario de cobranza.py.

- `ejecutar(c, ahora, ejecutor)` corre lo que toque «ahora» (la alarma del tablero; en la demo, al
  adelantar el reloj). Si el paso cobra, el ejecutor manda un Mensaje de Cobro CoDi NUEVO por el API.
- `marcar_pagada` concilia el webhook: solo vale si la referencia es de un cobro de ESTA colegiatura y el
  monto coincide; entonces la secuencia se detiene.
- `resumen` da los números del tablero.

Lógica pura: sin storage ni red. El celular nunca sale de aquí completo (`publica`).
"""

from __future__ import annotations

from typing import Any, Protocol

from .cobranza import (
    calendario_del_mes,
    mensaje_paso,
    monto_del_paso,
    pasos_pendientes,
    proxima_alarma,
    validar_plan,
)

Colegiatura = dict[str, Any]


class EjecutorCobranza(Protocol):
    def cobrar(self, c: Colegiatura, paso: dict[str, Any], monto_mxn: float) -> dict[str, Any]:
        """Manda un Mensaje de Cobro CoDi nuevo y devuelve {referencia, id?, concepto?}."""
        ...


def nueva_colegiatura(plan: dict[str, Any], anio: int, mes: int) -> Colegiatura:
    """Una colegiatura nueva; el reloj arranca un día antes del primer paso del mes."""
    validar_plan(plan)
    primero = calendario_del_mes(plan, anio, mes)[0]
    return {"id": f"{plan['familiaId']}-{anio}-{mes:02d}", "plan": plan, "anio": anio, "mes": mes,
            "pagada": False, "hechos": [], "reloj": primero["en"] - 24 * 3600, "cobros": [], "mensajes": []}


def _estado(c: Colegiatura) -> dict[str, Any]:
    return {"pagado": c["pagada"], "hechos": c["hechos"]}


def siguiente_paso(c: Colegiatura) -> dict[str, Any] | None:
    """El siguiente paso que falta, según el reloj de la colegiatura."""
    en = proxima_alarma(c["plan"], c["anio"], c["mes"], _estado(c), c["reloj"])
    if en is None:
        return None
    return next((p for p in calendario_del_mes(c["plan"], c["anio"], c["mes"]) if p["en"] == en), None)


def ejecutar(c: Colegiatura, ahora: int, ejecutor: EjecutorCobranza) -> dict[str, Any]:
    """Corre lo que toca en `ahora` (a lo más un paso). Devuelve {colegiatura, paso?}."""
    reloj = max(c["reloj"], ahora)
    pendientes = pasos_pendientes(c["plan"], c["anio"], c["mes"], _estado(c), reloj)
    if not pendientes:
        return {"colegiatura": {**c, "reloj": reloj}}
    paso = pendientes[0]
    # Los pasos que se saltaron (alarma atrasada) cuentan como hechos: nunca se repiten.
    saltados = [p["tipo"] for p in calendario_del_mes(c["plan"], c["anio"], c["mes"])
                if p["en"] <= paso["en"] and p["tipo"] not in c["hechos"]]
    cobros = list(c["cobros"])
    if paso["cobra"]:
        monto = monto_del_paso(c["plan"], paso["tipo"])
        r = ejecutor.cobrar(c, paso, monto)
        cobros.append({"tipo": paso["tipo"], "montoMXN": monto, "en": reloj, **r})
    mensaje = {"tipo": paso["tipo"], "en": reloj, "texto": mensaje_paso(c["plan"], paso["tipo"], c["mes"]),
               "medios": paso["medios"]}
    return {"colegiatura": {**c, "reloj": reloj, "hechos": [*c["hechos"], *saltados], "cobros": cobros,
                            "mensajes": [*c["mensajes"], mensaje]},
            "paso": paso}


def avanzar(c: Colegiatura, ejecutor: EjecutorCobranza) -> dict[str, Any]:
    """Demo: adelanta el reloj al siguiente paso y lo ejecuta."""
    p = siguiente_paso(c)
    return ejecutar(c, p["en"], ejecutor) if p else {"colegiatura": c}


def marcar_pagada(c: Colegiatura, referencia: str, monto_mxn: float, pagado_en: int) -> dict[str, Any]:
    """Concilia un pago CoDi contra los cobros de esta colegiatura."""
    cobro = next((x for x in c["cobros"] if x["referencia"] == referencia), None)
    if not cobro:
        return {"tipo": "no_coincide", "motivo": "referencia de otro cobro"}
    if not abs(cobro["montoMXN"] - monto_mxn) <= 0.001:
        return {"tipo": "no_coincide", "motivo": "monto distinto"}
    if c["pagada"]:
        return {"tipo": "duplicado", "colegiatura": c}
    return {"tipo": "conciliado",
            "colegiatura": {**c, "pagada": True, "pagadaEn": pagado_en, "pagadaCon": cobro["tipo"]}}


def activar_codi(c: Colegiatura) -> Colegiatura:
    """La familia activó CoDi (agente de adopción): ya no le toca la guía de activación."""
    return {**c, "plan": {**c["plan"], "codiActivo": True}}


def resumen(cs: list[Colegiatura]) -> dict[str, Any]:
    pagadas = [c for c in cs if c["pagada"]]
    return {
        "familias": len(cs),
        "conCodi": sum(1 for c in cs if c["plan"]["codiActivo"]),
        "pagadas": len(pagadas),
        "pagadasALaPrimera": sum(1 for c in pagadas if c.get("pagadaCon") == "cobro_dia"),
        "cobrosCodi": sum(len(c["cobros"]) for c in cs),
        "montoCobradoMXN": sum(monto_del_paso(c["plan"], c.get("pagadaCon") or "cobro_dia") for c in pagadas),
        # Ya pasaron todos los intentos: el colegio habla con la familia.
        "paraElColegio": sum(1 for c in cs if not c["pagada"] and "escalar_colegio" in c["hechos"]),
    }


MESES_SIN_ACENTO = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
                    "octubre", "noviembre", "diciembre"]


def concepto_colegiatura(c: Colegiatura) -> str:
    """Concepto CoDi (≤ 40, sin acentos y sin el nombre del menor): «Colegiatura enero 2027»."""
    return f"Colegiatura {MESES_SIN_ACENTO[c['mes'] - 1]} {c['anio']}"


def proxima_alarma_colegiaturas(cs: list[Colegiatura], ahora: int) -> int | None:
    """Instante del próximo paso de las colegiaturas que mueve la alarma real (no las de demo)."""
    ts = [p["en"] for c in cs if not c.get("demo")
          if (p := siguiente_paso({**c, "reloj": max(c["reloj"], ahora)})) is not None]
    return min(ts) if ts else None


def publica(c: Colegiatura) -> Colegiatura:
    """Versión para el navegador: el celular va enmascarado."""
    return {**c, "plan": {**c["plan"], "celular": "••••••" + c["plan"]["celular"][-2:]}}
