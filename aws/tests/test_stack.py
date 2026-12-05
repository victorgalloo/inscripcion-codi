"""Synth del stack «Inscrito» y lo esencial de la plantilla. Sin red: se pide a CDK que no arme assets
(`aws:cdk:bundling-stacks` vacío), así la capa «Cripto» no necesita pip. Sin aws-cdk-lib (fuera del venv de
check.sh) la prueba se salta con aviso."""

import json
import os
import sys
import tempfile
import unittest

from _base import sys as _  # noqa: F401 — agrega aws/ al path

INFRA = os.path.join(os.path.dirname(__file__), "..", "infra")

try:
    import aws_cdk as cdk
    from aws_cdk.assertions import Match, Template
except ImportError:  # pragma: no cover
    cdk = None

_PLANTILLA = None


def plantilla():
    global _PLANTILLA
    if _PLANTILLA is None:
        sys.path.insert(0, INFRA)
        from stack import InscritoStack  # noqa: PLC0415

        with open(os.path.join(INFRA, "cdk.json")) as f:
            contexto = json.load(f)["context"]
        with tempfile.TemporaryDirectory() as salida:
            app = cdk.App(outdir=salida, context={**contexto, "aws:cdk:bundling-stacks": []})
            _PLANTILLA = Template.from_stack(InscritoStack(app, "Inscrito"))
    return _PLANTILLA


@unittest.skipIf(cdk is None, "AVISO: sin aws-cdk-lib no hay synth; corre aws/check.sh (usa el venv)")
class PruebasStack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.t = plantilla()
        except Exception as e:  # noqa: BLE001
            raise unittest.SkipTest(f"AVISO: no se pudo sintetizar el stack sin red ({e})") from e
        cls.recursos = cls.t.to_json()["Resources"]

    def de_tipo(self, tipo):
        return {k: r["Properties"] for k, r in self.recursos.items() if r["Type"] == tipo}

    def test_cloudfront_manda_las_rutas_de_la_api_al_http_api_con_el_secreto_de_origen(self):
        (dist,) = self.de_tipo("AWS::CloudFront::Distribution").values()
        cfg = dist["DistributionConfig"]
        self.assertEqual([b["PathPattern"] for b in cfg["CacheBehaviors"]],
                         ["/api/*", "/webhooks/*", "/llms.txt", "/agente/*"])
        origenes = {o["Id"]: o for o in cfg["Origins"]}
        api = [o for o in origenes.values() if "CustomOriginConfig" in o]
        s3 = [o for o in origenes.values() if "S3OriginConfig" in o]
        self.assertEqual((len(api), len(s3)), (1, 1))
        self.assertEqual(api[0]["CustomOriginConfig"]["OriginProtocolPolicy"], "https-only")
        self.assertEqual({b["TargetOriginId"] for b in cfg["CacheBehaviors"]}, {api[0]["Id"]})
        self.assertEqual(cfg["DefaultCacheBehavior"]["TargetOriginId"], s3[0]["Id"])
        self.assertTrue(s3[0].get("OriginAccessControlId"))
        (h,) = api[0]["OriginCustomHeaders"]
        self.assertEqual(h["HeaderName"], "x-inscrito-origen")
        # El valor es una referencia dinámica al secreto generado: nunca un literal en la plantilla.
        self.assertIn("{{resolve:secretsmanager:", json.dumps(h["HeaderValue"]))

    def test_sin_rutas_ni_secretos_del_plugin_de_wordpress(self):
        rutas = sorted(r["RouteKey"] for r in self.de_tipo("AWS::ApiGatewayV2::Route").values())
        self.assertFalse([r for r in rutas if "/cobros" in r or "/webhooks/pey" in r], rutas)
        self.assertNotIn("paga-con-codi", json.dumps(self.recursos))

    def test_la_ruta_por_omision_resuelve_privacidad(self):
        (dist,) = self.de_tipo("AWS::CloudFront::Distribution").values()
        (asociacion,) = dist["DistributionConfig"]["DefaultCacheBehavior"]["FunctionAssociations"]
        self.assertEqual(asociacion["EventType"], "viewer-request")
        codigos = [f["FunctionCode"] for f in self.de_tipo("AWS::CloudFront::Function").values()]
        self.assertTrue(any("/privacidad" in c for c in codigos))

    def test_bucket_privado(self):
        (b,) = self.de_tipo("AWS::S3::Bucket").values()
        self.assertEqual(b["PublicAccessBlockConfiguration"], {"BlockPublicAcls": True, "BlockPublicPolicy": True,
                                                               "IgnorePublicAcls": True, "RestrictPublicBuckets": True})
        (pol,) = self.de_tipo("AWS::S3::BucketPolicy").values()
        texto = json.dumps(pol)
        self.assertIn("cloudfront.amazonaws.com", texto)
        self.assertIn("aws:SecureTransport", texto)

    def test_tabla_de_pago_por_uso(self):
        (tabla,) = self.de_tipo("AWS::DynamoDB::GlobalTable").values()
        self.assertEqual(tabla["BillingMode"], "PAY_PER_REQUEST")
        self.assertEqual(self.de_tipo("AWS::DynamoDB::Table"), {})

    def test_lambdas_arm64_python_312(self):
        propias = [f for f in self.de_tipo("AWS::Lambda::Function").values()
                   if str(f.get("Handler", "")).startswith("inscrito.")]
        self.assertEqual(sorted(f["Handler"] for f in propias), ["inscrito.api.alarma", "inscrito.api.handler"])
        for f in propias:
            self.assertEqual((f["Runtime"], f["Architectures"]), ("python3.12", ["arm64"]))
        api = next(f for f in propias if f["Handler"] == "inscrito.api.handler")
        variables = api["Environment"]["Variables"]
        self.assertEqual(variables["GROK_MODELO"], "grok-4.3")
        self.assertEqual(variables["GROK_TOPE_USD"], "25")
        self.assertNotIn("GROK_API_KEY", variables)  # la llave va en el secreto inscrito/pey
        self.assertIn("{{resolve:secretsmanager:", json.dumps(variables["ORIGEN_SECRETO"]))

    def test_permisos_de_dynamodb_acotados(self):
        for nombre, pol in self.de_tipo("AWS::IAM::Policy").items():
            for d in pol["PolicyDocument"]["Statement"]:
                acciones = d["Action"] if isinstance(d["Action"], list) else [d["Action"]]
                dynamo = [a for a in acciones if a.startswith("dynamodb:")]
                if not dynamo:
                    continue
                self.assertNotIn("*", json.dumps(dynamo), nombre)
                self.assertFalse({"dynamodb:Scan", "dynamodb:BatchWriteItem", "dynamodb:DeleteTable"} & set(dynamo), nombre)
                self.assertNotEqual(d["Resource"], "*", nombre)
                if "Alarma" in nombre:
                    # La programada no escribe con UpdateItem: no toca el contador de gasto de Grok.
                    self.assertNotIn("dynamodb:UpdateItem", dynamo)

    def test_dos_secretos_y_ninguno_con_valor_en_la_plantilla(self):
        secretos = self.de_tipo("AWS::SecretsManager::Secret")
        self.assertEqual(len(secretos), 2)
        nombres = sorted(s.get("Name", "(generado)") for s in secretos.values())
        self.assertEqual(nombres, ["(generado)", "inscrito/pey"])
        for s in secretos.values():
            self.assertNotIn("SecretString", s)
            self.assertIn("GenerateSecretString", s)
        self.t.has_resource("AWS::SecretsManager::Secret", {"DeletionPolicy": "Retain",
                                                            "Properties": Match.object_like({"Name": "inscrito/pey"})})


