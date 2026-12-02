# Paga con CoDi · plugin de WordPress para sitios de colegios

Entregable del **bounty WordPress de pey** (Hackatón México 2026). El colegio pone un botón «Paga con CoDi» en
su sitio WordPress; la familia escribe su celular y le llega el cobro CoDi a la app de su banco (o escanea un
QR). Cuando paga, el sitio marca el pedido como pagado solo. Sin comisión de tarjeta: el dinero cae directo en
la CLABE del colegio, en su propia cuenta de pey.

Requisito técnico del bounty: **AWS CDK + Lambda y API Gateway en Python + DynamoDB**.

## Qué es el entregable

**Esta carpeta, `wordpress/`, y nada más.** Si el plugin gana, lo que se cede a pey (Reglas §15.4) es lo que
está aquí; sobre lo que el plugin necesite para funcionar, pey recibe licencia perpetua (§15.8). Por eso el
plugin no vive dentro de Inscrito (`aws/`, `src/`) ni depende de él:

- tiene su propio backend (`aws/`), su propio cliente de pey, su propia firma de webhooks, su propia tabla de
  DynamoDB y su propio stack de CDK (`PagaConCodi`);
- no importa nada de Inscrito, y Inscrito no importa nada de aquí. Hay una prueba en cada lado que falla si
  eso cambia: `wordpress/aws/tests/test_separable.py` y `aws/tests/test_separable.py`.

Lo que **no** es del equipo ni se cede, porque es de terceros:

| Qué | De quién | Licencia o condición |
|---|---|---|
| API de pey (`api.pey.mx`) | pey | servicio de pey; cada colegio usa su propia cuenta y sus llaves |
| Standard Webhooks (formato de firma) | especificación pública (standardwebhooks.com) | especificación; la verificación está escrita por el equipo, sin su código |
| `aws-cdk-lib` y `constructs` (solo para sintetizar el stack) | AWS | Apache-2.0 |
| `boto3` (viene en el runtime de Lambda) | AWS | Apache-2.0 |
| Python 3.12 (biblioteca estándar) | Python Software Foundation | PSF-2.0 |
| (siguiente) WordPress y WooCommerce, que el plugin PHP usará como plataforma | WordPress.org / Automattic | GPL-2.0 o posterior |

El código de Lambda (`aws/cobros/`) usa solo la biblioteca estándar de Python: no lleva dependencias empacadas.
CoDi es marca de Banco de México. El plugin no es un producto oficial de pey ni de Banco de México.

## Qué hay aquí

```
aws/cobros/app.py        la Lambda: POST /cobros · GET /cobros/{id} · POST /webhooks/pey/{sitioId}, auth del sitio,
                         idempotencia por webhook-id, monto comparado y aviso firmado al sitio
aws/cobros/pey.py        cliente de la API de pey (push, QR, estado, webhook), validaciones y enmascarado del celular
aws/cobros/firma.py      firma Standard Webhooks (la de pey y la del aviso al sitio)
aws/cobros/tabla.py      DynamoDB (pk + TTL) y la misma interfaz en memoria para las pruebas
aws/infra/               stack CDK «PagaConCodi»: HTTP API, Lambda arm64, DynamoDB con TTL, permiso a paga-con-codi/*
aws/tests/               pruebas sin red ni AWS: cobros (12), separable (1) y synth del stack (2)
aws/check.sh             pruebas + cdk synth (no despliega)
plugin/                  (siguiente) el plugin PHP: bloque/shortcode, pasarela de WooCommerce, ajustes
```

## Cómo funciona
1. El sitio llama `POST /cobros` con `X-Sitio` y `Authorization: Bearer <llave del sitio>` y
   `{pedido, monto, concepto, celular?}`. Con celular → push CoDi; sin celular → QR.
2. pey avisa el pago a `/webhooks/pey/{sitioId}` (firma verificada, idempotente por `webhook-id`, monto
   comparado contra el cobro). La Lambda marca el cobro PAGADO y avisa al sitio con la misma firma.
3. Respaldo: el plugin consulta `GET /cobros/{id}`; si el cobro venció, la Lambda le pregunta a pey (pey no
   avisa cuando un push se rechaza o vence).

Cada colegio es titular de su cuenta de pey: sus llaves viven en Secrets Manager (`paga-con-codi/<sitio>`:
`peyApiKey`, `peyWebhookSecret`, `bankAccountId`, `avisoSecreto`); en DynamoDB solo el SHA-256 de la llave del
sitio. El celular se guarda enmascarado.

## Probar y desplegar
```bash
wordpress/aws/check.sh      # pruebas + cdk synth (usa el venv de aws/check.sh; nada global)
```

No se ha desplegado. Para hacerlo hace falta una sesión de AWS de la cuenta donde vivirá:

```bash
cd wordpress/aws/infra
export JSII_RUNTIME_PACKAGE_CACHE=disabled
npx -y aws-cdk@2 deploy PagaConCodi --app "$HOME/.cache/inscrito-venv/bin/python app.py"
```

Después, por cada colegio: crear el secreto `paga-con-codi/<sitio>` y el item `sitio#<sitio>` en la tabla
(`llaveSha256`, `secretoArn`, `avisoUrl`), y registrar en pey el webhook `<UrlApi>/webhooks/pey/<sitio>`.
