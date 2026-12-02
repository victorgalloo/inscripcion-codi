=== Paga con CoDi ===
Contributors: superleads
Tags: codi, pagos, woocommerce, colegios, mexico
Requires at least: 6.0
Tested up to: 6.7
Requires PHP: 7.4
Stable tag: 0.1.0
License: GPLv2 or later
License URI: https://www.gnu.org/licenses/gpl-2.0.html

Cobra inscripciones y colegiaturas con CoDi desde tu sitio: la familia recibe la solicitud de cobro en la app de su banco o paga con QR.

== Description ==

Paga con CoDi pone en tu sitio de WordPress un botón para cobrar con CoDi, pensado para colegios:

* La familia escribe su celular y recibe la solicitud de cobro CoDi en la app de su banco, o elige ver el QR.
* Antes de mandar la solicitud, la pantalla dice quién cobra, cuánto y por qué concepto, y la familia marca que quiere recibirla.
* Cuando paga, el sitio se entera solo (aviso firmado) y, en WooCommerce, el pedido pasa a «procesando» o «completado».
* Sin comisión de tarjeta: el dinero cae directo en la CLABE del colegio, en su propia cuenta de pey.

Dos formas de cobrar, con el mismo backend:

* **Shortcode o bloque:** `[paga_con_codi monto="4850" concepto="Inscripción 2027"]`, o el bloque «Paga con CoDi».
* **Pasarela de WooCommerce** (solo si WooCommerce está activo; checkout clásico y de bloques).

El monto y el concepto salen siempre del servidor: del shortcode o bloque (firmados) o del total del pedido.

**Paga con CoDi no es un producto oficial de pey ni de Banco de México.** CoDi es marca de Banco de México.

== Servicios externos ==

El plugin solo habla con **el backend que tú configuras** en Ajustes → Paga con CoDi (la URL `UrlApi` del stack
de AWS «PagaConCodi», que despliega el propio colegio). El navegador de la familia solo habla con tu sitio.

* Qué se manda al backend: el identificador de tu sitio y su llave, el pedido, el monto, el concepto y, si la familia lo pide, su celular.
* Cuándo: cuando la familia pide la solicitud de cobro o el QR, mientras espera la confirmación y cada 5 minutos para los cobros pendientes de los dos últimos días.
* El backend, a su vez, usa la API de pey (api.pey.mx) con la cuenta de pey del colegio. Términos y privacidad de pey: https://pey.mx

El celular se guarda enmascarado (solo los dos últimos dígitos) en el sitio y en el backend.

== Installation ==

1. Despliega el backend «PagaConCodi» (AWS CDK) y da de alta tu sitio (ver `wordpress/README.md` del repositorio).
2. En WordPress: Plugins → Añadir nuevo → Subir plugin → `paga-con-codi.zip` → Activar.
3. Ajustes → Paga con CoDi: pega la URL del backend, el identificador del sitio, la llave del sitio y el secreto del aviso. Escribe quién cobra y la liga a tu aviso de privacidad.
4. Pon el shortcode o el bloque en una página, o activa la pasarela en WooCommerce → Ajustes → Pagos.

== Frequently Asked Questions ==

= ¿Necesito una cuenta de pey? =

Sí. Cada colegio es titular de su propia cuenta de pey y de su CLABE; el plugin nunca concentra fondos.

= ¿Qué pasa si la familia cierra la página? =

El backend avisa al sitio cuando llega el pago. Si ese aviso no llega, el sitio pregunta cada 5 minutos por los cobros pendientes.

= ¿Qué pasa si el monto pagado no coincide? =

El cobro queda «por revisar» y el pedido de WooCommerce pasa a «en espera» con una nota. Nada se marca pagado.

== Changelog ==

= 0.1.0 =
* Primera versión: shortcode, bloque, pasarela de WooCommerce, aviso firmado y consulta de respaldo.

== Créditos ==

El QR se dibuja con qrcode-generator de Kazuhiko Arase (licencia MIT), incluido sin cambios en `assets/vendor/qrcode-generator/`.
