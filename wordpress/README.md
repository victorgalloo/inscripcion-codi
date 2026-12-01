# Paga con CoDi · plugin de WordPress para sitios de colegios

Entregable separable de Inscrito para el **bounty WordPress de pey** (Hackatón México 2026). El colegio pone un
botón «Paga con CoDi» en su sitio WordPress; la familia escribe su celular y le llega el cobro CoDi a la app de su
banco (o escanea un QR). Cuando paga, el sitio marca el pedido como pagado solo. Sin comisión de tarjeta: el dinero
cae directo en la CLABE del colegio, en su propia cuenta de pey.

Requisito técnico del bounty: **AWS CDK + Lambda y API Gateway en Python + DynamoDB**.

```
wordpress/
  aws/cobros/app.py     Lambda: POST /cobros · GET /cobros/{id} · POST /webhooks/pey/{sitioId}
  aws/cobros/pey.py     Cliente de la API de pey (push, QR, estado, webhooks Standard Webhooks). Solo stdlib.
  aws/infra/            Stack CDK en Python (HTTP API, Lambda arm64, DynamoDB con TTL, Secrets Manager)
  aws/tests/            Pruebas con pey y DynamoDB falsos
  plugin/               (siguiente) el plugin PHP: bloque/shortcode, pasarela de WooCommerce, ajustes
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
cd wordpress/aws && ./check.sh                      # pruebas (+ synth si hay aws-cdk-lib)
cd infra && pip install -r requirements.txt && cdk deploy
```
