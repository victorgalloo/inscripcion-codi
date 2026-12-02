"""Respuestas HTTP para API Gateway (HTTP API, payload 2.0), con el mismo JSON que el Worker.

Lo usan api.py y los módulos que arman respuestas completas (agente.py, facturas.py), como en el TS
devuelven un `Response`.
"""

from __future__ import annotations

import base64
import json
import math
from typing import Any

JSON = "application/json; charset=utf-8"


def limpio(v: Any) -> Any:
    """Como JSON.stringify: NaN → null y 4700.0 → 4700."""
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
        return int(v) if v.is_integer() else v
    if isinstance(v, dict):
        return {k: limpio(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [limpio(x) for x in v]
    return v


def respuesta(datos: Any, status: int = 200, tipo: str = JSON,
              encabezados: dict[str, str] | None = None) -> dict[str, Any]:
    cuerpo = datos if isinstance(datos, str) else json.dumps(limpio(datos), ensure_ascii=False, allow_nan=False)
    return {"statusCode": status,
            "headers": {"Content-Type": tipo, "Cache-Control": "no-store", **(encabezados or {})},
            "body": cuerpo}


def respuesta_binaria(datos: bytes, tipo: str, encabezados: dict[str, str] | None = None,
                      status: int = 200) -> dict[str, Any]:
    """PDF u otro binario: API Gateway lo pide en base64 con `isBase64Encoded`."""
    return {"statusCode": status,
            "headers": {"Content-Type": tipo, "Cache-Control": "no-store", **(encabezados or {})},
            "body": base64.b64encode(datos).decode(), "isBase64Encoded": True}


def cuerpo_json(r: dict[str, Any]) -> Any:
    """El JSON de una respuesta (para las pruebas y para el webhook simulado en proceso)."""
    return json.loads(r["body"])
