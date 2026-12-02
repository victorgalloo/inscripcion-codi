# Inscrito en AWS (Python · Lambda + API Gateway · DynamoDB · CDK)

Port del núcleo de Inscrito (`src/`, TypeScript sobre Cloudflare) al stack que piden los bounties de pey:
**AWS CDK**, **Lambda + API Gateway con funciones en Python** y **DynamoDB**. Es el hito 1 de 5. El Worker de
Cloudflare sigue intacto y en verde (`npm run check`); esta carpeta es independiente.

```
aws/
  inscrito/            el paquete de la Lambda (solo biblioteca estándar; boto3 viene en el runtime)
    api.py             handler de la HTTP API (payload 2.0) y handler de la alarma (EventBridge)
    tablero.py         el tablero de admisiones (antes Durable Object `Tablero`)
    almacen.py         DynamoDB (TablaDynamo) y la misma interfaz en memoria (TablaMemoria) para pruebas
    plugin.py          backend del plugin de WordPress «Paga con CoDi» (antes wordpress/aws/cobros/app.py)
    conciliacion.py · vencimiento.py · cobranza.py · agenda_cobranza.py · activacion.py
    mensajes.py · modo.py · webhooks.py · demo.py · qr.py
    pagos/             tipos.py (interfaz y validaciones) · mock.py (CoDi simulado) · pey.py (cliente de pey) · fabrica.py
  infra/               UN stack de CDK en Python: «Inscrito»
  tests/               114 pruebas (unittest), sin red ni AWS
  check.sh             pruebas + cdk synth
```

## Cómo se prueba

```bash
aws/check.sh
```

Corre las pruebas con `python3 -m unittest` y después `cdk synth` (con `python3 app.py`, como hace el CLI).
`aws-cdk-lib` se instala solo la primera vez en un venv propio (`~/.cache/inscrito-venv`, o el de
`INSCRITO_VENV`); nada global. Las pruebas no llaman a pey ni a AWS: usan el CoDi simulado, respuestas
grabadas de pey y DynamoDB en memoria. La prueba del QR se compara además contra `qrcode-generator` en vivo
si hay Node y `node_modules`; si no, contra huellas grabadas.

Desplegar (no se ha hecho; requiere cuenta y `cdk bootstrap`):

```bash
cd aws/infra && cdk deploy                       # CoDi simulado (demo)
cd aws/infra && cdk deploy -c proveedor=pey -c montoPrueba=0.01 -c beneficiario="Titular de la CLABE"
```

Después del primer deploy hay que cargar en Secrets Manager (`inscrito/pey`) `peyApiKey`, `bankAccountId`,
`celularPrueba` y, en modo pey, reemplazar `webhookSecret` por el `whsec_…` que da pey. En modo mock el
`webhookSecret` aleatorio que crea el stack ya sirve para firmar los webhooks simulados.

## Módulo TS → módulo Python → pruebas

| TypeScript (`src/`) | Python (`aws/inscrito/`) | Pruebas TS (`test/`) | Pruebas Python (`aws/tests/`) |
|---|---|---|---|
| `webhooks.ts` | `webhooks.py` | webhooks: 6 | test_webhooks: 6 |
| `modo.ts` + `pagos/fabrica.ts` | `modo.py` + `pagos/fabrica.py` | modo: 5 | test_modo: 5 |
| `conciliacion.ts` | `conciliacion.py` | conciliacion: 10 | test_conciliacion: 10 |
| `vencimiento.ts` | `vencimiento.py` | vencimiento: 8 | test_vencimiento: 8 |
| `cobranza.ts` | `cobranza.py` | cobranza: 10 | test_cobranza: 10 |
| `agenda-cobranza.ts` | `agenda_cobranza.py` | agenda-cobranza: 10 | test_agenda_cobranza: 10 |
| `activacion.ts` | `activacion.py` | activacion: 10 | test_activacion: 10 |
| `pagos/pey.ts` + `pagos/mock.ts` | `pagos/pey.py` + `pagos/mock.py` | pagos: 9 | test_pagos: 9 |
| `pagos/tipos.ts` + `mensajes.ts` + `demo.ts` | `pagos/tipos.py` + `mensajes.py` + `demo.py` | politica: 8 | test_politica: 8 |
| — (usa `whatsapp-flow.ts`) | — | cobro-contacto: 3 | 0 (hito 2) |
| `qr.ts` (qrcode-generator) | `qr.py` | — | test_qr: 2 |
| `tablero.ts` (Durable Object) | `tablero.py` + `almacen.py` | — | test_tablero: 11 |
| `worker.ts` (rutas del núcleo) | `api.py` | — | test_api: 13 |
| `wordpress/aws/cobros/app.py` | `plugin.py` | (12 en Python) | test_plugin: 12 |

