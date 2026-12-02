"""Agente de cobranza vía CoDi (port de `src/cobranza.ts`).

El día de la colegiatura el agente manda SOLO el cobro: push CoDi al celular de la familia + mensaje de
WhatsApp. Antes y después, recordatorios. Si la familia paga, la secuencia se detiene; si no, el agente
reintenta con un cobro NUEVO (nunca reutiliza uno vencido), ofrece QR y liga, y al final avisa al
colegio para que una persona hable con la familia.

Lógica pura: el tablero la llama desde su alarma con `pasos_pendientes(plan, anio, mes, estado, ahora)`.
Hora: centro de México (UTC-6 todo el año desde 2022, sin horario de verano).

Un plan (`PlanColegiatura`) es un diccionario: familiaId, alumno, celular, montoMXN, diaDePago (1-28),
descuentoProntoPagoMXN (opcional) y codiActivo.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from .mensajes import pesos

OFFSET_CDMX_SEG = -6 * 3600

Plan = dict[str, Any]
Paso = dict[str, Any]  # {tipo, en, cobra, medios}

# tipo, día relativo al de pago, hora CDMX, ¿cobra?, medios, ¿solo sin CoDi?
SECUENCIA: tuple[dict[str, Any], ...] = (
    {"tipo": "adopcion", "dia": -5, "hora": 10, "cobra": False, "medios": ["whatsapp"], "soloSinCodi": True},
    {"tipo": "aviso_previo", "dia": -3, "hora": 10, "cobra": False, "medios": ["whatsapp"]},
    {"tipo": "aviso_vispera", "dia": -1, "hora": 18, "cobra": False, "medios": ["whatsapp"]},
    {"tipo": "cobro_dia", "dia": 0, "hora": 9, "cobra": True, "medios": ["push", "whatsapp"]},
    {"tipo": "reintento_tarde", "dia": 0, "hora": 18, "cobra": True, "medios": ["push", "whatsapp"]},
    {"tipo": "reintento_siguiente", "dia": 1, "hora": 9, "cobra": True, "medios": ["push", "qr", "whatsapp"]},
    {"tipo": "ultimo_aviso", "dia": 3, "hora": 9, "cobra": True, "medios": ["push", "qr", "liga", "whatsapp"]},
    {"tipo": "escalar_colegio", "dia": 5, "hora": 9, "cobra": False, "medios": ["aviso_colegio"]},
)


def instante_cdmx(anio: int, mes: int, dia: int, hora: int) -> int:
    """Unix (s) de `hora`:00 CDMX del día `dia` de `mes` (1-12). Como Date.UTC, `dia` puede salirse del mes."""
    utc = datetime(anio, mes, 1, tzinfo=timezone.utc) + timedelta(days=dia - 1, hours=hora)
    return int(utc.timestamp()) - OFFSET_CDMX_SEG


def validar_plan(p: Plan) -> None:
    dia = p.get("diaDePago")
    if not isinstance(dia, int) or isinstance(dia, bool) or not 1 <= dia <= 28:
        raise ValueError("diaDePago debe ser un entero de 1 a 28")
    monto = p.get("montoMXN")
    if not (isinstance(monto, (int, float)) and math.isfinite(monto) and monto > 0):
        raise ValueError("montoMXN debe ser mayor que 0")
    desc = p.get("descuentoProntoPagoMXN") or 0
    if desc < 0 or desc >= monto:
        raise ValueError("descuento fuera de rango")


def calendario_del_mes(p: Plan, anio: int, mes: int) -> list[Paso]:
    validar_plan(p)
    return [
        {"tipo": r["tipo"], "en": instante_cdmx(anio, mes, p["diaDePago"] + r["dia"], r["hora"]),
         "cobra": r["cobra"], "medios": list(r["medios"])}
        for r in SECUENCIA if not r.get("soloSinCodi") or not p["codiActivo"]
    ]


def pasos_pendientes(p: Plan, anio: int, mes: int, estado: dict[str, Any], ahora: int) -> list[Paso]:
    """Lo que toca hacer ahora. Si ya pagó, nada. Si se juntaron varios pasos (la alarma se atrasó), solo
    se ejecuta el MÁS reciente: nunca dos pushes seguidos. `estado`: {pagado, hechos}."""
    if estado["pagado"]:
        return []
    vencidos = [x for x in calendario_del_mes(p, anio, mes) if x["en"] <= ahora and x["tipo"] not in estado["hechos"]]
    return vencidos[-1:]


def proxima_alarma(p: Plan, anio: int, mes: int, estado: dict[str, Any], ahora: int) -> int | None:
    """Siguiente instante para programar la alarma, o None si el mes terminó o ya pagó."""
    if estado["pagado"]:
        return None
    return next((x["en"] for x in calendario_del_mes(p, anio, mes)
                 if x["en"] > ahora and x["tipo"] not in estado["hechos"]), None)


def monto_del_paso(p: Plan, tipo: str) -> float:
    """El descuento por pronto pago solo vale el día de pago."""
    desc = p.get("descuentoProntoPagoMXN") or 0
    return p["montoMXN"] - desc if tipo in ("cobro_dia", "reintento_tarde") else p["montoMXN"]


MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]


def mensaje_paso(p: Plan, tipo: str, mes: int) -> str:
    """Texto de WhatsApp de cada paso (el detalle del cobro lo agrega mensaje_antes_del_cobro)."""
    m = MESES[mes - 1] if 1 <= mes <= 12 else ""
    monto = pesos(monto_del_paso(p, tipo))
    alumno, dia = p["alumno"], p["diaDePago"]
    descuento = p.get("descuentoProntoPagoMXN")
    desc = f" Si pagas ese día con CoDi te queda en {pesos(p['montoMXN'] - descuento)}." if descuento else ""
    textos = {
        "adopcion": (f"Hola 👋 La colegiatura de {m} de {alumno} ya se puede pagar con CoDi: un toque en la app de "
                     "tu banco, sin comisión y sin dictar CLABE. ¿Con qué banco pagas? Te digo cómo activarlo en un minuto."),
        "aviso_previo": (f"Hola 👋 El día {dia} te llega a la app de tu banco la solicitud CoDi de la colegiatura de "
                         f"{m} de {alumno} ({pesos(p['montoMXN'])}).{desc} Solo tocas Aceptar."),
        # Mismo monto que traerá el push de mañana (con el descuento de pronto pago, si hay).
        "aviso_vispera": (f"Mañana a las 9:00 te llega la solicitud CoDi de la colegiatura de {alumno}. "
                          f"Es de {pesos(monto_del_paso(p, 'cobro_dia'))}, sin comisión."),
        "cobro_dia": (f"Ya te llegó la solicitud CoDi de la colegiatura de {m} de {alumno} por {monto}. "
                      "Ábrela en tu banco y toca Aceptar."),
        "reintento_tarde": (f"Te reenvié la solicitud CoDi de la colegiatura de {alumno} ({monto}); la de la mañana "
                            "ya venció. Hoy todavía aplica el precio de pronto pago."),
        "reintento_siguiente": (f"La colegiatura de {alumno} sigue pendiente. Te mandé una solicitud CoDi nueva y "
                                "este QR por si prefieres escanearlo desde otra app."),
        "ultimo_aviso": (f"Último recordatorio de la colegiatura de {m} de {alumno} ({monto}): solicitud CoDi, QR o "
                         "liga de pago, la que te quede mejor. Si necesitas otra fecha, dímelo aquí y lo veo con el colegio."),
        "escalar_colegio": (f"Colegiatura de {m} de {alumno} sin pagar tras 5 cobros CoDi y recordatorios. El agente "
                            "deja de insistir: toca que el colegio hable con la familia."),
    }
    return textos[tipo]
