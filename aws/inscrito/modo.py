"""Reglas del modo «pey» (API real) para que la demo no cobre de más ni a desconocidos (port de `src/modo.ts`).

- Monto: en modo pey se cobra PEY_MONTO_PRUEBA_MXN (p. ej. "0.01") en vez de la cuota ficticia de $4,850,
  mientras la cuenta receptora sea la CLABE de pruebas de pey (lo pagado no se devuelve).
- Push: en modo pey SOLO va al celular de prueba configurado (secreto PEY_CELULAR_PRUEBA). El celular
  ficticio de la demo nunca recibe un push real, y sin celular de prueba solo hay QR.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from .demo import CUOTA_INSCRIPCION, ESCUELA_DEMO


def numero_js(texto: Any) -> float:
    """`Number(texto)` de JavaScript (enteros como int, para que el JSON salga igual: 1 y no 1.0)."""
    try:
        n = float(str(texto).strip() or "0")
    except ValueError:
        return math.nan
    return int(n) if math.isfinite(n) and n.is_integer() else n


def beneficiario_segun_modo(env: Mapping[str, Any]) -> str:
    """El beneficiario que se le dice a la familia debe ser el titular REAL de la CLABE que cobra."""
    if env.get("PAGOS_PROVEEDOR") != "pey":
        return ESCUELA_DEMO["razonSocial"]
    return env.get("PEY_BENEFICIARIO") or "Titular de la CLABE ligada a la API key de pey"


def cuota_segun_modo(env: Mapping[str, Any]) -> dict[str, Any]:
    if env.get("PAGOS_PROVEEDOR") != "pey" or not env.get("PEY_MONTO_PRUEBA_MXN"):
        return dict(CUOTA_INSCRIPCION)
    monto = numero_js(env["PEY_MONTO_PRUEBA_MXN"])
    if not (math.isfinite(monto) and monto > 0):
        raise ValueError("PEY_MONTO_PRUEBA_MXN inválido")
    return {**CUOTA_INSCRIPCION, "montoMXN": monto, "concepto": "Prueba Inscrito (apartado)"}


def celular_destino(env: Mapping[str, Any], celular_del_lead: str) -> str | None:
    """A qué celular va el push. `None` = push no permitido en este modo."""
    if env.get("PAGOS_PROVEEDOR") != "pey":
        return celular_del_lead
    c = re.sub(r"\D", "", env.get("PEY_CELULAR_PRUEBA") or "")
    return c if re.fullmatch(r"[0-9]{10}", c) else None
