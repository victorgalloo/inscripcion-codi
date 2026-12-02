"""El QR que dibuja la Lambda debe ser idéntico al del Worker (biblioteca qrcode-generator, src/qr.ts)."""

import hashlib
import json
import os
import random
import shutil
import string
import subprocess
import unittest

from _base import sys  # noqa: F401
from inscrito.qr import matriz_qr, qr_svg

RAIZ = os.path.join(os.path.dirname(__file__), "..", "..")
# Huellas SHA-256 del SVG que produce qrcode-generator 2.0.4 en Node (src/qr.ts), grabadas una vez.
GRABADOS = {
    '{"TYP":1,"v":"01","ic":0,"IDC":"DEMOabc123","DEMO":"CoDi simulado - no pagar"}':
        (37, "7538f46ccff3ed8702e53ddeb84474433c925b8dbaabcc27e5f5bb658b5fffe7"),
    "x" * 400: (77, "ba6a05d02c13f10439f0213ff47645c3bce67a01ae61318693fdd3a35ebc4603"),
}

NODE = """
import qrcode from "qrcode-generator";
const textos = JSON.parse(process.argv[1]);
console.log(JSON.stringify(textos.map((t) => { const q = qrcode(0, "M"); q.addData(t, "Byte"); q.make();
  return q.createSvgTag({ cellSize: 4, margin: 2, scalable: true }); })));
"""


class PruebasQr(unittest.TestCase):
    def test_igual_a_las_huellas_grabadas_del_worker(self):
        for texto, (modulos, huella) in GRABADOS.items():
            self.assertEqual(len(matriz_qr(texto)), modulos)
            self.assertEqual(hashlib.sha256(qr_svg(texto).encode()).hexdigest(), huella)

    @unittest.skipUnless(shutil.which("node") and os.path.isdir(os.path.join(RAIZ, "node_modules", "qrcode-generator")),
                         "sin Node o sin node_modules: solo se comparan las huellas grabadas")
    def test_igual_a_qrcode_generator_en_vivo(self):
        azar = random.Random(7)
        textos = ["".join(azar.choice(string.printable[:94]) for _ in range(n)) for n in (1, 25, 90, 180, 350, 700, 1500)]
        salida = subprocess.check_output(["node", "--input-type=module", "-e", NODE, json.dumps(textos)], cwd=RAIZ)
        self.assertEqual(json.loads(salida), [qr_svg(t) for t in textos])


if __name__ == "__main__":
    unittest.main()
