#!/usr/bin/env python3
"""Alta de un sitio WordPress (un colegio) en el backend «Paga con CoDi», ya desplegado.

    python3 alta_sitio.py <sitio> --aviso-url https://colegio.example/wp-json/paga-con-codi/v1/aviso \
        --tabla <salida Tabla del stack> [--nombre "Colegio Ejemplo"]           # muestra el plan, no crea nada
    python3 alta_sitio.py … --aplicar                                           # crea el secreto y el sitio

Con `--aplicar` (necesita boto3 y una sesión de AWS de la cuenta del stack):
  1. genera la llave del sitio y el secreto del aviso (aleatorios, aquí mismo);
  2. pregunta sin mostrarlas las llaves de pey DEL COLEGIO (cada colegio es titular de su cuenta de pey);
  3. crea el secreto `paga-con-codi/<sitio>` en Secrets Manager y el item `sitio#<sitio>` en la tabla, con
     solo el SHA-256 de la llave del sitio;
  4. imprime UNA vez la llave del sitio y el secreto del aviso, para pegarlos en Ajustes → Paga con CoDi.

Vive en infra/ para que no entre al paquete de la Lambda. No importa nada de Inscrito.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import re
import secrets
import sys
from typing import Any, Callable
from urllib.parse import urlsplit

SITIO_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])?")
LLAVES_PEY = ("peyApiKey", "peyWebhookSecret", "bankAccountId")


def validar(sitio: str, aviso_url: str) -> None:
    if not SITIO_RE.fullmatch(sitio):
        raise ValueError("El sitio va en minúsculas, números y guiones (3 a 40)")
    u = urlsplit(aviso_url)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.fragment:
        raise ValueError("La URL del aviso debe ser https, sin usuario ni fragmento")


def armar_alta(sitio: str, aviso_url: str, nombre: str = "",
               azar: Callable[[int], bytes] = secrets.token_bytes) -> dict[str, Any]:
    """Lo que se crea para un sitio: llave del sitio, secreto del aviso, el secreto y el item de la tabla."""
    validar(sitio, aviso_url)
    llave = base64.urlsafe_b64encode(azar(32)).decode().rstrip("=")
    aviso = "whsec_" + base64.b64encode(azar(32)).decode()
    return {
        "llaveSitio": llave,
        "secretoAviso": aviso,
        "nombreSecreto": f"paga-con-codi/{sitio}",
        "secreto": {**{k: "" for k in LLAVES_PEY}, "avisoSecreto": aviso},
        "item": {"pk": f"sitio#{sitio}", "llaveSha256": hashlib.sha256(llave.encode()).hexdigest(),
                 "avisoUrl": aviso_url, **({"nombre": nombre} if nombre else {})},
        "webhookPey": f"/webhooks/pey/{sitio}",
    }


def aplicar(alta: dict[str, Any], tabla: str, preguntar: Callable[[str], str] = getpass.getpass) -> str:  # pragma: no cover
    import boto3  # noqa: PLC0415 — solo al aplicar

    secreto = dict(alta["secreto"])
    for k in LLAVES_PEY:
        secreto[k] = preguntar(f"{k} del colegio (Enter = vacío; se llena después): ").strip()
    arn = boto3.client("secretsmanager").create_secret(
        Name=alta["nombreSecreto"], SecretString=json.dumps(secreto),
        Description="Llaves de pey del colegio y secreto del aviso al sitio (plugin Paga con CoDi)")["ARN"]
    boto3.resource("dynamodb").Table(tabla).put_item(
        Item={**alta["item"], "secretoArn": arn}, ConditionExpression="attribute_not_exists(pk)")
    return arn


def main(argv: list[str]) -> int:  # pragma: no cover
    p = argparse.ArgumentParser(description="Alta de un sitio en el backend Paga con CoDi")
    p.add_argument("sitio")
    p.add_argument("--aviso-url", required=True)
    p.add_argument("--tabla", required=True, help="salida «Tabla» del stack PagaConCodi")
    p.add_argument("--nombre", default="")
    p.add_argument("--aplicar", action="store_true", help="crea el secreto y el item (sin esto, solo muestra el plan)")
    a = p.parse_args(argv)
    alta = armar_alta(a.sitio, a.aviso_url, a.nombre)
    if not a.aplicar:
        print(f"Plan para «{a.sitio}» (no se creó nada; agrega --aplicar):")
        print(f"  secreto {alta['nombreSecreto']}: llaves {', '.join(alta['secreto'])}")
        print(f"  item en {a.tabla}: pk={alta['item']['pk']}, llaveSha256, secretoArn, avisoUrl={a.aviso_url}")
        print(f"  webhook a registrar en pey: <UrlApi>{alta['webhookPey']}")
        return 0
    arn = aplicar(alta, a.tabla)
    print(f"Listo: {arn}")
    print("Pega estos dos en Ajustes → Paga con CoDi (no se vuelven a mostrar):")
    print(f"  Llave del sitio:   {alta['llaveSitio']}")
    print(f"  Secreto del aviso: {alta['secretoAviso']}")
    print(f"Registra en pey (cuenta del colegio) el webhook <UrlApi>{alta['webhookPey']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
