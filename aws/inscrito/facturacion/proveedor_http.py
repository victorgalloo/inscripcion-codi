"""FacturacionHttp: adaptador GENÉRICO para cualquier proveedor de timbrado por HTTP. Port de
`src/facturacion/http.ts`.

No conoce a ningún proveedor: manda el contrato canónico de facturacion/tipos.py (`SolicitudFactura`, JSON) y
espera de vuelta la respuesta canónica (`Factura`). Todo se configura con variables de la Lambda:

  FACTURACION_URL             base, p. ej. https://facturas.ejemplo.invalid/v1
  FACTURACION_API_KEY         secreto (en AWS: llave `facturacionApiKey` del secreto inscrito/pey)
  FACTURACION_AUTH_CABECERA   cabecera de autenticación        (por defecto «Authorization»)
  FACTURACION_AUTH_PREFIJO    prefijo del valor                 (por defecto «Bearer »; "" = la llave sola)
  FACTURACION_RUTA_EMITIR     POST                              (por defecto /facturas)
  FACTURACION_RUTA_CONSULTAR  GET                               (por defecto /facturas/{id})
  FACTURACION_RUTA_CANCELAR   POST                              (por defecto /facturas/{id}/cancelar)
  FACTURACION_RUTA_ARCHIVO    GET                               (por defecto /facturas/{id}/{formato})

Errores: 408, 429 y 5xx (o la red) son reintentables; el resto (4xx) no. El agente facturador decide cuántas
veces reintentar (facturador.py). Se llama `proveedor_http` y no `http` para no tapar al módulo estándar.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import quote

from .tipos import Factura, SolicitudFactura, validar_cancelacion

RUTAS_POR_DEFECTO = {
    "emitir": "/facturas",
    "consultar": "/facturas/{id}",
    "cancelar": "/facturas/{id}/cancelar",
    "archivo": "/facturas/{id}/{formato}",
}

# (método, url, encabezados, cuerpo) → (status, encabezados de la respuesta, cuerpo). Las pruebas pasan uno falso.
Transporte = Callable[[str, str, dict[str, str], "bytes | None"], tuple[int, dict[str, str], bytes]]


def transporte_urllib(metodo: str, url: str, encabezados: dict[str, str],
                      cuerpo: bytes | None) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=encabezados)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 (FACTURACION_URL configurada)
            return r.status, dict(r.headers.items()), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()), e.read()


class ErrorFacturacion(Exception):
    def __init__(self, status: int, mensaje: str):
        super().__init__(mensaje)
        self.status = status
        # status 0 = no hubo respuesta (red, DNS, timeout).
        self.reintentable = status == 0 or status == 408 or status == 429 or status >= 500


class FacturacionHttp:
    proveedor = "http"

    def __init__(self, base: str, api_key: str | Callable[[], str], cabecera: str | None = None,
                 prefijo: str | None = None, rutas: dict[str, str | None] | None = None,
                 transporte: Transporte = transporte_urllib):
        """`api_key`: la llave o una función que la lee al primer uso (p. ej. de Secrets Manager)."""
        if not re.match(r"https?://", base):
            raise ValueError("FACTURACION_URL debe ser una URL http(s)")
        self._base = base.rstrip("/")
        self._api_key = api_key
        self._cabecera = cabecera or "Authorization"
        self._prefijo = "Bearer " if prefijo is None else prefijo
        self._rutas = {**RUTAS_POR_DEFECTO, **{k: v for k, v in (rutas or {}).items() if v}}
        self._transporte = transporte

    def _url(self, plantilla: str, variables: dict[str, str] | None = None) -> str:
        variables = variables or {}
        ruta = re.sub(r"\{(\w+)\}", lambda m: quote(variables.get(m.group(1), ""), safe="!~*'()"), plantilla)
        return self._base + (ruta if ruta.startswith("/") else "/" + ruta)

    def _encabezados(self, extra: dict[str, str]) -> dict[str, str]:
        llave = self._api_key if isinstance(self._api_key, str) else self._api_key()
        if not llave:
            raise ErrorFacturacion(401, "FACTURACION_API_KEY no configurada")
        return {self._cabecera: self._prefijo + llave, "Accept": "application/json", **extra}

    def _pedir(self, metodo: str, url: str, cuerpo: Any = None,
               extra: dict[str, str] | None = None) -> tuple[dict[str, str], bytes]:
        extra = extra or {}
        enc = self._encabezados(extra if cuerpo is None else {"Content-Type": "application/json", **extra})
        datos = None if cuerpo is None else json.dumps(cuerpo, ensure_ascii=False, separators=(",", ":")).encode()
        try:
            status, enc_resp, texto = self._transporte(metodo, url, enc, datos)
        except Exception as e:  # noqa: BLE001 — red, DNS o timeout: reintentable
            raise ErrorFacturacion(0, f"Proveedor de facturación sin respuesta: {e}") from e
        if not 200 <= status < 300:
            detalle = ""
            try:
                j = json.loads(texto)
                if isinstance(j, dict):
                    v = next((j[k] for k in ("error", "mensaje", "message") if j.get(k) is not None), "")
                    detalle = str(v)
            except ValueError:
                pass  # cuerpo no JSON
            raise ErrorFacturacion(status, f"Proveedor de facturación HTTP {status}{': ' + detalle if detalle else ''}")
        return enc_resp, texto

    def _factura(self, texto: bytes) -> Factura:
        # Como `res.json()` del TS: un cuerpo que no es JSON es un error sin status (no reintentable; 422 en rutas).
        f = json.loads(texto)
        if not isinstance(f, dict) or not isinstance(f.get("id"), str) or not f.get("estado"):
            raise ErrorFacturacion(502, "Respuesta del proveedor fuera del contrato (falta id o estado)")
        return {**f, "proveedor": "http", "metadatos": f.get("metadatos") if f.get("metadatos") is not None else {}}

    def emitir(self, s: SolicitudFactura) -> Factura:
        # Idempotency-Key: si el proveedor la respeta, un reintento nunca timbra dos veces.
        _, texto = self._pedir("POST", self._url(self._rutas["emitir"]), s, {"Idempotency-Key": s["llave"]})
        return self._factura(texto)

    def consultar(self, id_: str) -> Factura:
        return self._factura(self._pedir("GET", self._url(self._rutas["consultar"], {"id": id_}))[1])

    def cancelar(self, id_: str, c: dict[str, Any]) -> Factura:
        validar_cancelacion(c)
        return self._factura(self._pedir("POST", self._url(self._rutas["cancelar"], {"id": id_}), c)[1])

    def archivo(self, f: Factura, formato: str) -> dict[str, Any]:
        enc, cuerpo = self._pedir("GET", self._url(self._rutas["archivo"], {"id": f["id"], "formato": formato}))
        tipo = next((v for k, v in enc.items() if k.lower() == "content-type"), None)
        return {"tipo": tipo or ("application/pdf" if formato == "pdf" else "application/xml"), "cuerpo": cuerpo}
