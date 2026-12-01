"""Infraestructura del plugin «Paga con CoDi» (requisito de los bounties de pey: AWS CDK + Lambda y
API Gateway en Python + DynamoDB).

  HTTP API ─► Lambda (Python 3.12, cobros/app.py) ─► api.pey.mx
                     │                       └──► aviso firmado al sitio WordPress
                     ├─► DynamoDB (una tabla, pk + TTL, cifrada, con recuperación a un punto)
                     └─► Secrets Manager `paga-con-codi/*` (llaves de pey de cada colegio)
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

CODIGO = Path(__file__).resolve().parent.parent / "cobros"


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
            handler="app.handler",
            code=lambda_.Code.from_asset(str(CODIGO), exclude=["__pycache__", "__init__.py"]),
            timeout=Duration.seconds(20),
            memory_size=256,
            environment={"TABLA": tabla.table_name},
            log_group=logs.LogGroup(self, "Bitacora", retention=logs.RetentionDays.ONE_MONTH,
                                    removal_policy=RemovalPolicy.DESTROY),
        )
        tabla.grant_read_write_data(funcion)
        funcion.add_to_role_policy(iam.PolicyStatement(
            actions=["secretsmanager:GetSecretValue"],
            resources=[f"arn:aws:secretsmanager:{self.region}:{self.account}:secret:paga-con-codi/*"],
        ))

        api = apigw.HttpApi(self, "HttpApi", api_name="paga-con-codi")
        integracion = integraciones.HttpLambdaIntegration("Lambda", funcion)
        for ruta, metodo in (("/cobros", apigw.HttpMethod.POST),
                             ("/cobros/{id}", apigw.HttpMethod.GET),
                             ("/webhooks/pey/{sitioId}", apigw.HttpMethod.POST)):
            api.add_routes(path=ruta, methods=[metodo], integration=integracion)

        CfnOutput(self, "UrlApi", value=api.api_endpoint)
        CfnOutput(self, "Tabla", value=tabla.table_name)
