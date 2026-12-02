"""Firma Standard Webhooks (https://www.standardwebhooks.com): con ella firma pey sus avisos y con ella el
plugin firma el aviso al sitio WordPress. Propia del plugin (no importa nada de Inscrito).

  webhook-id:        id único del mensaje (llave de idempotencia)
  webhook-timestamp: unix en segundos
  webhook-signature: "v1,<base64(HMAC-SHA256(secreto, f"{id}.{timestamp}.{cuerpo}"))>" (puede traer varias,
                     separadas por espacio)
  secreto:           "whsec_<base64>"
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from typing import Any

TOLERANCIA_SEGUNDOS = 5 * 60


def _hmac(secreto: str, contenido: str) -> str:
    llave = base64.b64decode(secreto[6:] if secreto.startswith("whsec_") else secreto)
    return base64.b64encode(hmac.new(llave, contenido.encode(), hashlib.sha256).digest()).decode()


def firmar(secreto: str, id_: str, timestamp: int, cuerpo: str) -> str:
    return "v1," + _hmac(secreto, f"{id_}.{timestamp}.{cuerpo}")


def verificar(secreto: str, encabezados: Mapping[str, str], cuerpo: str, ahora: int) -> dict[str, Any]:
    """`{"ok": True, "id", "timestamp"}` o `{"ok": False, "motivo"}`. Encabezados sin importar mayúsculas."""
    enc = {k.lower(): v for k, v in encabezados.items()}
    id_, ts, firmas = enc.get("webhook-id"), enc.get("webhook-timestamp"), enc.get("webhook-signature")
    if not id_ or not ts or not firmas:
        return {"ok": False, "motivo": "Faltan encabezados webhook-*"}
    try:
        timestamp = int(ts)
    except ValueError:
        return {"ok": False, "motivo": "webhook-timestamp inválido"}
    if abs(ahora - timestamp) > TOLERANCIA_SEGUNDOS:
        return {"ok": False, "motivo": "webhook-timestamp fuera de tolerancia"}
    esperada = _hmac(secreto, f"{id_}.{timestamp}.{cuerpo}")
    for f in firmas.split(" "):
        version, _, valor = f.partition(",")
        if version == "v1" and valor and hmac.compare_digest(valor, esperada):
            return {"ok": True, "id": id_, "timestamp": timestamp}
    return {"ok": False, "motivo": "Firma inválida"}
