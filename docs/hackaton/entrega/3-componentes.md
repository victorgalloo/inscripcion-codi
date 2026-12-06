# Entrega · 3 · Declaración de componentes previos y de terceros

Borrador 1 · 1-dic-2026. Regla §9: se declara qué existía antes del 14-nov y qué es de terceros; lo que no se
declara se presume hecho en el hackatón, y si resulta falso descalifica. Por eso esta lista peca de larga. Lo que va
entre ⟦ ⟧ depende de algo que todavía no pasa.

<!-- inicio -->
**Hecho durante el hackatón.** Todo el código del repositorio. El primer commit es del 14 de noviembre de 2026, día del arranque, y el historial público muestra cada avance desde entonces: el cliente del API de pey, los webhooks firmados, la conciliación, los vencimientos, los tres agentes (adopción, cobranza y facturación), la puerta para agentes de IA con `HTTP 402`, el tablero y la demo.

**Componentes propios que ya existían.** Ninguno entra en lo entregado. El equipo trabaja en SuperLeads, una empresa que opera admisiones para instituciones educativas; de ahí viene el conocimiento del proceso de inscripción y cobranza de un colegio. No se usa código ni datos de SuperLeads: el tablero, el chat y las familias de la demo se hicieron para este proyecto y son ficticios.

**Componentes de terceros.**

- **API de pey** (CoDi): cobros por push y por QR, consulta de transacciones y webhooks.
- **AWS** (CDK, Lambda, API Gateway, DynamoDB, S3, CloudFront, Secrets Manager y EventBridge): donde corre la demo pública, en Python.
- **Cloudflare Workers**: pone los nombres de la demo (hackathoncodi.superleads.mx) frente a AWS. La primera versión, en TypeScript con Durable Objects, también corre ahí.
- **ntfy** (servidores públicos ntfy.sh en AWS y ntfy.envs.net en la primera versión): avisos al celular del colegio.
- **qrcode-generator** (licencia MIT): dibuja el QR en pantalla.
- **cryptography**, **boto3** y **aws-cdk-lib**: bibliotecas de la versión en Python.
- **Standard Webhooks**: la especificación con la que se verifican las firmas; la verificación está escrita por el equipo.
- **WhatsApp Flows** (Meta): el formulario de «Cobrar a un contacto» sigue ese formato. En la demo el chat es simulado; no se envían mensajes reales.
- **x402**: el flujo `HTTP 402` está inspirado en ese patrón; no usa su código ni mueve criptomonedas.
- **API de Grok** (xAI), apagada en la demo: el código puede usarla para redactar los mensajes del agente de adopción (montos, cuentas y ligas nunca salen del modelo); sin llave, el agente usa plantillas escritas por el equipo.
- **Lista de bancos con CoDi y pasos de activación**: los que publica Banxico en codi.org.mx.
- **Asistentes de IA para programar** (Claude Code, Kiro y Grok Build): se usaron para escribir y revisar código, con pruebas automáticas en cada cambio.

**Otros concursos.** El proyecto no se ha presentado en ningún otro programa o concurso.

**Marcas.** CoDi es marca de Banco de México. Inscrito no es un producto oficial de pey ni de Banco de México.
<!-- fin -->

## Antes de enviar

| Punto | Qué falta saber |
|---|---|
| Dónde corre | Resuelto el 4-dic: la demo que se entrega es la de AWS (publicada el 1-dic, nombre propio desde el 2-dic); Cloudflare queda por los nombres y la primera versión |
| Grok | Resuelto el 6-dic: la API no tiene saldo (el crédito del hackatón es de los productos de Grok), así que se declara apagada; Grok Build sí se usó para revisar código (1-dic) |
| Asistentes de IA | Confirmado por Victor el 1-dic: se declaran Claude Code y Kiro |
| Otros concursos | Confirmado por Victor el 1-dic: no está en ningún otro |
| SuperLeads | Confirmado por Victor el 1-dic: se nombra |
| Plugin de WordPress | Si se inscribe al bounty, va en su propia entrega con su propia declaración |
