"""Inscrito no depende del plugin de WordPress (Reglas §15.4 y §15.8): `wordpress/` es el entregable del bounty
y se cede aparte, así que nada de `aws/` puede importar ni cargar código de esa carpeta."""

import ast
import os
import re
import unittest

AWS = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
WORDPRESS_AWS = os.path.join(AWS, "..", "wordpress", "aws")
RUTA_WORDPRESS = re.compile(r"(^|[/\\])wordpress([/\\]|$)")


def archivos_py(raiz):
    for carpeta, subcarpetas, archivos in os.walk(raiz):
        subcarpetas[:] = [d for d in subcarpetas if d not in ("__pycache__", "cdk.out", ".venv", "node_modules")]
        yield from (os.path.join(carpeta, a) for a in archivos if a.endswith(".py"))


def docstrings(arbol):
    ids = set()
    for n in ast.walk(arbol):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            p = n.body[0]
            if isinstance(p, ast.Expr) and isinstance(p.value, ast.Constant) and isinstance(p.value.value, str):
                ids.add(id(p.value))
    return ids


def importados(arbol):
    for n in ast.walk(arbol):
        if isinstance(n, ast.Import):
            yield from (a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            yield n.module.split(".")[0]


class PruebasSeparable(unittest.TestCase):
    def test_aws_no_importa_nada_de_wordpress(self):
        # Paquetes de wordpress/aws (cobros/…): ninguno puede aparecer en un import de aws/.
        del_plugin = {"wordpress"} | ({d for d in os.listdir(WORDPRESS_AWS)
                                       if os.path.isfile(os.path.join(WORDPRESS_AWS, d, "__init__.py"))}
                                      if os.path.isdir(WORDPRESS_AWS) else set())
        self.assertIn("cobros", del_plugin)
        for ruta in archivos_py(AWS):
            if os.path.samefile(ruta, __file__):
                continue  # esta prueba nombra la carpeta a propósito
            arbol = ast.parse(open(ruta, encoding="utf-8").read(), ruta)
            self.assertFalse(del_plugin & set(importados(arbol)), f"{ruta} importa código de wordpress/")
            excluir = docstrings(arbol)
            for n in ast.walk(arbol):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in excluir:
                    self.assertIsNone(RUTA_WORDPRESS.search(n.value), f"{ruta} apunta a wordpress/: {n.value!r}")

    def test_el_plugin_ya_no_vive_en_inscrito(self):
        self.assertFalse(os.path.exists(os.path.join(AWS, "inscrito", "plugin.py")))


if __name__ == "__main__":
    unittest.main()
