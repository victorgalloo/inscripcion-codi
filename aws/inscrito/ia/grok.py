"""Cliente mínimo de Grok (xAI) con la biblioteca estándar: `POST {GROK_BASE}/chat/completions` (API compatible con
chat completions), `Authorization: Bearer`, salida estructurada por JSON Schema, 8 s de tiempo límite y UN intento.

Modelo y precios salen del entorno (el stack los toma del contexto de CDK); aquí solo están los valores por omisión:
  GROK_API_KEY          llave (en el secreto inscrito/pey, llave `grokApiKey`). Sin llave no hay IA.
  GROK_BASE             https://api.x.ai/v1
  GROK_MODELO           grok-4.3
  GROK_USD_M_ENTRADA    1.25  (USD por millón de tokens de entrada)
  GROK_USD_M_SALIDA     2.50  (USD por millón de tokens de salida)
  GROK_TOPE_USD         25    (tope duro de gasto; ver gasto.py)

El transporte se inyecta como en avisos.py: las pruebas pasan uno falso y nunca hay red.
"""

from __future__ import annotations

import json
import logging
import math
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any, Callable

log = logging.getLogger("inscrito.ia")

GROK_BASE = "https://api.x.ai/v1"
MODELO = "grok-4.3"
USD_M_ENTRADA = 1.25
USD_M_SALIDA = 2.50
TOPE_USD = 25.0
TIEMPO_LIMITE_S = 8.0
# Lo más que puede escribir el modelo por llamada (los mensajes son cortos).
MAX_TOKENS = 400
# Para la reserva previa del gasto (gasto.py): se aparta lo peor de una llamada antes de hacerla. La salida
# reserva más que MAX_TOKENS por si el modelo cobra tokens de razonamiento aparte; la entrada se estima con
# 1 token cada 2 bytes (el español real va por 3 o 4).
RESERVA_TOKENS_SALIDA = 4000

# (método, url, encabezados, cuerpo, timeout s) → (status, cuerpo). Mismo contrato que avisos.py.
Transporte = Callable[[str, str, dict[str, str], bytes, float], tuple[int, bytes]]


class ErrorGrok(Exception):
    """El modelo no contestó algo usable (HTTP ≠ 2xx, JSON roto, sin contenido). Quien llama usa la plantilla."""

    def __init__(self, mensaje: str, tokens: tuple[int, int] | None = None):
        super().__init__(mensaje)
        self.tokens = tokens  # (entrada, salida) si la respuesta los trajo: se cobran igual


def transporte_urllib(metodo: str, url: str, encabezados: dict[str, str], cuerpo: bytes,
                      timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=encabezados)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (base https de xAI configurada)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _numero_positivo(v: Any, omision: float) -> float:
    if v is None or v == "":
        return omision
    n = float(v)
    if not (math.isfinite(n) and n > 0):
        raise ValueError(f"no es un número positivo: {v!r}")
    return n


def config_grok(env: Mapping[str, Any]) -> dict[str, Any] | None:
    """La configuración de Grok, o None si no hay llave o los precios no son válidos (sin precio no se puede
    contar el gasto, así que tampoco se llama)."""
    llave = env.get("GROK_API_KEY")
    try:
        cfg = {
            "base": (env.get("GROK_BASE") or GROK_BASE).rstrip("/"),
            "modelo": env.get("GROK_MODELO") or MODELO,
            "usdMEntrada": _numero_positivo(env.get("GROK_USD_M_ENTRADA"), USD_M_ENTRADA),
            "usdMSalida": _numero_positivo(env.get("GROK_USD_M_SALIDA"), USD_M_SALIDA),
            "topeUSD": _numero_positivo(env.get("GROK_TOPE_USD"), TOPE_USD),
        }
    except ValueError as e:
        log.warning("Configuración de Grok inválida, sin IA: %s", e)
        return None
    if not cfg["base"].startswith("https://"):
        log.warning("GROK_BASE debe ser https, sin IA")
        return None
    return {**cfg, "llave": llave or None}


def micro_usd(cfg: Mapping[str, Any], tokens_entrada: int, tokens_salida: int) -> int:
    """Costo en micro-dólares, redondeado hacia arriba: tokens × (USD por millón) = micro-USD."""
    return math.ceil(tokens_entrada * cfg["usdMEntrada"] + tokens_salida * cfg["usdMSalida"])


def reserva_micro_usd(cfg: Mapping[str, Any], cuerpo: bytes) -> int:
    """Lo más que puede costar una llamada con este cuerpo (se aparta del tope antes de llamar)."""
    return micro_usd(cfg, math.ceil(len(cuerpo) / 2), RESERVA_TOKENS_SALIDA)


def tokens_de(usage: Any) -> tuple[int, int] | None:
    """(entrada, salida) de `usage`. Salida = total − entrada si viene `total_tokens` (así cuentan los tokens de
    razonamiento, vengan dentro de `completion_tokens` o aparte); si no, completion + reasoning."""
    if not isinstance(usage, dict):
        return None
    try:
        entrada = int(usage["prompt_tokens"])
        if usage.get("total_tokens") is not None:
            salida = int(usage["total_tokens"]) - entrada
        else:
            detalle = usage.get("completion_tokens_details") or {}
            salida = int(usage.get("completion_tokens") or 0) + int(detalle.get("reasoning_tokens") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    if entrada < 0 or salida < 0:
        return None
    return entrada, salida


def cuerpo_solicitud(cfg: Mapping[str, Any], mensajes: list[dict[str, str]], nombre: str,
                     esquema: dict[str, Any]) -> bytes:
    return json.dumps({
        "model": cfg["modelo"],
        "messages": mensajes,
        "response_format": {"type": "json_schema", "json_schema": {"name": nombre, "strict": True, "schema": esquema}},
        "temperature": 0.2,
        "max_tokens": MAX_TOKENS,
    }, ensure_ascii=False).encode()


def completar(cfg: Mapping[str, Any], cuerpo: bytes, transporte: Transporte = transporte_urllib,
              timeout: float = TIEMPO_LIMITE_S) -> tuple[dict[str, Any], tuple[int, int] | None]:
    """Una llamada, sin reintentos. Devuelve (JSON que escribió el modelo, (tokens entrada, salida) o None).
    Lanza ErrorGrok (o lo que lance el transporte: timeout, DNS) si no hay algo usable."""
    enc = {"Content-Type": "application/json", "Authorization": f"Bearer {cfg['llave']}"}
    status, crudo = transporte("POST", f"{cfg['base']}/chat/completions", enc, cuerpo, timeout)
    try:
        r = json.loads(crudo.decode(errors="replace"))
    except ValueError:
        r = None
    tokens = tokens_de(r.get("usage")) if isinstance(r, dict) else None
    if not 200 <= status < 300:
        # Nunca se registra el cuerpo de la respuesta completo (podría repetir lo que se mandó).
        raise ErrorGrok(f"Grok respondió HTTP {status}", tokens)
    try:
        contenido = r["choices"][0]["message"]["content"]
        salida = json.loads(contenido)
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise ErrorGrok("Grok no devolvió JSON en el mensaje", tokens) from e
    if not isinstance(salida, dict):
        raise ErrorGrok("Grok no devolvió un objeto JSON", tokens)
    return salida, tokens
