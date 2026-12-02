"""Ayudas comunes de las pruebas: sin red ni AWS (pey falso, DynamoDB en memoria)."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class PeyFalso:
    """Transporte falso para PagosCoDiPey: responde `respuesta` con `status` y guarda las llamadas."""

    def __init__(self, respuesta=None, status=200):
        self.respuesta, self.status, self.llamadas = respuesta, status, []

    def __call__(self, metodo, url, enc, cuerpo):
        self.llamadas.append({"metodo": metodo, "url": url, "enc": enc, "cuerpo": json.loads(cuerpo) if cuerpo else None})
        return self.status, json.dumps(self.respuesta).encode()

    @property
    def urls(self):
        return [f"{l['metodo']} {l['url']}" for l in self.llamadas]
