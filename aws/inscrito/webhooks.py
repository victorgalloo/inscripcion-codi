"""Verificación de webhooks con Standard Webhooks (https://www.standardwebhooks.com), el esquema con el
que pey firma sus avisos. Port de `src/webhooks.ts`.

  webhook-id:        id único del mensaje (llave de idempotencia)
  webhook-timestamp: unix en segundos
  webhook-signature: "v1,<base64(HMAC-SHA256(secreto, f"{id}.{timestamp}.{cuerpo}"))>"
                     (puede traer varias firmas separadas por espacio)
  secreto:           "whsec_<base64>"
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from collections.abc import Mapping
from typing import Any

TOLERANCIA_SEGUNDOS = 5 * 60


def _hmac(secreto: str, contenido: str) -> str:
    llave = base64.b64decode(secreto[6:] if secreto.startswith("whsec_") else secreto)
    return base64.b64encode(hmac.new(llave, contenido.encode(), hashlib.sha256).digest()).decode()


def firmar_webhook(secreto: str, id_: str, timestamp: int, cuerpo: str) -> str:
    """Firma un cuerpo como lo haría pey. La demo lo usa para emitir webhooks simulados."""
    return "v1," + _hmac(secreto, f"{id_}.{timestamp}.{cuerpo}")


def verificar_webhook(secreto: str, encabezados: Mapping[str, str], cuerpo: str,
                      ahora: int | None = None) -> dict[str, Any]:
    """`{"ok": True, "id", "timestamp"}` o `{"ok": False, "motivo"}`. Encabezados sin importar mayúsculas."""
    ahora = int(time.time()) if ahora is None else ahora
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
        partes = f.split(",")
        version, valor = partes[0], (partes[1] if len(partes) > 1 else "")
        if version == "v1" and valor and hmac.compare_digest(valor, esperada):
            return {"ok": True, "id": id_, "timestamp": timestamp}
    return {"ok": False, "motivo": "Firma inválida"}
