"""Elige el proveedor de facturación y arma la configuración del colegio emisor. Port de
`src/facturacion/fabrica.ts`."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Callable

from .mock import FacturacionMock
from .proveedor_http import FacturacionHttp

# Emisor de la DEMO: todo ficticio. «AAA010101AAA» es el RFC de ejemplo de ambientes de prueba; el régimen
# 601 (general de ley, personas morales) y el CP son valores por defecto que cada colegio cambia por los suyos.
EMISOR_DEMO = {"rfc": "AAA010101AAA", "nombre": "COLEGIO AURORA (DEMO)", "regimenFiscal": "601", "codigoPostal": "06000"}


def llave_texto_o_boveda(v: Any) -> str | Callable[[], str]:
    """Texto o bóveda (objeto con `get()`), igual que `llave_pey`: la bóveda se lee al primer uso."""
    if isinstance(v, str):
        return v
    return v.get if v else ""


def crear_facturacion(env: Mapping[str, Any], transporte: Callable | None = None,
                      ahora: Callable[[], int] | None = None):
    if env.get("FACTURACION_PROVEEDOR") == "http":
        if not env.get("FACTURACION_URL"):
            raise ValueError("FACTURACION_URL no configurada")
        return FacturacionHttp(
            base=env["FACTURACION_URL"],
            api_key=llave_texto_o_boveda(env.get("FACTURACION_API_KEY")),
            cabecera=env.get("FACTURACION_AUTH_CABECERA"),
            prefijo=env.get("FACTURACION_AUTH_PREFIJO"),
            rutas={"emitir": env.get("FACTURACION_RUTA_EMITIR"), "consultar": env.get("FACTURACION_RUTA_CONSULTAR"),
                   "cancelar": env.get("FACTURACION_RUTA_CANCELAR"), "archivo": env.get("FACTURACION_RUTA_ARCHIVO")},
            **({"transporte": transporte} if transporte else {}),
        )
    return FacturacionMock(ahora=ahora)


def secreto_webhook_facturacion(env: Mapping[str, Any]) -> str | None:
    """Secreto de los webhooks de facturación (whsec_…): texto o bóveda."""
    v = env.get("FACTURACION_WEBHOOK_SECRET")
    if isinstance(v, str):
        return v or None
    return v.get() if v else None


def config_facturador(env: Mapping[str, Any]) -> dict[str, Any]:
    claves: dict[str, str] = {}
    if env.get("FACTURACION_CLAVES_PRODSERV"):
        try:
            j = json.loads(env["FACTURACION_CLAVES_PRODSERV"])
        except ValueError:
            raise ValueError('FACTURACION_CLAVES_PRODSERV debe ser JSON: {"Primaria":"########", …}') from None
        if isinstance(j, dict):
            claves = {k: v for k, v in j.items() if isinstance(v, str) and re.fullmatch(r"[0-9]{8}", v)}
    return {
        "emisor": {
            "rfc": env.get("FACTURACION_EMISOR_RFC") or EMISOR_DEMO["rfc"],
            "nombre": env.get("FACTURACION_EMISOR_NOMBRE") or EMISOR_DEMO["nombre"],
            "regimenFiscal": env.get("FACTURACION_EMISOR_REGIMEN") or EMISOR_DEMO["regimenFiscal"],
            "codigoPostal": env.get("FACTURACION_EMISOR_CP") or EMISOR_DEMO["codigoPostal"],
        },
        "claves": claves,
    }
