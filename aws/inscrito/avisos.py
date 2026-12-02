"""Avisos push con ntfy (https://ntfy.sh). Port de `src/ntfy.ts`.

Publica con un POST a `<base>/<tema>`. Título, etiquetas y liga van en query params (admiten UTF-8; los
encabezados HTTP no). El mensaje va en el cuerpo. Quien quiera recibir el aviso solo se suscribe al tema en
la app de ntfy.

En AWS el tema y la base salen de variables de entorno de la Lambda (`NTFY_TEMA`, `NTFY_BASE`; el stack las
toma del contexto de CDK) y el token opcional (`NTFY_TOKEN`, temas privados) del secreto `inscrito/pey`.
Un aviso que falla nunca truena: regresa status 0 y el error. Las pruebas pasan un transporte falso: sin red.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any, Callable, TypedDict
from urllib.parse import quote, quote_plus

NTFY_BASE = "https://ntfy.sh"
# Lo que `encodeURIComponent` deja sin escapar (además de letras, dígitos y `-_.`).
SIN_ESCAPAR_URI = "!~*'()"


class AvisoNtfy(TypedDict, total=False):
    titulo: str
    mensaje: str
    etiquetas: list[str]  # emojis de ntfy, p. ej. "white_check_mark"
    liga: str  # se abre al tocar la notificación
    prioridad: int  # 1 a 5


# (método, url, encabezados, cuerpo, timeout s) → (status, cuerpo). Las pruebas pasan uno falso.
Transporte = Callable[[str, str, dict[str, str], bytes, float], tuple[int, bytes]]


def transporte_urllib(metodo: str, url: str, encabezados: dict[str, str], cuerpo: bytes,
                      timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=encabezados)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (base de ntfy configurada)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _parametro(v: str) -> str:
    """Como `URLSearchParams`: espacio → «+» y solo `*-._` sin escapar."""
    return quote_plus(v, safe="*").replace("~", "%7E")


def url_publicacion(base: str, tema: str, aviso: AvisoNtfy) -> str:
    raiz = base[:-1] if base.endswith("/") else base
    params = [("title", aviso["titulo"]), ("tags", ",".join(aviso["etiquetas"]))]
    if aviso.get("liga"):
        params.append(("click", aviso["liga"]))
    if aviso.get("prioridad"):
        params.append(("priority", str(aviso["prioridad"])))
    consulta = "&".join(f"{k}={_parametro(v)}" for k, v in params)
    return f"{raiz}/{quote(tema, safe=SIN_ESCAPAR_URI)}?{consulta}"


def publicar_ntfy(tema: str, aviso: AvisoNtfy, base: str | None = None, token: str | None = None,
                  transporte: Transporte = transporte_urllib, timeout: float = 4) -> dict[str, Any]:
    """`{"tema", "status", "id"?, "error"?}`. Nunca lanza."""
    enc = {"Content-Type": "text/plain; charset=utf-8"}
    if token:
        # Temas privados (producción): token de acceso de ntfy, en el secreto de la Lambda.
        enc["Authorization"] = f"Bearer {token}"
    try:
        status, crudo = transporte("POST", url_publicacion(base or NTFY_BASE, tema, aviso), enc,
                                   aviso["mensaje"].encode(), timeout)
    except Exception as e:  # noqa: BLE001 — sin red, DNS o timeout: el aviso no frena el cobro
        return {"tema": tema, "status": 0, "error": str(e)}
    texto = crudo.decode(errors="replace")
    r: dict[str, Any] = {"tema": tema, "status": status}
    try:
        j = json.loads(texto)
        if isinstance(j, dict) and j.get("id") is not None:
            r["id"] = j["id"]
    except ValueError:
        pass  # ntfy responde JSON; si no, solo guardamos el status
    if not 200 <= status < 300:
        r["error"] = texto[:200]
    return r


def config_ntfy(env: Mapping[str, Any]) -> dict[str, Any] | None:
    """Tema, base y token desde el entorno. None si no hay tema (no se avisa)."""
    tema = env.get("NTFY_TEMA")
    if not tema:
        return None
    return {"tema": tema, "base": env.get("NTFY_BASE") or NTFY_BASE, "token": env.get("NTFY_TOKEN") or None}