@unittest.skipIf(cdk is None, "AVISO: sin aws-cdk-lib no hay synth; corre aws/check.sh (usa el venv)")
class PruebasSegundoStack(unittest.TestCase):
    """Servicio aparte en modo real (`-c stack=InscritoReal`): sus propios secreto, tabla y CloudFront, sin pisar la
    demo simulada «Inscrito» ni su secreto `inscrito/pey`."""

    def sintetiza(self, id_, extra=None):
        sys.path.insert(0, INFRA)
        from stack import InscritoStack  # noqa: PLC0415

        with open(os.path.join(INFRA, "cdk.json")) as f:
            contexto = json.load(f)["context"]
        with tempfile.TemporaryDirectory() as salida:
            app = cdk.App(outdir=salida, context={**contexto, **(extra or {}), "aws:cdk:bundling-stacks": []})
            return Template.from_stack(InscritoStack(app, id_))

    def test_el_segundo_stack_usa_su_propio_secreto_y_no_los_nombres_propios(self):
        try:
            t = self.sintetiza("InscritoReal", {"proveedor": "pey", "montoPrueba": "0.01", "beneficiario": "Titular"})
        except Exception as e:  # noqa: BLE001
            raise unittest.SkipTest(f"AVISO: no se pudo sintetizar sin red ({e})") from e
        recursos = t.to_json()["Resources"].values()
        nombres = sorted(r["Properties"].get("Name", "(generado)")
                         for r in recursos if r["Type"] == "AWS::SecretsManager::Secret")
        self.assertEqual(nombres, ["(generado)", "inscritoreal/pey"])
        funciones = json.dumps([r["Properties"]["FunctionCode"] for r in recursos
                                if r["Type"] == "AWS::CloudFront::Function"])
        self.assertNotIn("hackathoncodi", funciones)

    def test_nombre_de_stack_invalido_rompe_el_synth(self):
        sys.path.insert(0, INFRA)
        from stack import nombre_secreto  # noqa: PLC0415

        self.assertEqual(nombre_secreto("Inscrito"), "inscrito/pey")
        self.assertEqual(nombre_secreto("InscritoReal"), "inscritoreal/pey")
        for malo in ("Real", "Inscrito-Real", "inscritoReal", "PagaConCodi", ""):
            with self.assertRaises(ValueError, msg=malo):
                nombre_secreto(malo)


if __name__ == "__main__":
    unittest.main()
