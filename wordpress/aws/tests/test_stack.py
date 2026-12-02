"""Synth del stack «PagaConCodi» (propio del plugin, separado del de Inscrito). Sin aws-cdk-lib (fuera del
venv de check.sh) la prueba se salta con aviso."""

import json
import os
import sys
import tempfile
import unittest

INFRA = os.path.join(os.path.dirname(__file__), "..", "infra")

try:
    import aws_cdk as cdk
    from aws_cdk.assertions import Template
except ImportError:  # pragma: no cover
    cdk = None


@unittest.skipIf(cdk is None, "AVISO: sin aws-cdk-lib no hay synth; corre wordpress/aws/check.sh (usa el venv)")
class PruebasStack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, INFRA)
        from stack import PagaConCodiStack  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as salida:
            app = cdk.App(outdir=salida)
            cls.recursos = Template.from_stack(PagaConCodiStack(app, "PagaConCodi")).to_json()["Resources"]

    def de_tipo(self, tipo):
        return [r["Properties"] for r in self.recursos.values() if r["Type"] == tipo]

    def test_rutas_del_plugin_y_nada_de_inscrito(self):
        rutas = sorted(r["RouteKey"] for r in self.de_tipo("AWS::ApiGatewayV2::Route"))
        self.assertEqual(rutas, ["ANY /cobros", "ANY /cobros/{id}", "ANY /webhooks/pey/{sitioId}"])
        texto = json.dumps(self.recursos)
        self.assertNotIn("inscrito/pey", texto)
        self.assertNotIn("inscrito.api", texto)
        self.assertEqual(self.de_tipo("AWS::CloudFront::Distribution"), [])

    def test_lambda_python_arm64_con_su_tabla_y_sus_secretos(self):
        (f,) = [f for f in self.de_tipo("AWS::Lambda::Function") if f.get("Handler") == "cobros.app.handler"]
        self.assertEqual((f["Runtime"], f["Architectures"]), ("python3.12", ["arm64"]))
        (tabla,) = self.de_tipo("AWS::DynamoDB::GlobalTable")
        self.assertEqual(tabla["BillingMode"], "PAY_PER_REQUEST")
        self.assertEqual(tabla["TimeToLiveSpecification"], {"AttributeName": "ttl", "Enabled": True})
        politicas = json.dumps(self.de_tipo("AWS::IAM::Policy"))
        self.assertIn("secret:paga-con-codi/*", politicas)
        self.assertNotIn("dynamodb:Scan", politicas)
        self.assertEqual(self.de_tipo("AWS::SecretsManager::Secret"), [])  # cada colegio crea el suyo


if __name__ == "__main__":
    unittest.main()
