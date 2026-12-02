"""Elige el proveedor de CoDi según la configuración (port de `src/pagos/fabrica.ts`).

En AWS las llaves viven en Secrets Manager. `env` es un diccionario con los mismos nombres que el
Worker; los secretos llegan como objetos con `get()` que leen la bóveda al primer uso (en Cloudflare
era el Secrets Store; aquí, Secrets Manager).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable, Protocol

from .mock import PagosCoDiMock
from .pey import PagosCoDiPey


class SecretoBoveda(Protocol):
    def get(self) -> str: ...


def llave_pey(env: Mapping[str, Any]) -> str | Callable[[], str]:
    """La API key: primero el secreto de texto; si no, la de la bóveda (se lee al primer uso)."""
    if env.get("PEY_API_KEY"):
        return env["PEY_API_KEY"]
    boveda = env.get("PEY_API_KEY_TEST")
    return boveda.get if boveda else ""


def crear_pagos(env: Mapping[str, Any], ahora: Callable[[], int] | None = None):
    """`ahora` (unix s) es el reloj del que calcula `expiraEn`; por omisión, el del sistema."""
    reloj = {"ahora": ahora} if ahora else {}
    if env.get("PAGOS_PROVEEDOR") == "pey":
        return PagosCoDiPey(llave_pey(env), cuenta_colegio=env.get("PEY_BANK_ACCOUNT_ID"), **reloj)
    return PagosCoDiMock(**reloj)


def secreto_webhook(env: Mapping[str, Any]) -> str | None:
    """Secreto de los webhooks (whsec_…): texto o bóveda."""
    if env.get("CODI_WEBHOOK_SECRET"):
        return env["CODI_WEBHOOK_SECRET"]
    boveda = env.get("PEY_WEBHOOK_SECRET_TEST")
    return boveda.get() if boveda else None
