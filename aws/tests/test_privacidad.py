"""Aviso de privacidad propio y completo (Reglas §16.3, LFPDPPP): página pública /privacidad, estática en public/,
servida igual que el resto de la página (S3 + CloudFront en AWS; assets en Cloudflare) y enlazada desde el pie de la
portada y desde el mensaje previo al cobro.

`GET /privacidad` se prueba de punta a punta sin AWS: la CloudFront Function del stack (corrida con Node) resuelve la
ruta y un servidor HTTP local sirve public/ como lo haría S3."""

import http.server
import json
import os
import shutil
import subprocess
import threading
import unittest
import urllib.request
from functools import partial

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito.demo import ESCUELA_DEMO
from inscrito.mensajes import mensaje_antes_del_cobro

PUBLICO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "public"))
INFRA = os.path.join(os.path.dirname(__file__), "..", "infra")


def leer(nombre):
    with open(os.path.join(PUBLICO, nombre), encoding="utf-8") as f:
        return f.read()


def funcion_paginas():
    """El código de la CloudFront Function de la ruta por omisión (necesita aws-cdk-lib: lo importa stack.py)."""
    sys.path.insert(0, INFRA)
    try:
        import stack  # noqa: PLC0415
    except ImportError as e:  # pragma: no cover
        raise unittest.SkipTest(f"AVISO: sin aws-cdk-lib no se lee la función ({e}); corre aws/check.sh") from e
    return stack.FUNCION_PAGINAS


def correr_funcion(codigo, uri):
    """Corre la CloudFront Function con Node (CloudFront usa JavaScript 2.0) y devuelve la uri que pide a S3."""
    node = shutil.which("node")
    if not node:  # pragma: no cover
        raise unittest.SkipTest("AVISO: sin Node no se corre la CloudFront Function")
    js = f"{codigo}\nconsole.log(handler({{request: {{uri: {json.dumps(uri)}, headers: {{}}}}}}).uri);"
    return subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout.strip()


class Silencioso(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


class PruebasPrivacidad(unittest.TestCase):
    def test_get_privacidad_responde_200_y_contiene_derechos(self):
        codigo = funcion_paginas()
        self.assertEqual(correr_funcion(codigo, "/privacidad"), "/privacidad.html")
        self.assertEqual(correr_funcion(codigo, "/privacidad/"), "/privacidad.html")
        self.assertEqual(correr_funcion(codigo, "/app.js"), "/app.js")  # lo demás no cambia
        servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Silencioso, directory=PUBLICO))
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{servidor.server_address[1]}{correr_funcion(codigo, '/privacidad')}"
            with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 — servidor local de la prueba
                self.assertEqual(r.status, 200)
                self.assertTrue(r.headers["Content-Type"].startswith("text/html"))
                self.assertIn("derechos", r.read().decode())
        finally:
            servidor.shutdown()
            servidor.server_close()

    def test_el_aviso_trae_todo_lo_que_pide_la_ley(self):
        p = leer("privacidad.html")
        for esperado in (
            "Victor Jiménez Gallo", "León, Guanajuato", "victor@superleads.mx",  # responsable y contacto
            "el responsable de tus datos será ese colegio", "Inscrito será su",  # en operación real: encargado
            "Nombre del padre, madre o tutor", "celular", "Nombre y grado del alumno", "Monto y concepto",
            "datos fiscales", "No guardamos datos bancarios ni contraseñas", "app de tu banco",
            "conciliar el pago", "Recordarte", "factura", "Atenderte", "fines publicitarios",
            "pey", "solo tu celular, el monto y el concepto", "Proveedor de timbrado",
            "acceso", "rectificación", "cancelación", "oposición", "ARCO", "derechos",
            "ya no quiero el cobro por CoDi", "solo datos ficticios", "Última actualización",
        ):
            self.assertIn(esperado, p)

    def test_no_suena_a_producto_oficial_ni_nombra_proveedor_de_facturacion(self):
        p = leer("privacidad.html").lower()
        for prohibido in ("oficial de pey", "respaldado por", "avalado", "aliado", "certificado por",
                          "facturama", "facturapi", "sw sapien", "finkok"):
            self.assertNotIn(prohibido, p)
        self.assertIn("no es un producto de pey", p)

    def test_portada_y_chat_enlazan_el_aviso(self):
        portada = leer("index.html")
        pie = portada[portada.index("<footer>"):portada.index("</footer>")]
        self.assertIn('href="/privacidad"', pie)
        self.assertIn('href="/privacidad"', leer("app.js"))  # junto al aviso corto, antes del cobro

    def test_el_mensaje_previo_al_cobro_liga_al_aviso(self):
        cobro = {"medio": "push", "montoMXN": 4850, "concepto": "Inscripcion 2027-28 1o primaria",
                 "referencia": "1234567", "expiraEn": 1_800_000_000, "celular": "•• •••• ••42"}
        m = mensaje_antes_del_cobro(cobro, ESCUELA_DEMO["razonSocial"], origen="https://demo.example")
        self.assertTrue(m.endswith("Aviso de privacidad y tus derechos: https://demo.example/privacidad"))
        self.assertIn("/privacidad", mensaje_antes_del_cobro({**cobro, "medio": "qr"}, ESCUELA_DEMO["razonSocial"]))


if __name__ == "__main__":
    unittest.main()
