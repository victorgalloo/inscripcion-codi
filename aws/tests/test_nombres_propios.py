"""Hito 7 · nombres propios: la CloudFront Function «HostPublico» usa x-forwarded-host (lo pone el Worker de
cloudflare/dominio/) solo si es uno de los `dominios` de cdk.json, y `/equipo` se sirve desde equipo.html.
Las Functions corren con Node (CloudFront usa JavaScript 2.0); sin aws-cdk-lib o sin Node, se saltan con aviso."""

import json
import os
import shutil
import subprocess
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path

INFRA = os.path.join(os.path.dirname(__file__), "..", "infra")
FRENTE, PANEL = "hackathoncodi.superleads.mx", "hackathoncodibackend.superleads.mx"
CLOUDFRONT = "d3fv9aox1k7lu1.cloudfront.net"


def stack():
    sys.path.insert(0, INFRA)
    try:
        import stack as s  # noqa: PLC0415
    except ImportError as e:  # pragma: no cover
        raise unittest.SkipTest(f"AVISO: sin aws-cdk-lib no se lee la función ({e}); corre aws/check.sh") from e
    return s


def dominios_de_cdk_json():
    with open(os.path.join(INFRA, "cdk.json")) as f:
        return json.load(f)["context"]["dominios"]


def correr(codigo, headers, uri="/api/config"):
    node = shutil.which("node")
    if not node:  # pragma: no cover
        raise unittest.SkipTest("AVISO: sin Node no se corre la CloudFront Function")
    js = f"{codigo}\nconsole.log(JSON.stringify(handler({{request: {{uri: {json.dumps(uri)}, headers: {json.dumps(headers)}}}}})));"
    return json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout)


class PruebasHostPublico(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = stack()
        cls.s = s
        cls.codigo = s.funcion_host(s.dominios_de_contexto(dominios_de_cdk_json()))

    def publico(self, reenviado=None):
        h = {"host": {"value": CLOUDFRONT}}
        if reenviado is not None:
            h["x-forwarded-host"] = {"value": reenviado}
        return correr(self.codigo, h)["headers"]["x-host-publico"]["value"]

    def test_los_dos_nombres_estan_escritos_en_cdk_json(self):
        self.assertEqual(dominios_de_cdk_json(), [FRENTE, PANEL])

    def test_valor_en_la_lista(self):
        self.assertEqual(self.publico(FRENTE), FRENTE)
        self.assertEqual(self.publico(PANEL), PANEL)

    def test_valor_fuera_de_la_lista_se_ignora(self):
        for otro in ("atacante.invalid", "superleads.mx", f"x.{FRENTE}", f"{FRENTE}.atacante.invalid", ""):
            self.assertEqual(self.publico(otro), CLOUDFRONT, otro)

    def test_sin_el_encabezado_queda_el_host_de_cloudfront(self):
        self.assertEqual(self.publico(), CLOUDFRONT)

    def test_mayusculas_y_puerto(self):
        self.assertEqual(self.publico("HackathonCoDi.SuperLeads.MX"), FRENTE)
        self.assertEqual(self.publico(f"{PANEL}:443"), PANEL)
        self.assertEqual(self.publico(f" {FRENTE}:8443 , otro.invalid"), FRENTE)

    def test_sin_dominios_en_el_contexto_es_como_antes(self):
        codigo = self.s.funcion_host(self.s.dominios_de_contexto(None))
        h = {"host": {"value": CLOUDFRONT}, "x-forwarded-host": {"value": FRENTE}}
        self.assertEqual(correr(codigo, h)["headers"]["x-host-publico"]["value"], CLOUDFRONT)

    def test_contexto_por_linea_de_comandos_y_nombres_invalidos(self):
        self.assertEqual(self.s.dominios_de_contexto(f" {FRENTE.upper()} ,{PANEL},{FRENTE}"), [FRENTE, PANEL])
        for malo in ("no es dominio", "x';alert(1);'", ["ok.mx", "mal_dominio.mx"], 5):
            with self.assertRaises(ValueError):
                self.s.dominios_de_contexto(malo)


class PruebasPlantilla(unittest.TestCase):
    def test_la_function_de_la_plantilla_lleva_la_lista_de_cdk_json(self):
        stack()
        import test_stack  # noqa: PLC0415

        if test_stack.cdk is None:  # pragma: no cover
            raise unittest.SkipTest("AVISO: sin aws-cdk-lib no hay synth")
        funciones = test_stack.plantilla().find_resources("AWS::CloudFront::Function")
        codigos = [r["Properties"]["FunctionCode"] for r in funciones.values()]
        host = next(c for c in codigos if "x-host-publico" in c)
        self.assertIn(json.dumps([FRENTE, PANEL]), host)
        self.assertIn('"/equipo"', next(c for c in codigos if "paginas" in c))


class PruebasPaginas(unittest.TestCase):
    def test_equipo_y_privacidad_sin_html(self):
        codigo = stack().FUNCION_PAGINAS
        for uri, esperado in (("/equipo", "/equipo.html"), ("/equipo/", "/equipo.html"),
                              ("/privacidad", "/privacidad.html"), ("/equipo.js", "/equipo.js"), ("/", "/")):
            self.assertEqual(correr(codigo, {}, uri)["uri"], esperado, uri)


if __name__ == "__main__":
    unittest.main()