Paridad: cada caso de los 9 archivos de `test/` de los módulos portados está traducido con los mismos datos y
las mismas expectativas (76 de 76). Los datos viajan como diccionarios con las mismas llaves del TypeScript
(`montoMXN`, `expiraEn`, `cobrosAnteriores`…), así el JSON de la Lambda es el mismo que el del Worker.

## Rutas

Mismas rutas y mismo JSON que `src/worker.ts` para el núcleo: `GET /api/config`, `POST /api/demo/iniciar`,
`GET /api/tablero`, `POST /api/leads`, `POST /api/cobros` (push o QR), `POST /api/demo/aceptar`,
`POST /api/demo/vencer`, `POST /api/demo/colegiaturas`, `POST /api/demo/colegiatura/{avanzar,activar-codi,aceptar}`
y `POST /webhooks/codi`. Nuevas: `POST /api/activacion` (`{texto}` → guía para activar CoDi según el banco) y
`POST /api/activacion/resultado` (`{resultado}`), porque el Worker no tenía ruta de activación. El plugin
(`POST /cobros`, `GET /cobros/{id}`, `POST /webhooks/pey/{sitioId}`) lo atiende la misma Lambda.

## Qué cambió respecto al Worker (y por qué)

- **Durable Object → DynamoDB.** El tablero de cada escuela es un item (`pk = escuela#<id>`, `sk = tablero`)
  con los mismos datos que guardaba el Durable Object, en JSON, y un número de `version`. Cada escritura es
  condicional a la versión leída (bloqueo optimista): si dos Lambdas escriben a la vez, una pierde, vuelve a
  leer y vuelve a aplicar. Así un pago que llega dos veces al mismo tiempo se concilia una sola vez (hay
  prueba que lo intercala). Los cobros CoDi que manda el agente de cobranza se memorizan durante el reintento
  para no mandar dos pushes. Las lecturas son fuertes (`ConsistentRead`).
- **Alarma del Durable Object → atributo `alarmaEn` + EventBridge + revisión al leer.** Al guardar se
  calcula el próximo vencimiento de cobro o paso de cobranza (igual que `setAlarm`). Una regla de EventBridge
  corre la Lambda `Alarma` cada minuto y consulta el índice disperso `alarmas` (solo los tableros con algo
  pendiente). Además, `GET /api/tablero` corre la alarma si ya tocaba, así la demo reacciona al instante.
  Diferencia: en el peor caso la revisión llega hasta 1 min tarde si nadie mira el tablero.
- **Borrado de la demo a las 24 h → TTL de DynamoDB.** El TTL puede tardar en borrar; mientras tanto el
  tablero vencido se lee vacío.
- **Webhook simulado de la demo.** El Worker lo entregaba por HTTP real a sí mismo (service binding). La
  Lambda lo firma y lo pasa por el mismo `webhook_codi` en proceso (`"via": "en-proceso"`, el mismo modo de
  respaldo que tenía el Worker sin binding).
- **Secretos.** En Cloudflare venían de `wrangler secret` y del Secrets Store; aquí, de un secreto JSON en
  Secrets Manager (`inscrito/pey`) leído al primer uso. El plugin conserva sus secretos `paga-con-codi/<sitio>`.
- **QR.** Python no trae generador de QR: `qr.py` porta el algoritmo de `qrcode-generator` (MIT) y produce
  el mismo SVG byte por byte.
- **Un pago reportado sin monto ya no se concilia.** En el TS, `NaN >= 0.005` es falso y un PAID sin monto
  pasaba la comparación, contra lo que dice el comentario de `vencimiento.ts`. En Python va a revisión.
- **Plugin.** Ahora usa el cliente de pey y la verificación de firma de Inscrito (un solo `pey.py`, un solo
  `webhooks.py`) y la tabla con `pk`/`sk` (sus items llevan `sk = "-"`). Su stack aparte
  (`wordpress/aws/infra`) se borró: el stack «Inscrito» ya trae sus 3 rutas y su permiso a `paga-con-codi/*`.

## Lo que falta (hito 2)

- `agente.ts` (puerta 402 para agentes, `/agente/oferta.json`, `/llms.txt`, `/api/agente/*`, `/api/inscripcion`).
  `/api/config` responde `agente: null`.
- Facturación: `facturacion/`, `facturador.ts`, `facturas.ts`, `/api/facturas*`, `/webhooks/facturacion`. El
  tablero no factura al conciliar.
- `whatsapp-flow.ts`: `/webhooks/whatsapp-flow`, `/api/contactos/flow`, `/api/demo/flow`, la llave pública y
  las 3 pruebas de `test/cobro-contacto.test.ts`. `/api/config` responde `flowConfigurado: false`.
- `ntfy.ts`: el webhook responde `ntfy: []` y `/api/config` responde `ntfy: null`.
- El frontend (`public/`) en S3 + CloudFront, con `/api/*` y `/webhooks/*` hacia la HTTP API. Sin eso, el
  navegador no llega a esta API (no hay CORS: se espera el mismo origen).
- Desplegar y probar contra pey de pruebas.
