# Paga con CoDi · plugin de WordPress para sitios de colegios

Entregable separable de Inscrito para el **bounty WordPress de pey** (Hackatón México 2026). El colegio pone un
botón «Paga con CoDi» en su sitio WordPress; la familia escribe su celular y le llega el cobro CoDi a la app de su
banco (o escanea un QR). Cuando paga, el sitio marca el pedido como pagado solo. Sin comisión de tarjeta: el dinero
cae directo en la CLABE del colegio, en su propia cuenta de pey.

Requisito técnico del bounty: **AWS CDK + Lambda y API Gateway en Python + DynamoDB**.

El backend ya no vive aquí: lo sirve la misma Lambda de Inscrito en [`aws/`](../aws/README.md), con un
solo stack de CDK («Inscrito») para todo el proyecto.

```
aws/inscrito/plugin.py      rutas del plugin: POST /cobros · GET /cobros/{id} · POST /webhooks/pey/{sitioId}
aws/inscrito/pagos/pey.py   cliente de la API de pey (push, QR, estado), compartido con Inscrito. Solo stdlib.
aws/inscrito/webhooks.py    firma Standard Webhooks (la de pey y la del aviso al sitio)
aws/infra/                  stack CDK en Python (HTTP API, Lambda arm64, DynamoDB con TTL, Secrets Manager)
aws/tests/test_plugin.py    las 12 pruebas del plugin, con pey y DynamoDB falsos
wordpress/plugin/           (siguiente) el plugin PHP: bloque/shortcode, pasarela de WooCommerce, ajustes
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
aws/check.sh                                        # pruebas de todo el backend + cdk synth
cd aws/infra && cdk deploy                          # (no se ha desplegado)
```
