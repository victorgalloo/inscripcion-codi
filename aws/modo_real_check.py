#!/usr/bin/env python3
"""Lista de verificación del modo real de la demo de Inscrito (ver aws/modo_real.md). SOLO LECTURA: no crea cobros.

    python3 aws/modo_real_check.py https://<id>.cloudfront.net

Lee `GET /api/config` y prueba que las rutas que simulan el banco estén apagadas:

  1. ¿Modo real? (`proveedor` = pey)
  2. ¿Con qué monto de prueba? (`cuota.montoMXN`, entre $0.01 y $1.00)
  3. ¿A quién? (`escuela.razonSocial`: el titular real de la CLABE, no el texto genérico)
  4. ¿Hay celular de prueba? (`pushReal`: si no, solo QR; es informativo, no falla)
  5. ¿Webhook configurado? (`webhookConfigurado`)
  6. ¿`/api/demo/aceptar` y `/api/demo/vencer` apagados? (deben responder 403). Se mandan con `leadId` vacío: en
     modo simulado responden 404 sin tocar nada, y en modo real 403 antes de leer el cuerpo.

Sale con 0 si todo está listo para el modo real y con 1 si no. Solo biblioteca estándar.
"""

from __future__ import annotations

import json
import math
import sys
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urlsplit

# (método, url, encabezados, cuerpo) → (status, cuerpo). Las pruebas pasan uno falso.
Transporte = Callable[[str, str, dict[str, str], "bytes | None"], tuple[int, bytes]]

# El que pone inscrito/modo.py cuando falta -c beneficiario (test_modo_real lo compara).
BENEFICIARIO_GENERICO = "Titular de la CLABE ligada a la API key de pey"
MONTO_PRUEBA_MAX = 1.0
APAGADAS = ("/api/demo/aceptar", "/api/demo/vencer")


def transporte_urllib(metodo: str, url: str, encabezados: dict[str, str], cuerpo: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=encabezados)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 (la URL la da quien corre la lista)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _pesos(n: float) -> str:
    return f"${n:,.2f} MXN"


def revisar(base: str, transporte: Transporte = transporte_urllib) -> tuple[bool, list[tuple[str, str]]]:
    """(listo, renglones). Cada renglón es («✓» | «✕» | «·», texto); «·» es informativo."""
    u = urlsplit(base)
    if u.scheme not in ("https", "http") or not u.netloc:
        return False, [("✕", f"URL inválida: {base!r} (usa https://<id>.cloudfront.net)")]
    base = base.rstrip("/")
    enc = {"Accept": "application/json", "User-Agent": "inscrito-modo-real-check"}
    r: list[tuple[str, str]] = []

    try:
        status, cuerpo = transporte("GET", base + "/api/config", enc, None)
        config = json.loads(cuerpo) if status == 200 else None
    except (OSError, ValueError) as e:
        return False, [("✕", f"/api/config no responde: {e}")]
    if not isinstance(config, dict):
        return False, [("✕", f"/api/config respondió {status} sin JSON")]

    real = config.get("proveedor") == "pey"
    r.append(("✓", "Modo real (proveedor pey): los cobros son de verdad") if real else
             ("✕", f"Modo simulado (proveedor {config.get('proveedor')!r}): no es un cobro real"))

    cuota = config.get("cuota") if isinstance(config.get("cuota"), dict) else {}
    monto = cuota.get("montoMXN")
    es_numero = isinstance(monto, (int, float)) and not isinstance(monto, bool) and math.isfinite(monto)
    if es_numero and 0 < monto <= MONTO_PRUEBA_MAX:
        r.append(("✓", f"Monto de prueba: {_pesos(monto)} · concepto «{cuota.get('concepto')}»"))
    else:
        r.append(("✕", f"Monto: {_pesos(monto) if es_numero else repr(monto)}; el de prueba va de $0.01 a "
                       f"{_pesos(MONTO_PRUEBA_MAX)} (-c montoPrueba=0.01)"))

    escuela = config.get("escuela") if isinstance(config.get("escuela"), dict) else {}
    quien = str(escuela.get("razonSocial") or "").strip()
    if real and quien and quien != BENEFICIARIO_GENERICO:
        r.append(("✓", f"Cobra: {quien}"))
    elif real:
        r.append(("✕", f"Cobra: {quien or '(vacío)'}; falta el titular real de la CLABE (-c beneficiario=…)"))
    else:
        r.append(("✕", f"Cobra: {quien or '(vacío)'} (el de la demo simulada)"))

    if config.get("pushReal") and real:
        r.append(("·", "Hay celular de prueba: el push real solo va a ese celular; los visitantes pagan con QR"))
    elif real:
        r.append(("·", "Sin celular de prueba: solo QR (nadie recibe una solicitud en su banco)"))

    r.append(("✓", "Webhook configurado") if config.get("webhookConfigurado") else
             ("✕", "Webhook sin configurar (webhookSecret de pey en inscrito/pey)"))

    for ruta in APAGADAS:
        try:
            s, _ = transporte("POST", base + ruta, {**enc, "Content-Type": "application/json"},
                              json.dumps({"leadId": ""}).encode())
        except OSError as e:
            r.append(("✕", f"{ruta} no responde: {e}"))
            continue
        r.append(("✓", f"{ruta} apagado (403)") if s == 403 else ("✕", f"{ruta} responde {s}: sigue encendido"))

    return all(marca != "✕" for marca, _ in r), r


def main(argv: list[str], transporte: Transporte = transporte_urllib, salida: Any = sys.stdout) -> int:
    if len(argv) != 1:
        print("Uso: python3 aws/modo_real_check.py https://<id>.cloudfront.net", file=salida)
        return 2
    listo, renglones = revisar(argv[0], transporte)
    for marca, texto in renglones:
        print(f"{marca} {texto}", file=salida)
    print("LISTO para el modo real" if listo else "NO está listo para el modo real", file=salida)
    return 0 if listo else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
