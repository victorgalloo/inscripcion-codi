"""Infraestructura del plugin «Paga con CoDi» (requisito del bounty WordPress de pey: AWS CDK + Lambda y API
Gateway en Python + DynamoDB). Stack propio, separado del de Inscrito: no comparte tabla, secreto ni código.

  HTTP API ─► Lambda «Api» (Python 3.12, arm64, cobros.app.handler) ─► api.pey.mx
                     │                                          └──► aviso firmado al sitio WordPress
                     ├─► DynamoDB «Cobros» (pk + TTL, bajo demanda, recuperación a un punto)
                     └─► Secrets Manager `paga-con-codi/*` (llaves de pey de cada colegio; se crean a mano)

Todo es de pago por uso: nada cobra por hora.
"""

from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integraciones
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from constructs import Construct

RAIZ = Path(__file__).resolve().parent.parent  # wordpress/aws: el paquete cobros/ va en la Lambda
FUERA_DEL_PAQUETE = ["infra", "infra/**", "tests", "tests/**", "cdk.out", "cdk.out/**", "*.md", "*.sh",
                     ".gitignore", "**/__pycache__", "**/__pycache__/**", "**/*.pyc"]
RUTAS = ("/cobros", "/cobros/{id}", "/webhooks/pey/{sitioId}")


class PagaConCodiStack(Stack):
    def __init__(self, scope: Construct, id_: str, **kwargs) -> None:
        super().__init__(scope, id_, **kwargs)

        tabla = dynamodb.TableV2(
            self, "Cobros",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            billing=dynamodb.Billing.on_demand(),
            time_to_live_attribute="ttl",
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
            removal_policy=RemovalPolicy.RETAIN,
        )

        funcion = lambda_.Function(
            self, "Api",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="cobros.app.handler",
            code=lambda_.Code.from_asset(str(RAIZ), exclude=FUERA_DEL_PAQUETE),
            timeout=Duration.seconds(20),
            memory_size=256,
            environment={"TABLA": tabla.table_name},
            log_group=logs.LogGroup(self, "Bitacora", retention=logs.RetentionDays.ONE_MONTH,
                                    removal_policy=RemovalPolicy.DESTROY),
        )
        # Solo lo que usa tabla.py: GetItem, PutItem (condicional) y UpdateItem.
        funcion.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"], resources=[tabla.table_arn]))
        funcion.add_to_role_policy(iam.PolicyStatement(
            actions=["secretsmanager:GetSecretValue"],
            resources=[f"arn:aws:secretsmanager:{self.region}:{self.account}:secret:paga-con-codi/*"],
        ))

        api = apigw.HttpApi(self, "HttpApi", api_name="paga-con-codi")
        integracion = integraciones.HttpLambdaIntegration("Lambda", funcion)
        # Cualquier método llega a la Lambda: un GET al webhook responde 405 «Usa POST».
        for ruta in RUTAS:
            api.add_routes(path=ruta, methods=[apigw.HttpMethod.ANY], integration=integracion)
        etapa = api.default_stage.node.default_child
        etapa.default_route_settings = apigw.CfnStage.RouteSettingsProperty(
            throttling_burst_limit=50, throttling_rate_limit=20)

        CfnOutput(self, "UrlApi", value=api.api_endpoint)
        CfnOutput(self, "Tabla", value=tabla.table_name)
