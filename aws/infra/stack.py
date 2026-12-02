"""Infraestructura de Inscrito en AWS: UN stack de CDK (requisito de los bounties de pey: AWS CDK +
Lambda y API Gateway en Python + DynamoDB). Sustituye al stack que tenía el plugin en wordpress/aws/infra.

  HTTP API ─► Lambda «Api» (Python 3.12, arm64, inscrito.api.handler) ─► api.pey.mx
     /api/*, /webhooks/codi, /cobros, /cobros/{id}, /webhooks/pey/{sitioId}
                       │
                       ├─► DynamoDB (una tabla pk/sk, TTL, recuperación a un punto, índice disperso «alarmas»)
                       └─► Secrets Manager: inscrito/pey (llaves de pey de Inscrito) y paga-con-codi/* (de cada colegio)

  EventBridge (cada minuto) ─► Lambda «Alarma» (inscrito.api.alarma): lo que hacía la alarma del Durable
  Object (cobros vencidos sin webhook y pasos del agente de cobranza).

Contexto: `-c proveedor=pey` para usar la API real de pey (por omisión `mock`, CoDi simulado),
`-c montoPrueba=0.01` y `-c beneficiario="…"` para el modo pey. Ningún secreto va en el código: el secreto
`inscrito/pey` se crea con `webhookSecret` aleatorio y las llaves de pey se cargan a mano después.
"""

import json
from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integraciones
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

# El paquete `inscrito/` (solo biblioteca estándar; boto3 viene en el runtime de Lambda).
RAIZ = Path(__file__).resolve().parent.parent
FUERA_DEL_PAQUETE = ["infra", "infra/**", "tests", "tests/**", "cdk.out", "cdk.out/**", "*.md", "*.sh",
                     ".gitignore", "**/__pycache__", "**/__pycache__/**", "**/*.pyc"]


class InscritoStack(Stack):
    def __init__(self, scope: Construct, id_: str, **kwargs) -> None:
        super().__init__(scope, id_, **kwargs)
        proveedor = self.node.try_get_context("proveedor") or "mock"
        if proveedor not in ("mock", "pey"):
            raise ValueError("proveedor debe ser mock o pey")

        tabla = dynamodb.TableV2(
            self, "Datos",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing=dynamodb.Billing.on_demand(),
            time_to_live_attribute="ttl",
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
            # Índice disperso: solo los tableros con un vencimiento o paso de cobranza por revisar.
            global_secondary_indexes=[dynamodb.GlobalSecondaryIndexPropsV2(
                index_name="alarmas",
                partition_key=dynamodb.Attribute(name="alarma", type=dynamodb.AttributeType.STRING),
                sort_key=dynamodb.Attribute(name="alarmaEn", type=dynamodb.AttributeType.NUMBER),
                projection_type=dynamodb.ProjectionType.KEYS_ONLY,
            )],
            removal_policy=RemovalPolicy.RETAIN,
        )

        secreto = secretsmanager.Secret(
            self, "SecretoPey",
            secret_name="inscrito/pey",
            description="Llaves de pey de Inscrito: peyApiKey, bankAccountId, celularPrueba (se cargan a mano) "
                        "y webhookSecret (secreto Standard Webhooks; en modo mock firma los webhooks simulados).",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                secret_string_template=json.dumps({"peyApiKey": "", "bankAccountId": "", "celularPrueba": ""}),
                generate_string_key="webhookSecret",
                # 44 caracteres alfanuméricos: base64 válido para la llave HMAC.
                exclude_punctuation=True, include_space=False, password_length=44,
            ),
            removal_policy=RemovalPolicy.RETAIN,
        )

        entorno = {"TABLA": tabla.table_name, "SECRETO_PEY_ARN": secreto.secret_arn, "PAGOS_PROVEEDOR": proveedor}
        for contexto, variable in (("montoPrueba", "PEY_MONTO_PRUEBA_MXN"), ("beneficiario", "PEY_BENEFICIARIO")):
            if self.node.try_get_context(contexto):
                entorno[variable] = str(self.node.try_get_context(contexto))
        codigo = lambda_.Code.from_asset(str(RAIZ), exclude=FUERA_DEL_PAQUETE)

        def funcion(nombre: str, handler: str, timeout: int) -> lambda_.Function:
            return lambda_.Function(
                self, nombre,
                runtime=lambda_.Runtime.PYTHON_3_12,
                architecture=lambda_.Architecture.ARM_64,
                handler=handler,
                code=codigo,
                timeout=Duration.seconds(timeout),
                memory_size=256,
                environment=entorno,
                log_group=logs.LogGroup(self, f"Bitacora{nombre}", retention=logs.RetentionDays.ONE_MONTH,
                                        removal_policy=RemovalPolicy.DESTROY),
            )

        api_fn = funcion("Api", "inscrito.api.handler", 20)
        alarma_fn = funcion("Alarma", "inscrito.api.alarma", 60)

        # Permisos mínimos: solo las operaciones que usa almacen.py, sin Scan ni escrituras por lote.
        item = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
        api_fn.add_to_role_policy(iam.PolicyStatement(actions=item, resources=[tabla.table_arn]))
        alarma_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], resources=[tabla.table_arn]))
        alarma_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:Query"], resources=[f"{tabla.table_arn}/index/alarmas"]))
        for fn in (api_fn, alarma_fn):
            fn.add_to_role_policy(iam.PolicyStatement(actions=["secretsmanager:GetSecretValue"],
                                                      resources=[secreto.secret_arn]))
        # Plugin de WordPress: cada colegio tiene su secreto paga-con-codi/<sitio>.
        api_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["secretsmanager:GetSecretValue"],
            resources=[f"arn:aws:secretsmanager:{self.region}:{self.account}:secret:paga-con-codi/*"],
        ))

        events.Rule(self, "CadaMinuto", schedule=events.Schedule.rate(Duration.minutes(1)),
                    description="Alarma de Inscrito: cobros vencidos sin webhook y agente de cobranza",
                    targets=[targets.LambdaFunction(alarma_fn)])

        api = apigw.HttpApi(self, "HttpApi", api_name="inscrito")
        integracion = integraciones.HttpLambdaIntegration("Lambda", api_fn)
        for ruta, metodos in (("/api/{proxy+}", [apigw.HttpMethod.GET, apigw.HttpMethod.POST]),
                              ("/webhooks/codi", [apigw.HttpMethod.POST]),
                              ("/cobros", [apigw.HttpMethod.POST]),
                              ("/cobros/{id}", [apigw.HttpMethod.GET]),
                              ("/webhooks/pey/{sitioId}", [apigw.HttpMethod.POST])):
            api.add_routes(path=ruta, methods=metodos, integration=integracion)
        # Tope de peticiones por segundo para todo el API (la demo es pública).
        etapa = api.default_stage.node.default_child
        etapa.default_route_settings = apigw.CfnStage.RouteSettingsProperty(
            throttling_burst_limit=50, throttling_rate_limit=20)

        CfnOutput(self, "UrlApi", value=api.api_endpoint)
        CfnOutput(self, "Tabla", value=tabla.table_name)
        CfnOutput(self, "SecretoPeyArn", value=secreto.secret_arn)
