"""El plugin es separable (Reglas §15.4 y §15.8): si gana el bounty se cede a pey, así que nada de
`wordpress/` puede importar ni cargar código de Inscrito (`aws/inscrito/`). Esta prueba falla si pasa."""

import ast
import os
import re
import unittest

WORDPRESS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RUTA_INSCRITO = re.compile(r"(^|[/\\])aws[/\\]inscrito|(\.\.[/\\]){2}aws\b")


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
    def test_wordpress_no_importa_inscrito(self):
        archivos = list(archivos_py(WORDPRESS))
        self.assertTrue(any(a.endswith(os.path.join("cobros", "app.py")) for a in archivos))
        for ruta in archivos:
            arbol = ast.parse(open(ruta, encoding="utf-8").read(), ruta)
            self.assertNotIn("inscrito", set(importados(arbol)), f"{ruta} importa inscrito")
            excluir = docstrings(arbol)
            for n in ast.walk(arbol):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in excluir:
                    self.assertIsNone(RUTA_INSCRITO.search(n.value), f"{ruta} apunta a aws/inscrito: {n.value!r}")


if __name__ == "__main__":
    unittest.main()
