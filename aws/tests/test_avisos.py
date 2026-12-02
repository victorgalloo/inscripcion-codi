"""Avisos por ntfy (avisos.py). Paridad con test/ntfy.test.ts: sin red, con un transporte falso."""

import unittest
from urllib.parse import parse_qs, urlsplit

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito.avisos import config_ntfy, publicar_ntfy, url_publicacion

AVISO = {
    "titulo": "Colegio · Familia Demo inscrita y pagada",
    "mensaje": "$4,850.00 por CoDi push",
    "etiquetas": ["white_check_mark", "school"],
    "liga": "https://ejemplo.invalid/?escuela=demo-x",
    "prioridad": 4,
}


class PruebasAvisos(unittest.TestCase):
    def test_arma_la_url_de_publicacion_con_titulo_utf8_en_query_params(self):
        u = urlsplit(url_publicacion("https://ntfy.sh", "tema-demo", AVISO))
        self.assertEqual(f"{u.scheme}://{u.netloc}{u.path}", "https://ntfy.sh/tema-demo")
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.assertEqual(q["title"], AVISO["titulo"])
        self.assertEqual(q["tags"], "white_check_mark,school")
        self.assertEqual(q["click"], AVISO["liga"])
        self.assertEqual(q["priority"], "4")

    def test_publica_con_post_y_token_opcional(self):
        visto = {}

        def transporte(metodo, url, enc, cuerpo, timeout):
            visto.update(metodo=metodo, enc=enc, cuerpo=cuerpo, timeout=timeout)
            return 200, b'{"id":"abc"}'

        r = publicar_ntfy("tema-demo", AVISO, token="tk_prueba", transporte=transporte)
        self.assertEqual(visto["metodo"], "POST")
        self.assertEqual(visto["cuerpo"].decode(), AVISO["mensaje"])
        self.assertEqual(visto["enc"]["Authorization"], "Bearer tk_prueba")
        self.assertEqual(visto["timeout"], 4)
        self.assertEqual(r, {"tema": "tema-demo", "status": 200, "id": "abc"})

    def test_si_ntfy_falla_no_truena_regresa_status_0_y_el_error(self):
        def sin_red(*_):
            raise OSError("sin red")

        r = publicar_ntfy("t", AVISO, transporte=sin_red)
        self.assertEqual(r["status"], 0)
        self.assertEqual(r["error"], "sin red")
        # Además (AWS): el tema y la base salen de variables de entorno; sin tema no se avisa.
        self.assertIsNone(config_ntfy({}))
        self.assertEqual(config_ntfy({"NTFY_TEMA": "t"}), {"tema": "t", "base": "https://ntfy.sh", "token": None})


if __name__ == "__main__":
    unittest.main()
