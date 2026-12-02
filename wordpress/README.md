# Paga con CoDi · plugin de WordPress para sitios de colegios

Entregable del **bounty WordPress de pey** (Hackatón México 2026). El colegio pone un botón «Paga con CoDi» en
su sitio WordPress; la familia escribe su celular y le llega el cobro CoDi a la app de su banco (o escanea un
QR). Cuando paga, el sitio marca el pedido como pagado solo. Sin comisión de tarjeta: el dinero cae directo en
la CLABE del colegio, en su propia cuenta de pey.

Requisito técnico publicado del bounty: **AWS CDK + Lambda y API Gateway en Python + DynamoDB**. El texto del
Reto y el contrato de cesión aún no están publicados; lo que se supuso está en [Supuestos](#supuestos).

## Qué es el entregable

**Esta carpeta, `wordpress/`, y nada más.** Si el plugin gana, lo que se cede a pey (Reglas §15.4) es lo que
está aquí; sobre lo que el plugin necesite para funcionar, pey recibe licencia perpetua (§15.8). Por eso el
plugin no vive dentro de Inscrito (`aws/`, `src/`) ni depende de él:

- tiene su propio backend (`aws/`), su propio cliente de pey, su propia firma de webhooks, su propia tabla de
  DynamoDB y su propio stack de CDK (`PagaConCodi`);
- no importa nada de Inscrito, y Inscrito no importa nada de aquí. Hay una prueba en cada lado que falla si
  eso cambia: `wordpress/aws/tests/test_separable.py` y `aws/tests/test_separable.py`. En PHP,
  `codigo_sin_eval_sin_otros_dominios_y_sin_inscrito` revisa que el plugin ni lo mencione.

Lo que **no** es del equipo ni se cede, porque es de terceros:

| Qué | De quién | Licencia o condición |
|---|---|---|
| API de pey (`api.pey.mx`) | pey | servicio de pey; cada colegio usa su propia cuenta y sus llaves |
| Standard Webhooks (formato de firma) | especificación pública (standardwebhooks.com) | especificación; la verificación está escrita por el equipo, sin su código |
| WordPress (la plataforma del plugin) | WordPress.org | GPL-2.0-or-later; por eso el plugin también es GPL-2.0-or-later |
| WooCommerce (solo si está activo: la pasarela) | Automattic | GPL-3.0-or-later según el `license.txt` de la 11.3.1 («either version 3 of the License, or (at your option) any later version»); el plugin solo usa su API pública y, al ser GPL-2.0-or-later, es compatible con GPL-3.0 |
| `qrcode-generator` 2.0.4 (dibuja el QR en el navegador), copiado sin cambios en `plugin/paga-con-codi/assets/vendor/` | Kazuhiko Arase | MIT (compatible con GPL), con su aviso en `LICENSE` |
| `aws-cdk-lib` y `constructs` (solo para sintetizar el stack) | AWS | Apache-2.0 |
| `boto3` (viene en el runtime de Lambda; también lo usa `infra/alta_sitio.py`) | AWS | Apache-2.0 |
| Python 3.12 (biblioteca estándar) | Python Software Foundation | PSF-2.0 |

El código de Lambda (`aws/cobros/`) usa solo la biblioteca estándar de Python: no lleva dependencias empacadas.
El plugin no tiene dependencias de Composer. CoDi es marca de Banco de México. **Paga con CoDi no es un producto
oficial de pey ni de Banco de México**, y lo dice en su encabezado, en Ajustes, en la pasarela y bajo el botón.

## Qué hay aquí

```
aws/cobros/app.py        la Lambda: POST /cobros · GET /cobros/{id} · POST /webhooks/pey/{sitioId}, auth del sitio,
                         idempotencia por webhook-id, monto comparado y aviso firmado al sitio
aws/cobros/pey.py        cliente de la API de pey (push, QR, estado, webhook), validaciones y enmascarado del celular
aws/cobros/firma.py      firma Standard Webhooks (la de pey y la del aviso al sitio)
aws/cobros/tabla.py      DynamoDB (pk + TTL) y la misma interfaz en memoria para las pruebas
aws/infra/               stack CDK «PagaConCodi» (HTTP API, Lambda arm64, DynamoDB con TTL, permiso a paga-con-codi/*)
                         y alta_sitio.py (alta de un colegio: secreto + item, con --aplicar)
aws/tests/               pruebas sin red ni AWS: cobros y alta (18), separable (1) y synth del stack (2)
aws/check.sh             pruebas + cdk synth (no despliega)
plugin/paga-con-codi/    el plugin PHP (lo que va en el zip)
  paga-con-codi.php      encabezado, arranque, activación (tablas, cron), WooCommerce (HPOS y checkout de bloques)
  includes/              logica (pura: firma, montos, celular, peticiones, botón firmado, aviso) · almacen ($wpdb)
                         · backend (única salida HTTP) · ajustes · cobros (REST y confirmación) · formulario
                         (shortcode, bloque, pantalla) · pasarela (WC_Payment_Gateway) · bloques-wc · limite
  assets/                JS sin compilar (pantalla, bloque, pasarela en bloques), CSS mínimo, qrcode-generator
  languages/             paga-con-codi.pot (para traducir)
  readme.txt · uninstall.php
plugin/tests/            pruebas de PHP sin WordPress: dobles mínimos (bootstrap.php) y 38 pruebas
plugin/check.sh          php -l a todo + pruebas (usa el php del PATH o PHP="…")
pruebas-wp/              banco de pruebas en un WordPress real con Docker (no se entrega; ver «Probado en un WordPress de verdad»)
empacar.sh               arma paga-con-codi.zip reproducible fuera del repo
```

## Cómo funciona

1. El sitio llama `POST /cobros` con `X-Sitio` y `Authorization: Bearer <llave del sitio>` y
   `{pedido, monto, concepto, celular?}`. Con celular → push CoDi; sin celular → QR.
2. pey avisa el pago a `/webhooks/pey/{sitioId}` (firma verificada, idempotente por `webhook-id`, monto
   comparado contra el cobro). La Lambda marca el cobro PAGADO y avisa al sitio con la misma firma.
3. Respaldo: el plugin consulta `GET /cobros/{id}`; si el cobro venció, la Lambda le pregunta a pey (pey no
   avisa cuando un push se rechaza o vence). Si pey lo reporta pagado sin monto o con otro monto, queda REVISAR.

Cada colegio es titular de su cuenta de pey: sus llaves viven en Secrets Manager (`paga-con-codi/<sitio>`:
`peyApiKey`, `peyWebhookSecret`, `bankAccountId`, `avisoSecreto`); en DynamoDB solo el SHA-256 de la llave del
sitio. El celular se guarda enmascarado.

### El plugin

- **Ajustes → Paga con CoDi:** URL del backend (`UrlApi`), identificador del sitio, llave del sitio, secreto del
  aviso, quién cobra y la liga al aviso de privacidad. Las dos llaves van en campos de contraseña, se muestran
  como «guardada» y, si se dejan vacías, se conservan. Pasa por `options.php` (nonce y `manage_options`) y
  `sanear()` vuelve a revisar la capacidad y valida cada campo.
- **Shortcode y bloque:** `[paga_con_codi monto="4850" concepto="Inscripción 2027"]` o el bloque «Paga con
  CoDi». La pantalla dice quién cobra, cuánto y el concepto; la familia escribe su celular (con el aviso corto de
  privacidad y la liga al del colegio) y marca «Quiero recibir en la app de mi banco la solicitud de cobro CoDi
  de … por … concepto …». Sin esa casilla no se manda nada (Reglas §7.3). O elige «Prefiero ver el QR». El monto y
  el concepto viajan al navegador solo dentro de un token firmado con una llave aleatoria del sitio: el navegador
  no puede cambiarlos.
- **Pasarela de WooCommerce** (solo con WooCommerce activo y la tienda en MXN): al elegirla, la familia pasa a la
  página de pago del pedido con la misma pantalla; el monto es el total del pedido leído en el servidor. Al
  confirmarse, `payment_complete` pasa el pedido a «procesando» (o «completado» si es virtual o descargable). Si
  el monto no coincide con el cobro o con el total, el pedido queda «en espera» con una nota. Declara
  compatibilidad con HPOS y con el checkout de bloques.
- **Confirmación:** `POST /wp-json/paga-con-codi/v1/aviso` verifica la firma Standard Webhooks (la de
  `aws/cobros/firma.py`) y la antigüedad (5 min), es idempotente por `webhook-id` y compara el monto contra el
  cobro guardado y el pedido. Respaldo: mientras la familia mira la pantalla, el navegador consulta
  `GET /wp-json/paga-con-codi/v1/cobros/{id}` (con nonce) y el sitio pregunta al backend (máximo una vez cada 4 s
  por cobro); la llave del sitio nunca llega al navegador. Además, el cron revisa cada 5 minutos los cobros
  pendientes de los dos últimos días.
- **Límite:** 3 solicitudes por celular por hora y 20 por IP cada 10 minutos, para que nadie use el formulario
  para mandar cobros en ráfaga a un celular ajeno.

## Instalar el zip

```bash
wordpress/empacar.sh            # → ~/.cache/paga-con-codi/paga-con-codi.zip (o: wordpress/empacar.sh <carpeta>)
```

En WordPress: **Plugins → Añadir nuevo → Subir plugin →** `paga-con-codi.zip` **→ Instalar ahora → Activar**. Al
activar crea dos tablas (`<prefijo>paga_con_codi_cobros` y `<prefijo>paga_con_codi_avisos`) y el cron de 5 min.
Al **desinstalar** (no al desactivar) borra sus opciones, sus transients, el cron y las dos tablas; los pedidos de
WooCommerce y sus notas se quedan.

## Configurar un sitio de punta a punta

1. **Desplegar `PagaConCodi`** (una vez por cuenta de AWS; lo hace quien opera el backend):
   ```bash
   wordpress/aws/check.sh
   cd wordpress/aws/infra
   export JSII_RUNTIME_PACKAGE_CACHE=disabled
   npx -y aws-cdk@2 deploy PagaConCodi --app "$HOME/.cache/inscrito-venv/bin/python app.py"
   ```
   Salidas: `UrlApi` (la URL del backend) y `Tabla`.
2. **Dar de alta el sitio y cargar su secreto** (con `boto3` en el venv y una sesión de AWS de esa cuenta):
   ```bash
   "$HOME/.cache/inscrito-venv/bin/pip" install -q boto3      # el venv no lo trae; nada global
   cd wordpress/aws/infra
   "$HOME/.cache/inscrito-venv/bin/python" alta_sitio.py colegio-ejemplo \
       --aviso-url https://colegio.example/wp-json/paga-con-codi/v1/aviso --tabla <Tabla>          # plan
   "$HOME/.cache/inscrito-venv/bin/python" alta_sitio.py colegio-ejemplo \
       --aviso-url https://colegio.example/wp-json/paga-con-codi/v1/aviso --tabla <Tabla> --aplicar
   ```
   Con `--aplicar` genera la llave del sitio y el secreto del aviso, pregunta sin mostrarlas las llaves de pey
   **del colegio** (`peyApiKey`, `peyWebhookSecret`, `bankAccountId`; Enter deja una vacía para cargarla después),
   crea el secreto `paga-con-codi/colegio-ejemplo` y el item `sitio#colegio-ejemplo` (solo el SHA-256 de la
   llave), e imprime una sola vez la llave del sitio y el secreto del aviso.
3. **Registrar el webhook en pey**, en la cuenta del colegio: `<UrlApi>/webhooks/pey/colegio-ejemplo`. El
   secreto `whsec_…` que dé pey va en `peyWebhookSecret` del secreto del sitio.
4. **En WordPress, Ajustes → Paga con CoDi:** pegar los cuatro datos (URL del backend = `UrlApi`, identificador
   del sitio = `colegio-ejemplo`, llave del sitio, secreto del aviso), escribir quién cobra (el titular de la
   cuenta de pey del colegio) y la liga al aviso de privacidad. Guardar.
5. Poner `[paga_con_codi monto="…" concepto="…"]` o el bloque en una página, o activar la pasarela en
   WooCommerce → Ajustes → Pagos → Paga con CoDi.

## Probar

```bash
wordpress/aws/check.sh      # backend: pruebas + cdk synth (usa el venv de aws/check.sh; nada global)
wordpress/plugin/check.sh   # plugin: php -l a todo + 38 pruebas sin WordPress
wordpress/pruebas-wp/correr.sh  # el zip en un WordPress de verdad (Docker), con WooCommerce: 15 comprobaciones
```

`plugin/check.sh` usa el `php` del PATH. En el servidor no hay `php`: sin él dice «SIN PHP» y sale con 2. Para
correrlo sin instalar nada, con Docker: `PHP="docker run --rm -v $PWD:$PWD -w $PWD php:7.4-cli php" wordpress/plugin/check.sh`
(desde la raíz del repo). Así se corrió con PHP 8.3.37: 38 de 38 (en el hito 5, con PHP 7.4.33 y 8.3.37: 36 de 36).

El vector de firma `plugin/tests/vector-firma.json` (ficticio) lo comprueban las dos pruebas: la de Python
(`test_aviso_al_sitio_da_la_misma_firma_que_verifica_el_plugin_php`) y la de PHP
(`firma_del_aviso_igual_que_firma_py`). Si una de las dos firmas cambia, una falla.

## Probado en un WordPress de verdad (`pruebas-wp/`)

`pruebas-wp/` es el banco de pruebas: **no va en el zip ni se cede**. `pruebas-wp/correr.sh` levanta con Docker
(proyecto `pcc-prueba`, todo en `127.0.0.1`) WordPress (imagen oficial, PHP 8.3), MariaDB 11.4 y wp-cli; baja
WooCommerce de WordPress.org; sirve **el mismo código de `aws/cobros/`** detrás de un servidor HTTPS mínimo con la
tabla en memoria y un **pey falso** (`pruebas-wp/backend/servidor.py`; da de alta el sitio con `armar_alta()` de
`infra/alta_sitio.py`); instala el zip de `empacar.sh` con `wp plugin install`; corre 15 comprobaciones con
Chrome sin ventana (Playwright) y wp-cli; imprime «N de M» y baja todo con `docker compose down -v`. Cero
llamadas a pey y cero AWS. Capturas en `pruebas-wp/capturas/` (ignoradas por git).

Probado así (2-dic-2026): WordPress 7.1.5, WooCommerce 11.3.1, PHP 8.3.37 (Apache 2.4.71), MariaDB 11.4.14,
tema Twenty Twenty-Five 1.5: zip, tablas con `dbDelta`, Ajustes por `options.php`, shortcode, bloque, REST con
nonce real, aviso firmado por Apache, consulta de respaldo, cron, límite, checkout clásico y de bloques, HPOS
encendido y apagado, enlaces simples (`?rest_route=`), sin WooCommerce, 390 px y `uninstall.php`.

Dos cosas del banco que en producción no hacen falta: `pruebas-wp/mu-plugin/pcc-banco.php` deja que
`wp_safe_remote_request` llegue al host `backend` (IP privada de Docker) y confíe en la CA de prueba; y wp-cli
corre con `memory_limit=512M` porque WooCommerce 11 con wp-cli ya pasa de 128M (127 MB sin el plugin, 129 MB con él).

## Lo que sigue sin probar

- el camino con pey de verdad y el backend desplegado en AWS (API Gateway, Lambda, DynamoDB, Secrets Manager):
  el banco usa un pey falso y la tabla en memoria;
- PHP 7.4 y WordPress 6.0 a 6.8 dentro de un WordPress real (las pruebas de PHP sí corren en 7.4), MySQL (solo
  MariaDB), Nginx, multisitio, el sitio en otro idioma, cachés de página y WAF;
- el cron de WordPress disparado por visitas (en el banco `DISABLE_WP_CRON` y se corre con `wp cron event run`).

Con caché de página completa, el nonce de la página caduca (12 a 24 h) y la ruta responde 403 «La página
caducó»; la página del botón debe excluirse de la caché.

## Supuestos

Sin el texto del Reto ni el contrato de cesión, se supuso:

- que el entregable es el plugin más su backend en AWS (CDK, Lambda en Python, API Gateway, DynamoDB) y que el
  plugin puede depender de un backend que despliega cada operador;
- que basta GPL-2.0-or-later para el plugin (la licencia de WordPress) y que el backend queda bajo la licencia
  del repo;
- que WooCommerce es opcional (la pasarela solo aparece si está activo) y que la tienda cobra en MXN;
- que un pedido de WooCommerce se cobra completo en un solo cobro CoDi (sin pagos parciales);
- que el plugin no da de alta CLABEs ni cuentas de pey: cada colegio trae su cuenta y sus llaves.

## No se ha desplegado

El stack `PagaConCodi` no existe en ninguna cuenta. Lo despliega la gerencia cuando el plugin pase la revisión.
