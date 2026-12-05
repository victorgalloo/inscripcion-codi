"""Infraestructura de Inscrito en AWS: UN stack de CDK (requisito de los bounties de pey: AWS CDK +
Lambda y API Gateway en Python + DynamoDB). Todo es de pago por uso: nada cobra por hora.

  navegador / pey / Meta / agentes de IA
        │  https://<id>.cloudfront.net  (un solo origen: sin CORS)
        ▼
  CloudFront ──── por omisión ────► S3 privado (public/, solo CloudFront lo lee: OAC; Function: /privacidad y /equipo → .html)
        │  /api/* · /webhooks/* · /llms.txt · /agente/*   (sin caché; Function: x-host-publico;
        │                                                 encabezado de origen x-inscrito-origen)
        ▼
  HTTP API ─► Lambda «Api» (Python 3.12, arm64, inscrito.api.handler, capa «Cripto») ─► api.pey.mx · ntfy · api.x.ai
                       │
                       ├─► DynamoDB (una tabla pk/sk, TTL, recuperación a un punto, índice disperso «alarmas»)
                       ├─► DynamoDB: item ia#gasto/grok (contador de gasto de Grok, solo GetItem + UpdateItem)
                       └─► Secrets Manager: inscrito/pey (llaves de Inscrito)

  EventBridge (cada minuto) ─► Lambda «Alarma» (inscrito.api.alarma): lo que hacía la alarma del Durable
  Object (cobros vencidos sin webhook, pasos del agente de cobranza y la factura de lo que encuentre pagado).

Contexto (cdk.json o `-c`): `proveedor=pey` para la API real de pey (por omisión `mock`), con `montoPrueba=0.01` y
`beneficiario="…"` obligatorios (validar_modo_real); `ntfyTema` / `ntfyBase` para los avisos; `facturacion=http` y
`facturacionUrl=…` para un proveedor de timbrado (por omisión el simulado); `grokModelo`, `grokUsdMEntrada`,
`grokUsdMSalida` y `grokTopeUsd` para Grok (modelo, USD por millón de tokens y tope de gasto); `dominios` (lista en
cdk.json) para los nombres propios que entran por el Worker de cloudflare/dominio/. Ningún secreto va en
el código: el secreto `inscrito/pey` se crea con `webhookSecret` aleatorio y lo demás (incluida `grokApiKey`) se
carga a mano (ver aws/README.md). El secreto de origen de CloudFront (`SecretoOrigen`) se genera en el stack.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import jsii
from aws_cdk import BundlingOptions, CfnOutput, Duration, Fn, ILocalBundling, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_apigatewayv2_integrations as integraciones
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

# El paquete `inscrito/` (biblioteca estándar; boto3 viene en el runtime de Lambda; cryptography, en la capa).
RAIZ = Path(__file__).resolve().parent.parent
PUBLICO = RAIZ.parent / "public"
CAPA_CRIPTO = RAIZ / "capas" / "cripto"
FUERA_DEL_PAQUETE = ["infra", "infra/**", "tests", "tests/**", "capas", "capas/**", "cdk.out", "cdk.out/**",
                     "*.md", "*.sh", "*.json", ".gitignore", "**/__pycache__", "**/__pycache__/**", "**/*.pyc",
                     "modo_real_check.py"]
# Lo que CloudFront manda a la HTTP API (lo demás sale de S3). /agente/* es la oferta para agentes.
RUTAS_API = ("/api/*", "/webhooks/*", "/llms.txt", "/agente/*")
# Encabezado de origen que CloudFront agrega con un valor secreto: la Lambda solo cree x-host-publico si lo trae.
# CloudFront reemplaza el que mande el visitante con ese mismo nombre.
ENCABEZADO_ORIGEN = "x-inscrito-origen"
# Contexto de CDK → variable de entorno de Grok (los valores por omisión están en inscrito/ia/grok.py).
CONTEXTO_GROK = (("grokModelo", "GROK_MODELO"), ("grokUsdMEntrada", "GROK_USD_M_ENTRADA"),
                 ("grokUsdMSalida", "GROK_USD_M_SALIDA"), ("grokTopeUsd", "GROK_TOPE_USD"))
# El Host que llega a API Gateway es el suyo: la función deja el público en x-host-publico para armar ligas.
# Los nombres propios (hackathoncodi…, ver cloudflare/dominio/) llegan por un Worker que pasa la petición a
# CloudFront con x-forwarded-host: se usa ese nombre SOLO si está en la lista cerrada (contexto `dominios`, escrito en
# cdk.json); sin él o con otro valor, el Host de CloudFront como siempre. Mayúsculas no cuentan y el puerto se quita
# (las ligas públicas van al 443).
FUNCION_HOST = """function handler(event) {
  var r = event.request;
  var dominios = %s;
  var host = r.headers.host.value;
  var f = r.headers['x-forwarded-host'];
  if (f && f.value) {
    var v = f.value.split(',')[0].trim().toLowerCase().split(':')[0];
    if (dominios.indexOf(v) >= 0) host = v;
  }
  r.headers['x-host-publico'] = { value: host };
  return r;
}"""
DOMINIO_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def dominios_de_contexto(valor: object) -> list[str]:
    """El contexto `dominios`: lista (cdk.json) o texto separado por comas (`-c`). Un nombre inválido rompe el synth."""
    if valor is None or valor == "":
        return []
    crudos = valor.split(",") if isinstance(valor, str) else list(valor) if isinstance(valor, (list, tuple)) else None
    if crudos is None:
        raise ValueError("dominios debe ser una lista de nombres")
    dominios = []
    for d in crudos:
        d = str(d).strip().lower()
        if not DOMINIO_RE.match(d):
            raise ValueError(f"dominio inválido en el contexto dominios: {d!r}")
        if d not in dominios:
            dominios.append(d)
    return dominios


def funcion_host(dominios: list[str]) -> str:
    return FUNCION_HOST % json.dumps(dominios)


# Páginas de public/ con ruta sin «.html» (como las sirve Cloudflare): S3 no las resuelve solo, así que una
# CloudFront Function en la ruta por omisión cambia «/privacidad» por «/privacidad.html» (y «/equipo», igual).
PAGINAS = ("/privacidad", "/equipo")
FUNCION_PAGINAS = """function handler(event) {
  var r = event.request;
  var paginas = %s;
  var uri = r.uri.length > 1 && r.uri.endsWith('/') ? r.uri.slice(0, -1) : r.uri;
  if (paginas.indexOf(uri) >= 0) r.uri = uri + '.html';
  return r;
}""" % json.dumps(list(PAGINAS))


# Modo real: monto de prueba obligatorio y hasta $1.00 (la demo es pública), y el titular real de la CLABE.
MONTO_PRUEBA_MAX = 1.0


def validar_modo_real(monto_prueba: object, beneficiario: object) -> None:
    """Con proveedor=pey el synth exige -c montoPrueba (0 < monto ≤ 1.00, máximo dos decimales) y
    -c beneficiario: sin ellos la demo cobraría la cuota completa o nombraría a un titular genérico."""
    try:
        monto = float(str(monto_prueba))
    except ValueError:
        monto = float("nan")
    if not (0 < monto <= MONTO_PRUEBA_MAX) or round(monto, 2) != monto:
        raise ValueError(f"con proveedor=pey hace falta -c montoPrueba entre 0.01 y {MONTO_PRUEBA_MAX:.2f}")
    if not str(beneficiario or "").strip():
        raise ValueError("con proveedor=pey hace falta -c beneficiario=\"<titular de la CLABE>\"")


# Servicio aparte (p. ej. «InscritoReal», el cobro real de la entrega, `-c stack=InscritoReal`): mismo código con su
# propio secreto, tabla y CloudFront, para que la demo simulada «Inscrito» siga con su recorrido completo.
STACK_PRINCIPAL = "Inscrito"
STACK_RE = re.compile(r"^Inscrito[A-Z][A-Za-z0-9]{1,30}$")


def nombre_secreto(id_: str) -> str:
    """«Inscrito» → `inscrito/pey` (el de siempre); «InscritoReal» → `inscritoreal/pey`. Otro nombre rompe el synth."""
    if id_ == STACK_PRINCIPAL:
        return "inscrito/pey"
    if not STACK_RE.match(id_ or ""):
        raise ValueError(f"nombre de stack inválido: {id_!r} (Inscrito o Inscrito<Nombre>)")
    return f"{id_.lower()}/pey"


@jsii.implements(ILocalBundling)
class PipLocal:
    """Arma la capa con el pip local (ruedas manylinux de arm64 para Python 3.12), sin Docker. Si pip falla,
    CDK cae en el Docker de la imagen de Lambda."""

    def try_bundle(self, output_dir: str, *_args, **_kwargs) -> bool:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--no-compile",
                            "--platform", "manylinux_2_28_aarch64", "--platform", "manylinux2014_aarch64",
                            "--implementation", "cp", "--python-version", "3.12", "--only-binary=:all:",
                            "--target", f"{output_dir}/python", "-r", str(CAPA_CRIPTO / "requirements.txt")],
                           check=False)
        return r.returncode == 0


class InscritoStack(Stack):
    def __init__(self, scope: Construct, id_: str, **kwargs) -> None:
        super().__init__(scope, id_, **kwargs)
        principal = id_ == STACK_PRINCIPAL
        proveedor = self.node.try_get_context("proveedor") or "mock"
        if proveedor not in ("mock", "pey"):
            raise ValueError("proveedor debe ser mock o pey")
        if proveedor == "pey":
            validar_modo_real(self.node.try_get_context("montoPrueba"), self.node.try_get_context("beneficiario"))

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
            secret_name=nombre_secreto(id_),
            description="Secretos de Inscrito. webhookSecret (Standard Webhooks; en modo mock firma los webhooks "
                        "simulados) se genera; lo demás se carga a mano: peyApiKey, bankAccountId, celularPrueba, "
                        "ntfyToken, waFlowPrivateKey, waAppSecret, facturacionApiKey, facturacionWebhookSecret, "
                        "grokApiKey.",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                secret_string_template=json.dumps({k: "" for k in (
                    "peyApiKey", "bankAccountId", "celularPrueba", "ntfyToken", "waFlowPrivateKey", "waAppSecret",
                    "facturacionApiKey", "facturacionWebhookSecret")}),
                generate_string_key="webhookSecret",
                # 44 caracteres alfanuméricos: base64 válido para la llave HMAC.
                exclude_punctuation=True, include_space=False, password_length=44,
            ),
            removal_policy=RemovalPolicy.RETAIN,
        )

        # Valor que CloudFront manda en x-inscrito-origen y que la Lambda compara (ORIGEN_SECRETO). Se resuelve al
        # desplegar (referencia dinámica): no queda en la plantilla ni en el repo.
        secreto_origen = secretsmanager.Secret(
            self, "SecretoOrigen",
            description="Encabezado de origen CloudFront → HTTP API de Inscrito (x-inscrito-origen)",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                exclude_punctuation=True, include_space=False, password_length=40),
        )
        valor_origen = secreto_origen.secret_value.unsafe_unwrap()

        facturacion = self.node.try_get_context("facturacion") or "mock"
        if facturacion not in ("mock", "http"):
            raise ValueError("facturacion debe ser mock o http")
        entorno = {"TABLA": tabla.table_name, "SECRETO_PEY_ARN": secreto.secret_arn, "PAGOS_PROVEEDOR": proveedor,
                   "FACTURACION_PROVEEDOR": facturacion}
        for contexto, variable in (("montoPrueba", "PEY_MONTO_PRUEBA_MXN"), ("beneficiario", "PEY_BENEFICIARIO"),
                                   ("ntfyTema", "NTFY_TEMA"), ("ntfyBase", "NTFY_BASE"),
                                   ("facturacionUrl", "FACTURACION_URL"), *CONTEXTO_GROK):
            if self.node.try_get_context(contexto):
                entorno[variable] = str(self.node.try_get_context(contexto))
        codigo = lambda_.Code.from_asset(str(RAIZ), exclude=FUERA_DEL_PAQUETE)
        # cryptography (RSA-OAEP y AES-GCM del WhatsApp Flow): la biblioteca estándar no los trae.
        cripto = lambda_.LayerVersion(
            self, "Cripto",
            description="cryptography para el WhatsApp Flow de Inscrito (Python 3.12, arm64)",
            compatible_runtimes=[lambda_.Runtime.PYTHON_3_12],
            compatible_architectures=[lambda_.Architecture.ARM_64],
            code=lambda_.Code.from_asset(str(CAPA_CRIPTO), bundling=BundlingOptions(
                image=lambda_.Runtime.PYTHON_3_12.bundling_image,
                platform="linux/arm64",
                command=["bash", "-c", "pip install --no-compile -r requirements.txt -t /asset-output/python"],
                local=PipLocal(),
            )),
        )

        def funcion(nombre: str, handler: str, timeout: int, capas: list | None = None) -> lambda_.Function:
            return lambda_.Function(
                self, nombre,
                runtime=lambda_.Runtime.PYTHON_3_12,
                architecture=lambda_.Architecture.ARM_64,
                handler=handler,
                code=codigo,
                timeout=Duration.seconds(timeout),
                memory_size=256,
                environment=entorno,
                layers=capas or [],
                log_group=logs.LogGroup(self, f"Bitacora{nombre}", retention=logs.RetentionDays.ONE_MONTH,
                                        removal_policy=RemovalPolicy.DESTROY),
            )

        api_fn = funcion("Api", "inscrito.api.handler", 20, [cripto])
        api_fn.add_environment("ORIGEN_SECRETO", valor_origen)
        alarma_fn = funcion("Alarma", "inscrito.api.alarma", 60)

        # Permisos mínimos: solo las operaciones que usa almacen.py, sin Scan ni escrituras por lote. El contador de
        # gasto de Grok (ia/gasto.py, item ia#gasto) usa GetItem y UpdateItem: ya están aquí, nada más se agrega.
        item = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
        api_fn.add_to_role_policy(iam.PolicyStatement(actions=item, resources=[tabla.table_arn]))
        alarma_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], resources=[tabla.table_arn]))
        alarma_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:Query"], resources=[f"{tabla.table_arn}/index/alarmas"]))
        for fn in (api_fn, alarma_fn):
            fn.add_to_role_policy(iam.PolicyStatement(actions=["secretsmanager:GetSecretValue"],
                                                      resources=[secreto.secret_arn]))

        events.Rule(self, "CadaMinuto", schedule=events.Schedule.rate(Duration.minutes(1)),
                    description="Alarma de Inscrito: cobros vencidos sin webhook y agente de cobranza",
                    targets=[targets.LambdaFunction(alarma_fn)])

        api = apigw.HttpApi(self, "HttpApi", api_name="inscrito")
        integracion = integraciones.HttpLambdaIntegration("Lambda", api_fn)
        # Cualquier método llega a la Lambda: así un GET a un webhook responde 405 «Usa POST», como el Worker
        # (con rutas por método, API Gateway contestaría 404 antes de llegar a la Lambda).
        for ruta in ("/api/{proxy+}", "/webhooks/codi", "/webhooks/facturacion", "/webhooks/whatsapp-flow",
                     "/llms.txt", "/agente/oferta.json"):
            api.add_routes(path=ruta, methods=[apigw.HttpMethod.ANY], integration=integracion)
        # Tope de peticiones por segundo para todo el API (la demo es pública).
        etapa = api.default_stage.node.default_child
        etapa.default_route_settings = apigw.CfnStage.RouteSettingsProperty(
            throttling_burst_limit=50, throttling_rate_limit=20)

        # ───────── la página: S3 privado + CloudFront, con la API en el mismo origen ─────────
        pagina = s3.Bucket(
            self, "Pagina",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            object_ownership=s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
            # Solo guarda public/ (se vuelve a subir en cada deploy): se puede borrar con el stack.
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )
        host = cloudfront.Function(
            self, "HostPublico",
            # Los nombres propios son de la demo principal: un servicio aparte solo vive en su dominio de CloudFront.
            code=cloudfront.FunctionCode.from_inline(funcion_host(
                dominios_de_contexto(self.node.try_get_context("dominios")) if principal else [])),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
            comment="Copia el Host público a x-host-publico para la Lambda de Inscrito",
        )
        paginas = cloudfront.Function(
            self, "PaginasSinHtml",
            code=cloudfront.FunctionCode.from_inline(FUNCION_PAGINAS),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
            comment="Sirve /privacidad y /equipo desde su .html (S3 no agrega la extensión)",
        )
        origen_api = origins.HttpOrigin(
            Fn.select(2, Fn.split("/", api.api_endpoint)),  # <id>.execute-api.<región>.amazonaws.com
            protocol_policy=cloudfront.OriginProtocolPolicy.HTTPS_ONLY,
            custom_headers={ENCABEZADO_ORIGEN: valor_origen},
        )
        a_la_api = cloudfront.BehaviorOptions(
            origin=origen_api,
            viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
            allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
            cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,
            # Todo lo del visitante menos Host (API Gateway exige el suyo): cuerpo, query y encabezados
            # webhook-* / X-Hub-Signature-256 llegan intactos.
            origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
            function_associations=[cloudfront.FunctionAssociation(
                function=host, event_type=cloudfront.FunctionEventType.VIEWER_REQUEST)],
        )
        distribucion = cloudfront.Distribution(
            self, "Sitio",
            comment="Inscrito: página (S3) y API (HTTP API) en el mismo origen",
            default_root_object="index.html",
            price_class=cloudfront.PriceClass.PRICE_CLASS_100,
            http_version=cloudfront.HttpVersion.HTTP2_AND_3,
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(pagina),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
                response_headers_policy=cloudfront.ResponseHeadersPolicy.SECURITY_HEADERS,
                compress=True,
                function_associations=[cloudfront.FunctionAssociation(
                    function=paginas, event_type=cloudfront.FunctionEventType.VIEWER_REQUEST)],
            ),
            additional_behaviors={ruta: a_la_api for ruta in RUTAS_API},
        )
        s3deploy.BucketDeployment(
            self, "SubirPagina",
            sources=[s3deploy.Source.asset(str(PUBLICO))],
            destination_bucket=pagina,
            distribution=distribucion,
            distribution_paths=["/*"],
        )

        CfnOutput(self, "UrlSitio", value=f"https://{distribucion.distribution_domain_name}")
        CfnOutput(self, "UrlApi", value=api.api_endpoint)
        CfnOutput(self, "Tabla", value=tabla.table_name)
        CfnOutput(self, "SecretoPeyArn", value=secreto.secret_arn)
