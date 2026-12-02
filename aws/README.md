# Inscrito en AWS (Python · Lambda + API Gateway · DynamoDB · S3 + CloudFront · CDK)

Port de Inscrito (`src/`, TypeScript sobre Cloudflare) al stack que piden los bounties de pey: **AWS CDK**,
**Lambda + API Gateway con funciones en Python** y **DynamoDB**. Hitos 1, 2 y 4 de 5: todo el producto del Worker
ya está en Python, la página (`public/`) sale del mismo stack y el agente de adopción usa Grok con tope de gasto
(sección [Grok](#grok)). Hito «reglas»: push de colegiatura solo a quien lo aceptó, aviso de privacidad en
`/privacidad` y el plugin de WordPress separado en `wordpress/` (sección [Reglas](#reglas-del-hackatón)). Hito
«activación»: el embudo de adopción por familia, el respaldo sin modelo que entiende dudas, atorones y «no quiero», y
la pestaña «Adopción» (sección [Adopción](#adopción)). Hito 5 B: la demo lista para cobrar de verdad, con el aviso
de modo real en la página y la lista de verificación [`modo_real.md`](modo_real.md) (el cambio lo hace la gerencia). El Worker
de Cloudflare sigue intacto y en verde (`npm run check`); esta carpeta es independiente.

```
aws/
  inscrito/            el paquete de la Lambda (biblioteca estándar; boto3 viene en el runtime)
    api.py             handler de la HTTP API (payload 2.0) y handler de la alarma (EventBridge)
    tablero.py         el tablero de admisiones (antes Durable Object `Tablero`), con factura y flow_token
    almacen.py         DynamoDB (TablaDynamo) y la misma interfaz en memoria (TablaMemoria) para pruebas
    agente.py          puerta para agentes de IA: 402 CoDi, /agente/oferta.json, /llms.txt
    facturador.py      agente facturador (CFDI 4.0): un pago = una factura, reintentos, sustitución
    facturas.py        rutas /api/facturas* y /webhooks/facturacion
    facturacion/       tipos.py (contrato) · mock.py (timbrado simulado) · proveedor_http.py (cualquier PAC) · fabrica.py
    whatsapp_flow.py   endpoint del WhatsApp Flow (firma de Meta, RSA-OAEP + AES-128-GCM) y su formulario
    avisos.py          avisos por ntfy (antes ntfy.ts)
    respuestas.py      respuestas de API Gateway con el mismo JSON que el Worker
    embudo.py          embudo de adopción por familia: etapas, transiciones y papel de cada agente
    conciliacion.py · vencimiento.py · cobranza.py · agenda_cobranza.py · activacion.py
    mensajes.py · modo.py · webhooks.py · demo.py · qr.py
    ia/                grok.py (cliente de xAI) · adopcion.py (interpretar y redactar) · gasto.py (tope en DynamoDB)
    pagos/             tipos.py (interfaz y validaciones) · mock.py (CoDi simulado) · pey.py (cliente de pey) · fabrica.py
  capas/cripto/        requirements.txt de la capa de Lambda con `cryptography` (solo para el WhatsApp Flow)
  infra/               UN stack de CDK en Python: «Inscrito»
  tests/               321 pruebas (unittest), sin red ni AWS (test_stack.py sintetiza el stack sin armar assets)
  check.sh             pruebas + cdk synth
  modo_real.md         qué cambia en modo real (pey) y la lista de verificación para pasar la demo a cobro de verdad
  modo_real_check.py   la lista hecha script, solo lectura: lee /api/config de una URL y prueba que /api/demo/* esté en 403
  RESULTADO.json       resumen del hito (commit, pruebas, recursos, rutas, pendientes)
```

## El stack «Inscrito»

```
  navegador · pey · Meta · agentes de IA
        │  https://<id>.cloudfront.net   (un solo origen: el navegador no necesita CORS)
        ▼
  CloudFront ── por omisión ───────────────► S3 privado: public/ (solo CloudFront lo lee, con OAC)
     │  CloudFront Function «PaginasSinHtml»: /privacidad → privacidad.html
     │  /api/* · /webhooks/* · /llms.txt · /agente/*
     │  sin caché · todo el request menos Host · CloudFront Function: Host público → x-host-publico
     │  encabezado de origen x-inscrito-origen con el valor del secreto generado «SecretoOrigen»
     ▼
  HTTP API (API Gateway, tope 20 req/s, ráfaga 50)
     ▼
  Lambda «Api»  Python 3.12 · arm64 · inscrito.api.handler · capa «Cripto» (cryptography)
     ├─► DynamoDB: una tabla pk/sk, bajo demanda, TTL, recuperación a un punto, índice disperso «alarmas»
     ├─► Secrets Manager: inscrito/pey (secretos de Inscrito)
     └─► salida a internet: api.pey.mx · ntfy · api.x.ai (solo con grokApiKey) · proveedor de timbrado (solo si
         FACTURACION_PROVEEDOR=http)

  EventBridge (cada minuto) ─► Lambda «Alarma» (inscrito.api.alarma): cobros vencidos sin webhook, pasos del
                                agente de cobranza y la factura de lo que encuentre pagado
  Despliegue: BucketDeployment sube public/ a S3 e invalida CloudFront (Lambda que solo corre al desplegar)
```

`cdk synth` da **43 recursos**: 1 CloudFront::Distribution, 2 CloudFront::Function (HostPublico y PaginasSinHtml),
1 CloudFront::OriginAccessControl, 1 S3::Bucket + 1 S3::BucketPolicy, 1 ApiGatewayV2::Api + Stage + Integration + 6
Route, 4 Lambda::Function (Api, Alarma y las dos de CDK para subir la página y vaciar el bucket al borrar), 2
Lambda::LayerVersion (Cripto y la AWS CLI de BucketDeployment), 7 Lambda::Permission, 4 IAM::Role + 3 IAM::Policy, 2 Logs::LogGroup, 1
DynamoDB::GlobalTable, 2 SecretsManager::Secret (`inscrito/pey` y el de origen de CloudFront), 1 Events::Rule, 1 Custom::CDKBucketDeployment y 1
Custom::S3AutoDeleteObjects.

**Por qué `cryptography`.** El endpoint del WhatsApp Flow descifra con RSA-OAEP (SHA-256) la llave AES que
manda Meta y descifra y cifra con AES-128-GCM. La biblioteca estándar de Python tiene HMAC y SHA-256 (la firma
`X-Hub-Signature-256` se valida con `hmac`), pero no RSA ni AES. Escribir esas primitivas a mano no es seguro,
así que se usa `cryptography` (la que usa el ejemplo de Python de Meta), fijada en `capas/cripto/requirements.txt`.
El stack la empaqueta como **capa de Lambda** (`Cripto`) y solo la monta en la Lambda «Api». Para armarla,
`cdk synth` corre el pip local con ruedas `manylinux` de arm64 para Python 3.12 (sin Docker); si pip falla,
CDK usa el Docker de la imagen de Lambda. `whatsapp_flow.py` la importa al usarla, así la Lambda «Alarma» no
la necesita.

## Cómo se prueba

```bash
aws/check.sh
```

Crea (la primera vez) el venv `~/.cache/inscrito-venv` (u otro con `INSCRITO_VENV`) con `aws-cdk-lib` y
`cryptography`, corre las pruebas con `unittest` y después `cdk synth` (con `python app.py`, como hace el CLI).
Nada se instala global. Las pruebas no llaman a pey, ni a ntfy, ni a Meta, ni a AWS: usan el CoDi simulado,
respuestas grabadas de pey, el timbrado simulado, un transporte falso de ntfy y DynamoDB en memoria. Las del
WhatsApp Flow cifran de verdad con una llave RSA de prueba generada al correr.

## Módulo TS → módulo Python → pruebas

| TypeScript (`src/`) | Python (`aws/inscrito/`) | Pruebas TS (`test/`) | Pruebas Python (`aws/tests/`) |
|---|---|---|---|
| `webhooks.ts` | `webhooks.py` | webhooks: 6 | test_webhooks: 6 |
| `modo.ts` + `pagos/fabrica.ts` | `modo.py` + `pagos/fabrica.py` | modo: 5 | test_modo: 5 |
| `conciliacion.ts` | `conciliacion.py` | conciliacion: 10 | test_conciliacion: 10 |
| `vencimiento.ts` | `vencimiento.py` | vencimiento: 8 | test_vencimiento: 8 |
| `cobranza.ts` | `cobranza.py` | cobranza: 10 | test_cobranza: 10 · test_consentimiento: 11 |
| `agenda-cobranza.ts` | `agenda_cobranza.py` | agenda-cobranza: 10 | test_agenda_cobranza: 10 |
| `activacion.ts` | `activacion.py` | activacion: 10 | test_activacion: 10 |
| `pagos/pey.ts` + `pagos/mock.ts` | `pagos/pey.py` + `pagos/mock.py` | pagos: 9 | test_pagos: 9 |
| `pagos/tipos.ts` + `mensajes.ts` + `demo.ts` | `pagos/tipos.py` + `mensajes.py` + `demo.py` | politica: 8 | test_politica: 8 |
| `agente.ts` | `agente.py` | agente: 4 | test_agente: 4 |
| `facturacion/{tipos,mock,http,fabrica}.ts` + `facturas.ts` | `facturacion/{tipos,mock,proveedor_http,fabrica}.py` + `facturas.py` | facturacion: 16 | test_facturacion: 16 |
| `facturador.ts` | `facturador.py` | facturador: 16 | test_facturador: 16 |
| `whatsapp-flow.ts` | `whatsapp_flow.py` | whatsapp-flow: 12 | test_whatsapp_flow: 12 |
| — (usa `whatsapp-flow.ts`) | — (usa `whatsapp_flow.py`) | cobro-contacto: 3 | test_cobro_contacto: 3 |
| `ntfy.ts` | `avisos.py` | ntfy: 3 | test_avisos: 3 |
| `qr.ts` (qrcode-generator) | `qr.py` | — | test_qr: 2 |
| `tablero.ts` (Durable Object) | `tablero.py` + `almacen.py` | — | test_tablero: 11 · test_tablero_hito2: 4 |
| `worker.ts` | `api.py` + `respuestas.py` | — | test_api: 13 · test_api_hito2: 9 |
| — (hito 4) | `ia/grok.py` + `ia/adopcion.py` + `ia/gasto.py` | — | test_ia_adopcion: 33 · test_ia_gasto: 7 |
| — (hito 4) | `api.py` (origen, escuela 400) · `infra/stack.py` | — | test_endurecimientos: 5 · test_stack: 8 |
| — (reglas) | `public/privacidad.html` · `mensajes.py` · `infra/stack.py` | — | test_privacidad: 5 |
| — (reglas) | separación de `wordpress/` | — | test_separable: 2 |
| — (activación) | `ia/adopcion.py` (reglas sin modelo) · `mensajes.py` | — | test_respaldo_reglas: 22 |
| — (activación) | `embudo.py` · `tablero.py` · `api.py` | — | test_embudo: 29 |
| — (hallazgos A) | `tablero.py` · `agenda_cobranza.py` | — | test_hallazgo_webhook_visto: 4 |
| — (hallazgos B) | `agente.py` · `vencimiento.py` · `pagos/pey.py` | — | test_hallazgo_consulta_sin_monto: 3 |
| — (hallazgos C) | `ia/adopcion.py` (`mensaje_seguro`) | — | test_hallazgo_filtro_mensaje: 4 |
| — (hallazgos D) | `api.py` · `whatsapp_flow.py` | — | test_hallazgo_flow_pey: 4 |
| **Total** | | **130** | **306** |

Paridad: cada caso de los 15 archivos de `test/` está traducido con los mismos datos y las mismas
expectativas (130 de 130). Donde el TS usa datos de una persona real (el titular de la CLABE de pruebas de
pey), la prueba Python usa un nombre ficticio. Las 176 pruebas de más cubren lo que en el TS no tenía prueba:
el QR, el tablero sobre DynamoDB (escrituras simultáneas, alarma, TTL), la Lambda de punta a punta, Grok, el
consentimiento del push, el aviso de privacidad, la separación del plugin, el embudo de adopción y los cuatro
hallazgos de la revisión de Grok Build. Los planes de prueba de cobranza y
agenda llevan ahora `aceptoCobroCodi: true` (con CoDi activo y el sí, todo igual que en el TS).
Los datos viajan como diccionarios con las mismas llaves del TypeScript (`montoMXN`, `expiraEn`, `factura`…),
así el JSON de la Lambda es el mismo que el del Worker.

## Rutas

Las mismas que `src/worker.ts`, con el mismo JSON:

- **Núcleo:** `GET /api/config`, `POST /api/demo/iniciar`, `GET /api/tablero`, `POST /api/leads`,
  `POST /api/cobros` (push o QR), `POST /api/demo/aceptar` (por `leadId`, `cobroContactoId` o `payment_token`),
  `POST /api/demo/vencer`, `POST /api/demo/colegiaturas`, `POST /api/demo/colegiatura/{avanzar,activar-codi,aceptar}`
  (`aceptar` concilia el último cobro, push o QR),
  `POST /webhooks/codi` (concilia, factura y avisa por ntfy).
- **Agentes:** `GET /agente/oferta.json`, `GET /api/agente/oferta.json`, `GET /llms.txt`,
  `POST /api/agente/apartar`, `POST /api/inscripcion` (402 → 200), `GET /api/agente/apartar/{token}`,
  `GET /api/inscripcion/{token}` (o `?payment_token=`).
- **WhatsApp Flow:** `POST /api/contactos/flow`, `POST /api/demo/flow`, `POST /webhooks/whatsapp-flow`,
  `GET /api/whatsapp-flow/llave-publica`.
- **Facturas:** `POST /api/facturas`, `GET /api/facturas/{id}`, `GET /api/facturas/{id}/pdf|xml`,
  `POST /api/facturas/{id}/cancelar`, `POST /api/facturas/datos-fiscales`, `POST /webhooks/facturacion`.
- **Nuevas (el Worker no las tenía):** `POST /api/activacion` (`{texto}` → guía para activar CoDi según el
  banco), `POST /api/activacion/resultado` (`{resultado}`) y `POST /api/activacion/respuesta` (`{texto, banco?}`
  → interpretación + siguiente mensaje + `fuente`; ver [Grok](#grok)). `/api/config` trae además `ia`.
  Del hito «reglas»: `POST /api/activacion/consentimiento` (`{texto}` → `{consentimiento, acepta, mensaje}`),
  `POST /api/demo/colegiatura/consentimiento` (`{colegiaturaId, texto}`: «sí», «no» o «ya no quiero el cobro por
  CoDi») y `POST /api/demo/colegiatura/qr` (`{colegiaturaId}` → QR CoDi a pedido, nunca push). `/api/activacion/resultado`
  con `pagado` trae `pregunta: "aceptoCobroCodi"`.
- **Página:** `GET /privacidad` (estática, `public/privacidad.html`) y `GET /equipo` (`public/equipo.html`, ver
  [Equipo](#equipo)).
- **Equipo (hito 7, solo lectura):** `GET /api/equipo?escuela=…` → `{registradas, embudo, columnas, agentes,
  familias, actividad}` (equipo.py). No guarda nada ni llama a pey ni a ningún modelo.
- **Adopción (hito «activación», solo con `PAGOS_PROVEEDOR=mock`; si no, 403):** `POST /api/demo/adopcion/iniciar`
  (carga las 6 familias de ejemplo y, con ellas, las colegiaturas del mes), `POST /api/demo/adopcion/respuesta`
  (`{familiaId, texto}` → `{ficha, interpretacion, mensaje, fuente, agente, embudo, paso}`),
  `POST /api/demo/adopcion/prueba` (`{familiaId, resultado}`: `pagado`, `rechazado` o `vencido`; 409 si esa familia
  no tiene cobro de prueba pendiente) y `POST /api/demo/adopcion/avanzar` (`{familiaId}`: el siguiente paso del
  agente). `GET /api/tablero` trae `adopcion: {embudo, familias}`. `/api/activacion/respuesta` puede devolver ahora
  `paso: "no_quiere"`.

`public/` cambió en lo que piden las Reglas (`privacidad.html`, su liga en el pie de `index.html` y junto al aviso
corto de `app.js`, y `colegiaturas.js`) y, en el hito «activación», con solo agregados: `public/adopcion.js`, el
`<main id="modo-adopcion">` y su botón de pestaña en `index.html` (ver [Adopción](#adopción)).

## Qué cambió respecto al Worker (y por qué)

- **Durable Object → DynamoDB.** El tablero de cada escuela es un item (`pk = escuela#<id>`, `sk = tablero`)
  con los mismos datos que guardaba el Durable Object, en JSON, y un número de `version`. Cada escritura es
  condicional a la versión leída (bloqueo optimista): si dos Lambdas escriben a la vez, una pierde, vuelve a
  leer y vuelve a aplicar. Así un pago que llega dos veces al mismo tiempo se concilia una sola vez, y un
  formulario del Flow enviado dos veces aparta el `flow_token` una sola vez (hay pruebas que lo intercalan).
- **Alarma del Durable Object → atributo `alarmaEn` + EventBridge cada minuto + revisión al leer el tablero.**
  En el peor caso la revisión llega hasta 1 min tarde si nadie mira el tablero.
- **Borrado de la demo a las 24 h → TTL de DynamoDB.** Mientras el TTL no corre, el tablero vencido se lee vacío.
- **Webhooks simulados en proceso.** El Worker entregaba por HTTP real a sí mismo (service binding) el webhook de
  «aceptar» y la solicitud cifrada del cliente de WhatsApp simulado. La Lambda los firma (y cifra) igual y los
  pasa por el mismo `webhook_codi` / `webhook_flow` dentro del proceso: la respuesta dice `"via": "en-proceso"`
  (el modo de respaldo que ya tenía el Worker sin binding).
- **Factura después de guardar el pago.** Igual que el TS: primero se guarda el cobro conciliado, luego se timbra,
  y un error de factura (proveedor caído o configuración rota) solo se anota y, si escala, se avisa al colegio.
  En la alarma, lo que se encuentra pagado se factura al terminar la escritura condicional.
- **Origen público.** API Gateway recibe su propio Host; la CloudFront Function copia el Host público a
  `x-host-publico` y la Lambda arma con él las ligas (`poll_url`, ligas de factura, `llms.txt`, clic de ntfy).
  Sin un host válido las ligas quedan relativas. Es un encabezado propio (no `X-Forwarded-Host`) para no depender
  de cómo trate API Gateway los `X-Forwarded-*`. **Desde el hito 4 la Lambda solo lo cree si la petición trae
  `x-inscrito-origen` con el valor de `ORIGEN_SECRETO`**: CloudFront lo agrega como encabezado de origen (y
  reemplaza el que mande el visitante con ese nombre); el valor lo genera el stack en un secreto y llega a
  CloudFront y a la Lambda como referencia dinámica (`{{resolve:secretsmanager:…}}`), sin quedar en la plantilla.
  Quien llame a `UrlApi` directo no lo tiene: sus ligas salen con el host de API Gateway.
- **Escuela inválida en `/llms.txt`, `/agente/oferta.json` y `/api/agente/oferta.json` → 400** con «escuela
  inválida (usa demo- seguido de 8 a 24 caracteres alfanuméricos)». El Worker responde 500 con ese mismo mensaje:
  es una diferencia a propósito (el TS no se tocó).
- **Secretos.** En Cloudflare venían de `wrangler secret` y del Secrets Store; aquí, de un secreto JSON en
  Secrets Manager (`inscrito/pey`) leído al primer uso. Una llave vacía cuenta como no configurada.
- **QR.** Python no trae generador de QR: `qr.py` porta el algoritmo de `qrcode-generator` (MIT) byte por byte.
- **Un pago reportado sin monto ya no se concilia** (va a revisión). Decisión tomada en el hito 1; el TS no cambió.
  Desde el hito «hallazgos» vale también al consultar el apartado (`GET /api/agente/apartar/{token}`): sin
  `amount` de pey, `NaN` y revisión; la referencia sale de `metadata.numRef` de pey cuando viene.
- **Un aviso de pago sin cobro no queda «visto»** (hito «hallazgos»). El `webhook-id` se guarda solo si el pago
  concilia, se repite o no coincide; si no encontró su cobro (llegó antes de que quedara guardado), el reintento de
  pey con el mismo `webhook-id` vuelve a conciliar. En colegiaturas, una referencia que aún no está entre los
  cobros de la colegiatura cuenta igual. El Worker (`src/`) sigue con el comportamiento anterior.
- **El Flow en modo pey solo cobra al celular de prueba** (`celularPrueba`) **y hasta el monto de prueba**
  (`PEY_MONTO_PRUEBA_MXN`), elegido de la lista o escrito. Cualquier otro celular o monto, o sin los dos
  configurados, es error de formulario y no se llama a pey. En mock sigue la regla de números `0000…`.
- **El plugin de WordPress ya no vive aquí** (Reglas §15.4 y §15.8: si gana el bounty se cede a pey). Su backend
  está en [`wordpress/aws/`](../wordpress/README.md), con su propio cliente de pey, su tabla y su stack
  `PagaConCodi`. `tests/test_separable.py` falla si algo de `aws/` importa código de `wordpress/`.

## Reglas del hackatón

Lista de control: `docs/hackaton/entrega/5-reglas.md` en la rama `hackaton`. Este hito cierra las tres casillas de
código.

**§7.3 (b) · push de colegiatura solo a quien lo aceptó.** El plan lleva `codiActivo`, `aceptoCobroCodi` (bool) y
`aceptoEn` (unix s); al retirar, `retiroEn` (y `aceptoEn` se conserva como constancia). El sí se da al final de la
activación: `mensaje_tras_prueba("pagado")` termina con `PREGUNTA_COBRO_CODI` (mensajes.py), porque el cobro de prueba
de $1 pagado no basta. Un paso que cobra manda push solo si `codiActivo` y `aceptoCobroCodi` son `true`
(`cobranza.acepta_push`); si falta cualquiera, el paso manda el WhatsApp con el monto y ofrece el QR, que se genera
cuando la familia lo pide (`agenda_cobranza.pedir_qr`, ruta `/api/demo/colegiatura/qr`). La guía de adopción sigue
saliendo para quien no tiene CoDi. «Ya no quiero el cobro por CoDi» apaga el push desde ese momento. En la demo,
Navarro y Salas aceptaron (instante ficticio del 20-nov-2026) e Ibarra no tiene CoDi: recibe solo mensajes. «Familias
con CoDi» cuenta las que aceptaron. Pruebas: `tests/test_consentimiento.py`.

**§7.3 (a) · antes del push, quién cobra, cuánto y el concepto.** En inscripción ya pasaba (`mensaje_antes_del_cobro`).
En colegiaturas no: el WhatsApp del paso solo decía monto y mes. Ahora cada paso con push (y cada QR pedido) lleva el
detalle completo: beneficiario, monto, concepto, referencia, vigencia y la liga al aviso de privacidad.

**§16.3 · aviso de privacidad.** `public/privacidad.html`, servido como el resto de `public/`. En CloudFront una
Function de la ruta por omisión cambia `/privacidad` por `/privacidad.html` (S3 no agrega la extensión); en Cloudflare
lo resuelven los assets. Ligado desde el pie de la portada, junto al aviso corto del chat y al final del mensaje previo
al cobro. Pruebas: `tests/test_privacidad.py` (la Function corre con Node y un servidor local sirve `public/`).

**§15.4 y §15.8 · plugin separable.** Ver arriba, «El plugin de WordPress ya no vive aquí».

**Diferencias con el Worker (a propósito; `src/` no se tocó):** el Worker sigue mandando push a todas las familias
con `codiActivo` y su mensaje previo al cobro no trae la liga a `/privacidad`. La demo de Cloudflare sí sirve la página
y las ligas de `public/`, pero no tiene el consentimiento: `colegiaturas.js` la dibuja como antes cuando el plan no
trae `aceptoCobroCodi`.

## Desplegar

El stack «Inscrito» **ya existe y está publicado desde el 1-dic-2026**, en modo simulado: la demo es su `UrlSitio`
(https://d3fv9aox1k7lu1.cloudfront.net). Lo que sigue es el **redespliegue** (cada hito revisado, o el cambio a modo
real): no hace falta `bootstrap` ni crear nada a mano. Hace falta una sesión de AWS de la cuenta donde vive
(`aws sso login` o `aws login`), Node para el CLI de CDK y un checkout limpio de `hackaton-aws` (`git status` sin
cambios: lo que esté en la carpeta es lo que se sube).

```bash
# 1. Checkout limpio y en verde (crea el venv con aws-cdk-lib y cryptography la primera vez)
git status --short && git pull --rebase
aws/check.sh

# 2. El CLI de CDK no está en el PATH: npx, con el python del venv como app. En la región donde ya vive el stack
#    (aws cloudformation describe-stacks --stack-name Inscrito --query "Stacks[0].Outputs" la confirma).
cd aws/infra
export JSII_RUNTIME_PACKAGE_CACHE=disabled
APP="$HOME/.cache/inscrito-venv/bin/python app.py"
npx -y aws-cdk@2 diff Inscrito --app "$APP"       # revisar antes: qué cambia
npx -y aws-cdk@2 deploy Inscrito --app "$APP"     # modo simulado (CoDi y timbrado simulados)

# Modo real (pey). Solo cuando la CLABE propia esté «Active» y el secreto cargado: ver aws/modo_real.md.
# Sin montoPrueba (0.01 a 1.00) o sin beneficiario, el synth falla a propósito.
npx -y aws-cdk@2 deploy Inscrito --app "$APP" -c proveedor=pey -c montoPrueba=0.01 -c beneficiario="Titular de la CLABE"
python3 ../modo_real_check.py https://d3fv9aox1k7lu1.cloudfront.net   # solo lectura: dice si quedó en modo real
```

Los `-c` no se guardan: un redespliegue posterior **sin** `-c proveedor=pey` regresa la demo a modo simulado. El
deploy sube `public/` a S3 e invalida CloudFront; la tabla y los secretos (`RETAIN`) conservan lo que ya tenían.

Salidas del stack: `UrlSitio` (la página y la API, `https://<id>.cloudfront.net`), `UrlApi` (API Gateway
directo), `Tabla` y `SecretoPeyArn`. El tema de ntfy está en `infra/cdk.json` (`ntfyTema`, público: quien lo
conozca recibe los avisos de la demo; para otro tema, `-c ntfyTema=…`).

**El secreto `inscrito/pey`.** El primer deploy lo creó con `webhookSecret` aleatorio (ya firma los webhooks de la demo
en modo mock) y estas llaves vacías, que se llenan a mano:

| Llave | Variable en la Lambda | Para qué | Cuándo |
|---|---|---|---|
| `webhookSecret` | `CODI_WEBHOOK_SECRET` | Standard Webhooks de pey | en modo pey, reemplazarlo por el `whsec_…` que da pey |
| `peyApiKey` | `PEY_API_KEY` | API de pey | modo pey |
| `bankAccountId` | `PEY_BANK_ACCOUNT_ID` | CLABE del colegio en pey | modo pey (opcional con la cuenta de pruebas) |
| `celularPrueba` | `PEY_CELULAR_PRUEBA` | único celular que recibe un push real | modo pey (opcional; sin él, solo QR) |
| `waFlowPrivateKey` | `WA_FLOW_PRIVATE_KEY` | llave RSA del Flow, PEM PKCS#8 | para el modo «Cobrar a un contacto» |
| `waAppSecret` | `WA_APP_SECRET` | app secret de la app de Meta (firma) | junto con la llave del Flow |
| `ntfyToken` | `NTFY_TOKEN` | token de un tema privado de ntfy | opcional |
| `facturacionApiKey` | `FACTURACION_API_KEY` | llave del proveedor de timbrado | solo con `-c facturacion=http -c facturacionUrl=…` |
| `facturacionWebhookSecret` | `FACTURACION_WEBHOOK_SECRET` | `whsec_…` de los webhooks de facturación | con proveedor real |
| `grokApiKey` | `GROK_API_KEY` | llave de la API de xAI (Grok) | opcional; sin ella el agente de adopción usa plantillas |

`grokApiKey` no viene en la plantilla del secreto: se agrega con el mismo script (cambiar la plantilla de
`generate_secret_string` haría que CloudFormation regenere el secreto y borre lo ya cargado).

Para cargarlas sin que queden en el historial de la terminal (lee el secreto actual, pregunta cada llave sin
mostrarla, conserva lo que se deje vacío y guarda una versión nueva; la llave del Flow pasa por `/tmp` y se borra):

```bash
# Llave del Flow (una vez): la privada se queda fuera del repo; la pública se sube a Meta.
openssl genrsa -out /tmp/flow.pem 2048 && openssl pkcs8 -topk8 -nocrypt -in /tmp/flow.pem -out /tmp/flow-pkcs8.pem

"$HOME/.cache/inscrito-venv/bin/pip" install -q boto3   # el venv no lo trae; nada global
"$HOME/.cache/inscrito-venv/bin/python" - <<'PY'
import getpass, json, os, boto3
sm = boto3.client("secretsmanager")
s = json.loads(sm.get_secret_value(SecretId="inscrito/pey")["SecretString"])
for k in ("webhookSecret", "peyApiKey", "bankAccountId", "celularPrueba", "waAppSecret", "ntfyToken",
          "facturacionApiKey", "facturacionWebhookSecret", "grokApiKey"):
    v = getpass.getpass(f"{k} (Enter = no cambiar): ")
    if v:
        s[k] = v
if os.path.exists("/tmp/flow-pkcs8.pem"):
    s["waFlowPrivateKey"] = open("/tmp/flow-pkcs8.pem").read()
sm.put_secret_value(SecretId="inscrito/pey", SecretString=json.dumps(s))
print("listo:", ", ".join(k for k, v in s.items() if v))
PY
rm -f /tmp/flow.pem /tmp/flow-pkcs8.pem
```

La Lambda guarda el secreto mientras vive el contenedor: tras cambiarlo, los contenedores nuevos ya lo leen
(para forzarlo, vuelva a desplegar o cambie cualquier variable de la función).

**URLs que se registran fuera** (todas sobre `UrlSitio`): webhook de pey → `/webhooks/codi`; endpoint del
WhatsApp Flow en Meta → `/webhooks/whatsapp-flow` (la llave pública sale de `/api/whatsapp-flow/llave-publica`);
webhook del proveedor de timbrado → `/webhooks/facturacion`.

**Borrar:** `npx -y aws-cdk@2 destroy Inscrito --app "$APP"`. La tabla y el secreto tienen `RETAIN`: quedan y
se borran a mano; el bucket de la página se vacía y se borra con el stack.

### Costo en reposo

Todo es de pago por uso; ningún recurso cobra por hora (no hay NAT, VPC, instancias, WAF ni IP fijas). Con
precios públicos de us-east-1 (estimado, verificar en la calculadora de AWS antes de desplegar):

- **Secrets Manager:** US$0.40 al mes por secreto (`inscrito/pey` y el de origen de CloudFront). Es lo único que cobra aunque no haya tráfico, y es mensual, no por hora.
- **Alarma cada minuto:** 43,200 ejecuciones de la Lambda «Alarma» al mes, más una consulta al índice
  `alarmas` y sus líneas de bitácora. Del orden de centavos de dólar al mes (o cero dentro de la capa gratuita
  de Lambda). La regla de EventBridge no tiene costo fijo.
- **DynamoDB bajo demanda + recuperación a un punto, S3 (unos KB de `public/`), CloudFront, API Gateway,
  CloudFront Function y Lambda «Api»:** solo cobran por uso o por GB guardado; sin visitas, centavos.

Estimado en reposo: **alrededor de US$0.80–0.90 al mes** (el secreto de origen del hito 4 sumó US$0.40). Grok
no cobra en reposo: solo cuando una familia contesta y hay llave, con el tope de la sección [Grok](#grok).

## Lo que falta

- **Modo real (hito 5 B, lo hace la gerencia):** el stack ya está publicado en modo simulado. Falta pasarlo a modo
  pey cuando la CLABE propia esté «Active» y hacer el primer cobro real de $0.01 con su webhook real: pasos y
  comprobaciones en `modo_real.md`. Comprobar ahí lo que las pruebas no pueden: que CloudFront pase los
  encabezados `webhook-*` de pey y que el webhook real concilie el pago; y, si no quedó comprobado al publicar,
  `x-host-publico`, `x-inscrito-origen`, el PDF base64 íntegro y la capa en arm64.
- **WhatsApp real:** como en el TS, el Flow se recibe y responde con la criptografía de Meta, pero el envío del
  mensaje de Flow por la Cloud API y los WhatsApp a la familia (factura, cobranza) siguen simulados.
- **Proveedor de timbrado real:** el adaptador HTTP es genérico; conectar uno es un traductor detrás de
  `FACTURACION_URL`. No hay ninguno configurado.
- Sin alias propio en CloudFront (los nombres entran por el Worker de [Nombres propios](#nombres-propios)), sin bitácoras de acceso de CloudFront y sin WAF (cobra fijo al
  mes); el tope de la HTTP API es la única protección contra abuso.
- **Grok con la llave real:** todo se probó con un transporte falso (ver [Grok](#grok), «Probarlo con la llave
  real»).

**Conocido y fuera del hito «hallazgos»** (salió en la revisión de Grok Build del 1-dic; no se arregla aquí):

- `/api/demo/*` y la HTTP API sin autorizador en modo simulado: es la demo pública, a propósito. Quien conozca un
  id de escuela puede marcar pagado un lead de esa demo con `POST /api/demo/aceptar` (en modo pey responde 403).
- El contador de Grok puede pasarse del tope por lo que una llamada cueste arriba de su reserva (el ajuste a lo
  real es un `ADD` sin techo y la reserva supone 4,000 tokens de salida).
- La Lambda de la alarma lee el secreto `inscrito/pey` completo (también la llave del Flow y la de Grok, que no
  usa). Se parte el secreto cuando haya modo real.

## Equipo

`public/equipo.html` (+ `equipo.js`, con su `<style>` dentro) es el panel del colegio: cada agente es una tarjeta que
cambia sola de columna (Trabajando ahora · Esperando a la familia · Atorado · Necesita a una persona), las familias por
paso del embudo, la ficha de cada agente y «Lo que acaba de pasar». Consulta `GET /api/equipo` cada 2.5 s. Todo sale
de `inscrito/equipo.py`, función pura sobre el tablero: los agentes son los módulos que hacen el trabajo (campaña,
seguimiento y soporte de `embudo.py`; cobranza; conciliación; facturación, solo de la inscripción; admisiones) y la
regla de las columnas vive ahí con su prueba (`tests/test_equipo.py`). Los textos de la bitácora se reescriben sin
montos, ligas, RFC ni celulares. Los 4 botones usan solo rutas de demo que ya existían (`/api/demo/adopcion/*`,
`/api/demo/colegiatura/{avanzar,aceptar}`, `/api/demo/aceptar`). `equipo.html?escuela=demo-…` abre la demo de esa
visita; sin el parámetro crea la suya. La portada liga a `/equipo?escuela=…`.

## Nombres propios

- `https://hackathoncodi.superleads.mx` (la demo) y `https://hackathoncodibackend.superleads.mx` (el panel: `/` sirve
  `/equipo`) entran por un Worker de Cloudflare que solo pasa la petición a CloudFront con `x-forwarded-host`
  (`cloudflare/dominio/`, con su README y `node --test`). Todo lo demás sigue en este stack.
- La CloudFront Function `HostPublico` usa ese `x-forwarded-host` para `x-host-publico` (las ligas que arma la Lambda)
  solo si está en el contexto `dominios`, **escrito en `infra/cdk.json`** (un `-c` no se guarda entre despliegues).
  Fuera de la lista o ausente: el `Host` de CloudFront, como antes. Mayúsculas no cuentan; el puerto se quita.
- `PaginasSinHtml` sirve `/equipo` desde `equipo.html`, igual que `/privacidad`.
- Pruebas: `tests/test_nombres_propios.py` (las dos Functions corren con Node).

## Adopción

La métrica que manda es **familias registradas en CoDi**. Cobranza y factura son lo que pasa «ya registrados».
El embudo vive en `embudo.py`, una ficha por familia dentro del mismo item del tablero (`t["adopcion"]`) y con la misma
escritura condicional: dos respuestas a la vez no pierden mensajes, y el agente (reglas, Grok o plantilla) se llama una
sola vez aunque la escritura se repita.

**Etapas** (el embudo es acumulado: una registrada cuenta también como contactada y activando; `alcanzo` guarda por
dónde pasó):

| Etapa | Cuándo (lo decide el código) |
|---|---|
| `contactada` | sale el primer mensaje de la campaña (`contactar`) |
| `activando` | dice un banco con CoDi (`paso: activar`) o pide ayuda con un paso (`atorado`); un banco que no paga o una duda no la mueven |
| `registrada` | paga el cobro de prueba (`/api/demo/adopcion/prueba` con `pagado`); se le hace la pregunta del cobro por CoDi (`PREGUNTA_COBRO_CODI`). El cobro de prueba pagado no es un sí |
| `primer_cobro` | se concilia su primera colegiatura **y** su plan tiene el sí vigente (`acepta_push`) |
| `no_quiere` | lo dice («ya no quiero», «no me interesa», «prefiero transferencia»…); `avanzar` ya no le manda nada. Si ella vuelve a escribir un banco con CoDi, regresa a `activando` |

Ya registrada, lo que escribe se lee como su sí o su no a la pregunta (`interpretar_consentimiento`; «no me sale» o una
duda no cuentan como «no»), su retiro («ya no quiero el cobro por CoDi») o una duda; nunca se le vuelve a mandar la
activación.

**Papel de cada agente** (`agente` en la ficha: quién la atiende ahora; `null` cuando ya nadie la sigue: registrada que
ya contestó, primer cobro o no quiere):

- `campana`: el primer mensaje y hasta 2 recordatorios a quien no ha contestado.
- `seguimiento`: lleva a quien está activando (su banco, su paso, el cobro de prueba, hasta 2 seguimientos) y la pregunta
  del sí (1 recordatorio).
- `soporte`: contesta dudas y atorones, y el cobro de prueba rechazado o vencido.

**Qué decide el código y qué redacta el modelo.** El código decide la etapa, el agente, si va cobro de prueba, la
liga y el siguiente paso (`siguiente`, en palabras). Lo que la familia escribió se interpreta con `atender`
(ia/adopcion.py): sin llave (hoy), todo es plantilla; con llave, Grok solo interpreta cuando las reglas no reconocen
banco y redacta el mensaje con marcadores. Los recordatorios, la pregunta del sí y las respuestas de una registrada son
siempre plantillas.

**El respaldo sin modelo** (`_desde_reglas` + `respaldo`), por palabras, tolerante a mayúsculas, acentos y signos:
`duda` (catálogo cerrado: `seguridad`, `costo`, `que_es`, `datos`) la contesta y retoma el paso; `atorado` (con `paso` 1
a 4 si el texto apunta a uno solo) da la ayuda de ese paso para el banco que dijo (o los cuatro pasos), o le pregunta el
banco «para darte los pasos exactos»; `no_quiere` lo respeta, ofrece la liga de pago y no vuelve a preguntar el banco
(`paso: "no_quiere"`, también con Grok). Un banco reconocido manda sobre lo demás. «Dónde» no cuenta como Dondé Banco,
«hey» suelto no es Hey Banco y dos bancos a la vez («Bancomer o Santander») no se adivinan. Las plantillas están en
`mensajes.py`: sin cifras de dinero ni ligas, salvo la lista oficial de Banxico y la guía del banco que pone el código.

**Enlace con Colegiaturas.** Navarro, Ibarra y Salas usan la misma ficha y su plan (`familiaId`). Registrarse activa
CoDi en el plan (`activar_codi`), el sí lo acepta (`aceptar_cobro_codi`) y el no o el retiro lo quitan
(`retirar_cobro_codi`). El sí o el retiro que se den en Colegiaturas se ven en la ficha. Cargar las familias de
ejemplo vuelve a cargar también las colegiaturas del mes, y cargar las colegiaturas respeta lo que ya pasó en el
embudo.

**Familias de ejemplo** (ficticias, celulares `55 0000 0011` a `16`, nunca completos en la respuesta; lo que escribe la
familia se guarda con los números largos enmascarados): Navarro y Salas registradas con su sí, Ibarra activando con
Banorte y atorada en el paso 1, Quintero contactada sin contestar, Olvera con su primer cobro y Rendón que no quiere.
Su etapa y su conversación salen de las mismas funciones (con plantillas), no están escritas a mano.

**La pantalla** (`public/adopcion.js`, pestaña «Adopción», la primera y la que abre si nadie pidió otra): el embudo,
las que no quisieron, el gasto de IA contra el tope y si las respuestas salen de la IA o de plantillas; la lista de
familias; su conversación en el teléfono simulado con una caja para contestar como la familia y frases de ejemplo; qué
entendió el agente, qué contestó, quién lo escribió y qué agente; y los botones «Cargar familias de ejemplo», «Pagó el
cobro de prueba» y «Siguiente paso del agente». La pestaña solo aparece si `/api/config` trae `ia` (el Worker de
Cloudflare no tiene estas rutas). No toca `styles.css` ni el texto de los demás archivos: usa las clases que ya existen
y un `<style>` chico dentro de su `<main>` con las variables de siempre.

## Grok

**Qué hace.** Cuando una familia contesta por WhatsApp durante la activación de CoDi («no me sale», «tengo
Banorte pero no veo la opción», «¿es seguro?»), `POST /api/activacion/respuesta` con `{texto, banco?}` devuelve lo
mismo que `/api/activacion` (`paso`, `banco`, `mensaje`, `cobroPruebaMXN`) más `interpretacion` (`{banco, paso,
duda, intencion}`) y `fuente` (`"grok"` o `"plantilla"`). `banco` es opcional: el banco que ya dijo antes.

1. Reglas primero: si `identificar_banco` reconoce el banco, no se llama a interpretar.
2. Si no, Grok interpreta (`ia/adopcion.py`, `interpretar`): `banco` es un nombre de `BANCOS_CODI` o `null`,
   `paso` es el número 1 a 4 de `PASOS_ACTIVAR` donde se atoró, o `null`; `intencion` es `dice_banco`,
   `atorado`, `duda`, `no_quiere` u `otro`. Todo con JSON Schema estricto y vuelto a validar en el código.
3. El código decide qué sigue (activar con cobro de prueba, alternativa o preguntar el banco), igual que
   `responder_banco`. Grok solo redacta el mensaje (`redactar`), corto, en español de México, de tú.

Cliente: `ia/grok.py`, `urllib`, `POST {GROK_BASE}/chat/completions` (por omisión `https://api.x.ai/v1`),
`Authorization: Bearer`, `response_format: json_schema`, 400 tokens de salida, 8 s de tiempo límite y un solo
intento. Modelo y precios por entorno, desde el contexto de CDK (`infra/cdk.json`): `grokModelo` → `GROK_MODELO`
(`grok-4.3`), `grokUsdMEntrada` → `GROK_USD_M_ENTRADA` (1.25 USD por millón), `grokUsdMSalida` →
`GROK_USD_M_SALIDA` (2.50), `grokTopeUsd` → `GROK_TOPE_USD` (25). Un precio inválido apaga la IA.

**Qué nunca hace** (cada regla con su prueba en `tests/test_ia_adopcion.py`, `tests/test_hallazgo_filtro_mensaje.py`
y `tests/test_ia_gasto.py`):

- Montos, CLABE, folios, ligas, teléfonos y nombres no salen del modelo. Escribe `{monto}`, `{liga}` y
  `{colegio}` y el código los llena (`{monto}` solo si hay cobro de prueba). El mensaje se normaliza con NFKC
  (un `＄` o `１５０` de ancho completo cuenta como `$` o `150`) y se descarta, y va la plantilla, si trae `$`, una
  moneda («pesos», «MXN»…), una URL, cualquier `palabra.tld` con TLD de 2 o más letras pegado al punto
  (`bit.ly`, `wa.me`, `app.Luego`; el punto final de una frase seguido de espacio sí pasa), una `/` pegada a
  letras o dígitos, un correo, 2 o más dígitos seguidos (aunque vayan con espacio, coma, punto o guion; los pasos
  se dicen «primero», «luego» o con un dígito suelto), un marcador que no le toca o llaves sueltas.
- No recibe datos personales: del texto de la familia se enmascaran ligas, correos y 4 o más dígitos (también
  separados) antes de mandarlo, y nunca van nombre, celular, CLABE ni el nombre del colegio. Si la familia escribe
  su propio nombre en letras, ese sí viaja (no hay forma fiable de detectarlo).
- No tumba al agente: sin llave, con el tope alcanzado, con error HTTP, tiempo límite, red caída, JSON roto o
  fuera del catálogo, la respuesta es la del respaldo sin modelo (`fuente: "plantilla"`; ver [Adopción](#adopción)):
  igual que `responder_banco` cuando el texto trae solo un banco de la lista.
- No pasa del tope (abajo).

**La llave.** Va en el secreto que ya existe, `inscrito/pey`, como `grokApiKey` (la Lambda la ve como
`GROK_API_KEY` y solo la lee de ahí; una variable de entorno con ese nombre se ignora). Se carga con el script de
[Desplegar](#desplegar). `/api/config` nunca la muestra.

**El gasto.** `ia/gasto.py` guarda un item en la tabla (`pk = ia#gasto`, `sk = grok`, `microUSD`, `llamadas`).
Antes de cada llamada aparta lo más que puede costar (entrada estimada a 1 token cada 2 bytes + 4,000 tokens de
salida, unos US$0.011) con una sola escritura `ADD` condicional a `microUSD <= tope − reserva`: si no cabe, no se
llama. Al volver ajusta a lo real con los tokens que reporta la respuesta (`usage`; la salida cuenta razonamiento)
× precio. Sin tokens reportados (tiempo límite) se queda la reserva; con error HTTP sin `usage`, cero. Dos Lambdas
a la vez no pueden tomar el mismo hueco. La Lambda usa solo `GetItem` y `UpdateItem`, que ya tenía; la «Alarma»
no tiene `UpdateItem`.

Se lee en `GET /api/config` → `ia: {configurada, modelo, gastoUSD, topeUSD}`, o directo:

```bash
aws dynamodb get-item --table-name <Tabla> --key '{"pk":{"S":"ia#gasto"},"sk":{"S":"grok"}}'   # microUSD / 1e6 = USD
```

Para empezar de cero (al recargar créditos) se borra ese item. Para subir o bajar el tope:
`-c grokTopeUsd=…` al desplegar. El tope cuenta lo que este stack gasta, no el saldo de la cuenta de xAI.

**Probarlo con la llave real** (no se hizo: no hay llave en este entorno y está prohibido llamar al API):
desplegar, cargar `grokApiKey` y mandar unas respuestas por `POST /api/activacion/respuesta`. Cada respuesta hace
1 o 2 llamadas; cada solicitud pesa 1.8 a 2.3 KB (unos 500 a 700 tokens de entrada) y el modelo escribe 50 a 150
tokens: unos US$0.001 por llamada con los precios por omisión, más los tokens de razonamiento si el modelo los
cobra (no se sabe sin llamarlo). El peor caso por llamada es la reserva, unos US$0.011. Diez respuestas: entre
US$0.02 y, en el peor caso, US$0.23. Verificar el precio real de `grok-4.3` en la consola de xAI y ajustarlo con
`-c grokUsdMEntrada=… -c grokUsdMSalida=…`.
