"""Hito 5 B: la demo lista para el modo real (proveedor pey) sin llamar a pey. Transportes falsos, DynamoDB en
memoria; los celulares y montos son ficticios.

- En modo pey, las rutas que simulan el banco o cargan datos de ejemplo responden 403 sin llamar a pey.
- El único celular que recibe una solicitud real es PEY_CELULAR_PRUEBA; un visitante cualquiera solo tiene QR.
- El synth en modo pey exige monto de prueba (hasta $1.00) y beneficiario.
- modo_real_check.py (solo lectura) dice si una URL está lista; public/modo-real.js dice en la página que el cobro
  es de verdad, de cuánto y a quién."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from _base import PeyFalso
from inscrito import api
from inscrito.almacen import TablaMemoria
from inscrito.modo import beneficiario_segun_modo
from inscrito.pagos.pey import PagosCoDiPey
from test_tablero import ESCUELA, Reloj

AWS = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PUBLICO = os.path.join(AWS, "..", "public")
sys.path.insert(0, AWS)
import modo_real_check  # noqa: E402

CELULAR_PRUEBA = "0000000777"  # ficticio
BENEFICIARIO = "Titular Ficticio de Pruebas"
RESPUESTA_PEY = {"transactionId": "01TXPRUEBA", "codiId": "1" * 20, "id": "QRPRUEBA", "qrString": '{"TYP":20}'}

# Rutas que en modo pey deben responder 403 (cuerpo, por si la ruta lo lee antes).
APAGADAS = [
    ("/api/demo/aceptar", {"leadId": "ej-1"}),
    ("/api/demo/aceptar", {"cobroContactoId": "cc-1"}),
    ("/api/demo/vencer", {"leadId": "ej-1"}),
    ("/api/demo/flow", {"flowToken": "x"}),
    ("/api/demo/colegiaturas", {}),
    *((f"/api/demo/colegiatura/{p}", {"colegiaturaId": "col-1", "texto": "sí"})
      for p in ("avanzar", "activar-codi", "consentimiento", "qr", "aceptar")),
    *((f"/api/demo/adopcion/{p}", {"familiaId": "fam-1", "texto": "hola", "resultado": "pagado"})
      for p in ("iniciar", "respuesta", "prueba", "avanzar")),
]


def evento(metodo, ruta, cuerpo=None):
    return {"rawPath": ruta, "requestContext": {"http": {"method": metodo}}, "headers": {"content-type": "application/json"},
            "body": json.dumps({"escuela": ESCUELA, **cuerpo}) if cuerpo is not None else None}


class PruebasModoReal(unittest.TestCase):
    def armar(self, **env):
        self.pey = PeyFalso(RESPUESTA_PEY, status=201)
        self.env = {"PAGOS_PROVEEDOR": "pey", "PEY_MONTO_PRUEBA_MXN": "0.01", "PEY_BENEFICIARIO": BENEFICIARIO,
                    "CODI_WEBHOOK_SECRET": "whsec_c2VjcmV0by1kZS1sYS1kZW1vLXBhcmEtcHJ1ZWJhcyE=", **env}
        self.env = {k: v for k, v in self.env.items() if v is not None}
        self.app = api.App(TablaMemoria(), self.env, ahora_ms=Reloj(),
                           pagos=lambda e: PagosCoDiPey("sk_prueba", transporte=self.pey))

    def llamar(self, metodo, ruta, cuerpo=None):
        r = self.app.manejar(evento(metodo, ruta, cuerpo))
        return r["statusCode"], json.loads(r["body"])

    def test_en_modo_pey_las_rutas_que_simulan_el_banco_responden_403_sin_llamar_a_pey(self):
        self.armar(PEY_CELULAR_PRUEBA=CELULAR_PRUEBA)
        self.llamar("POST", "/api/demo/iniciar", {})
        for ruta, cuerpo in APAGADAS:
            status, r = self.llamar("POST", ruta, cuerpo)
            self.assertEqual(status, 403, (ruta, cuerpo, r))
        self.assertEqual(self.pey.llamadas, [])

    def test_en_modo_pey_iniciar_la_demo_y_leer_el_tablero_no_llaman_a_pey(self):
        self.armar()
        self.assertEqual(self.llamar("POST", "/api/demo/iniciar", {})[0], 200)
        self.assertEqual(self.llamar("GET", "/api/config")[0], 200)
        self.assertEqual(self.pey.llamadas, [])

    def test_push_real_solo_al_celular_de_prueba_con_el_monto_de_prueba(self):
        self.armar(PEY_CELULAR_PRUEBA=CELULAR_PRUEBA)
        self.llamar("POST", "/api/demo/iniciar", {})
        _, lead = self.llamar("POST", "/api/leads", {})
        status, r = self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "medio": "push", "montoConfirmadoMXN": 0.01})
        self.assertEqual(status, 200, r)
        (llamada,) = self.pey.llamadas
        self.assertTrue(llamada["url"].endswith("/codi/pn"))
        self.assertEqual(llamada["cuerpo"]["phoneNumber"], CELULAR_PRUEBA)  # nunca el del lead
        self.assertEqual(llamada["cuerpo"]["amount"], 0.01)
        self.assertEqual(r["beneficiario"], BENEFICIARIO)

    def test_sin_celular_de_prueba_el_push_es_403_y_el_visitante_solo_tiene_qr(self):
        self.armar()
        self.llamar("POST", "/api/demo/iniciar", {})
        _, lead = self.llamar("POST", "/api/leads", {})
        status, _ = self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "medio": "push", "montoConfirmadoMXN": 0.01})
        self.assertEqual(status, 403)
        self.assertEqual(self.pey.llamadas, [])
        status, r = self.llamar("POST", "/api/cobros", {"leadId": lead["id"], "medio": "qr", "montoConfirmadoMXN": 0.01})
        self.assertEqual(status, 200, r)
        self.assertEqual([l["url"].rsplit("/", 2)[-2:] for l in self.pey.llamadas], [["codi", "qr"]])
        self.assertEqual(self.pey.llamadas[0]["cuerpo"]["amount"], 0.01)

    def test_un_agente_con_el_celular_de_un_tercero_nunca_le_manda_push(self):
        for celular_prueba in (CELULAR_PRUEBA, None):
            self.armar(PEY_CELULAR_PRUEBA=celular_prueba)
            status, r = self.llamar("POST", "/api/inscripcion", {"medio": "push", "celular": "5512345678", "familia": "Tercero"})
            self.assertEqual(status, 402, r)
            for l in self.pey.llamadas:
                self.assertNotEqual((l["cuerpo"] or {}).get("phoneNumber"), "5512345678")
                self.assertEqual(l["cuerpo"]["amount"], 0.01)
            if celular_prueba is None:
                self.assertTrue(all(l["url"].endswith("/codi/qr") for l in self.pey.llamadas))

    def test_config_en_modo_pey_dice_monto_de_prueba_beneficiario_y_si_hay_push(self):
        self.armar(PEY_CELULAR_PRUEBA=CELULAR_PRUEBA)
        _, c = self.llamar("GET", "/api/config")
        self.assertEqual((c["proveedor"], c["cuota"]["montoMXN"], c["escuela"]["razonSocial"], c["pushReal"]),
                         ("pey", 0.01, BENEFICIARIO, True))
        self.armar()
        self.assertFalse(self.llamar("GET", "/api/config")[1]["pushReal"])


class PruebasCheck(unittest.TestCase):
    """modo_real_check.py con un transporte falso."""

    def transporte(self, config, aceptar=403, vencer=403):
        llamadas = []

        def t(metodo, url, enc, cuerpo):
            llamadas.append((metodo, url, json.loads(cuerpo) if cuerpo else None))
            if url.endswith("/api/config"):
                return 200, json.dumps(config).encode()
            return {"/api/demo/aceptar": aceptar, "/api/demo/vencer": vencer}[url.split(".net", 1)[1]], b"{}"

        t.llamadas = llamadas
        return t

    def config(self, **cambios):
        return {"proveedor": "pey", "cuota": {"montoMXN": 0.01, "concepto": "Prueba Inscrito (apartado)"},
                "escuela": {"razonSocial": BENEFICIARIO}, "pushReal": True, "webhookConfigurado": True, **cambios}

    def correr(self, t):
        salida = io.StringIO()
        codigo = modo_real_check.main(["https://d0000ficticio.cloudfront.net/"], t, salida)
        return codigo, salida.getvalue()

    def test_listo_en_modo_real(self):
        t = self.transporte(self.config())
        codigo, texto = self.correr(t)
        self.assertEqual(codigo, 0, texto)
        for parte in ("✓ Modo real", "$0.01 MXN", f"Cobra: {BENEFICIARIO}", "celular de prueba",
                      "/api/demo/aceptar apagado (403)", "LISTO"):
            self.assertIn(parte, texto)
        # Solo lectura: un GET y dos POST con leadId vacío (no hay cobro que aceptar ni vencer).
        self.assertEqual([(m, u.rsplit(".net", 1)[1], c) for m, u, c in t.llamadas],
                         [("GET", "/api/config", None), ("POST", "/api/demo/aceptar", {"leadId": ""}),
                          ("POST", "/api/demo/vencer", {"leadId": ""})])

    def test_modo_simulado_no_esta_listo(self):
        codigo, texto = self.correr(self.transporte(
            self.config(proveedor="mock", cuota={"montoMXN": 4850}, escuela={"razonSocial": "Colegio Aurora, S.C. (demo)"}),
            aceptar=404, vencer=404))
        self.assertEqual(codigo, 1)
        for parte in ("✕ Modo simulado", "$4,850.00 MXN", "/api/demo/aceptar responde 404: sigue encendido", "NO está listo"):
            self.assertIn(parte, texto)

    def test_sin_beneficiario_o_sin_webhook_o_aceptar_encendido_no_esta_listo(self):
        self.assertEqual(modo_real_check.BENEFICIARIO_GENERICO, beneficiario_segun_modo({"PAGOS_PROVEEDOR": "pey"}))
        for config, aceptar in ((self.config(escuela={"razonSocial": modo_real_check.BENEFICIARIO_GENERICO}), 403),
                                (self.config(webhookConfigurado=False), 403),
                                (self.config(cuota={"montoMXN": 2}), 403),
                                (self.config(), 200)):
            codigo, texto = self.correr(self.transporte(config, aceptar=aceptar))
            self.assertEqual(codigo, 1, texto)

    def test_sin_celular_de_prueba_dice_solo_qr_y_si_esta_listo(self):
        codigo, texto = self.correr(self.transporte(self.config(pushReal=False)))
        self.assertEqual(codigo, 0, texto)
        self.assertIn("solo QR", texto)

    def test_url_invalida_o_config_caida(self):
        self.assertEqual(modo_real_check.main(["ftp://x"], self.transporte({}), io.StringIO()), 1)

        def caido(*_a):
            raise OSError("sin red (falso)")

        self.assertEqual(modo_real_check.main(["https://x.cloudfront.net"], caido, io.StringIO()), 1)


class PruebasPagina(unittest.TestCase):
    """public/modo-real.js corrido con Node (sin navegador)."""

    def texto(self, config):
        node = shutil.which("node")
        if not node:  # pragma: no cover
            self.skipTest("AVISO: sin Node no se corre public/modo-real.js")
        with tempfile.TemporaryDirectory() as d:
            mod = os.path.join(d, "modo-real.mjs")
            shutil.copy(os.path.join(PUBLICO, "modo-real.js"), mod)
            js = f"import {{ textoModoReal }} from {json.dumps('file://' + mod)}; " \
                 f"console.log(JSON.stringify(textoModoReal({json.dumps(config)})));"
            r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True, check=True)
        return json.loads(r.stdout)

    def test_en_modo_real_dice_que_es_de_verdad_cuanto_y_a_quien(self):
        t = self.texto({"proveedor": "pey", "cuota": {"montoMXN": 0.01}, "escuela": {"razonSocial": BENEFICIARIO},
                        "pushReal": False})
        for parte in ("este cobro es de verdad", "$0.01 MXN", "monto de prueba", f"CLABE de {BENEFICIARIO}",
                      "Solo hay QR", "No es un cobro real"):
            self.assertIn(parte, t)
        self.assertIn("celular de prueba", self.texto({"proveedor": "pey", "cuota": {"montoMXN": 0.01},
                                                         "escuela": {"razonSocial": BENEFICIARIO}, "pushReal": True}))

    def test_en_modo_simulado_no_agrega_nada(self):
        self.assertIsNone(self.texto({"proveedor": "mock", "cuota": {"montoMXN": 4850}}))

    def test_index_agrega_el_bloque_oculto_sin_cambiar_lo_que_existe(self):
        with open(os.path.join(PUBLICO, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('<p id="modo-real" role="status" hidden></p>', html)
        self.assertIn('<script src="/modo-real.js" type="module"></script>', html)
        for existente in ("No es un cobro real", "Demo · datos ficticios", '<span id="proveedor">CoDi simulado</span>'):
            self.assertIn(existente, html)


class PruebasStackModoReal(unittest.TestCase):
    def test_pey_exige_monto_de_prueba_hasta_un_peso_y_beneficiario(self):
        sys.path.insert(0, os.path.join(AWS, "infra"))
        try:
            import stack  # noqa: PLC0415
        except ImportError as e:  # pragma: no cover
            self.skipTest(f"AVISO: sin aws-cdk-lib ({e}); corre aws/check.sh")
        stack.validar_modo_real("0.01", BENEFICIARIO)
        stack.validar_modo_real(1, BENEFICIARIO)
        for monto, quien in ((None, BENEFICIARIO), ("", BENEFICIARIO), ("4850", BENEFICIARIO), ("0", BENEFICIARIO),
                             ("0.001", BENEFICIARIO), ("abc", BENEFICIARIO), ("0.01", None), ("0.01", "  ")):
            with self.assertRaises(ValueError, msg=(monto, quien)):
                stack.validar_modo_real(monto, quien)
        self.assertIn("modo_real_check.py", stack.FUERA_DEL_PAQUETE)


if __name__ == "__main__":
    unittest.main()
