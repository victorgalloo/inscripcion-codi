# Entrega · 2 · Instrucciones para probar el proyecto (máximo 1000 palabras)

Borrador 2 · 4-dic-2026. Solo cuenta lo que está entre las dos marcas. Desde el 4-dic las instrucciones apuntan a la
demo de AWS (la que se entrega) y cada paso se corrió ahí, con clics en navegador (A a D) y con `curl` (E). Lo que va
entre ⟦ ⟧ falta. El borrador 1 (demo de Cloudflare) está en el historial de git.

<!-- inicio -->
**Demo:** https://hackathoncodi.superleads.mx
**Panel del colegio:** https://hackathoncodibackend.superleads.mx
No pide registro. Todos los datos son ficticios y la demo no mueve dinero: el WhatsApp y la app del banco son simulados en pantalla. El cobro real con CoDi está en el video y en la parte F.

Arriba hay cuatro pestañas. El orden que recomendamos:

**A. Adopción: que las familias se registren en CoDi (pestaña «Adopción», 2 minutos)**

1. Ya aparecen seis familias de ejemplo y, arriba, el embudo: contactadas → activando CoDi → registradas en CoDi → primer cobro. Si no aparecen, toca **Cargar familias de ejemplo**.
2. Elige **Familia Ibarra** (Activando CoDi, se atoró en un paso) y toca **¿Es seguro?**. Contesta el agente de soporte; a la derecha se ve qué entendió (intención, banco, paso, duda) y quién lo escribió.
3. Toca **Pagó el cobro de prueba**. La familia pasa a **Registrada en CoDi** y el agente le pregunta si quiere recibir su colegiatura como solicitud CoDi. Toca **Sí**: queda anotado su consentimiento. **Ya no quiero** lo retira.
4. Elige **Familia Quintero** y escribe tu propia frase, por ejemplo «no me sale el paso 2 en BBVA». El agente reconoce el banco y le manda la guía de ese banco.
5. **Siguiente paso del agente** corre el seguimiento (recordatorio, cambio de agente).

**B. Cobranza (pestaña «Colegiaturas», 2 minutos)**

Cada toque de **⏩ Adelantar al siguiente paso** corre el siguiente paso del calendario.

1. **Mateo** dice **Sin CoDi · solo mensajes**: adelanta y el agente de adopción le manda la guía. Toca **La familia activó CoDi**: sin su sí sigue con solo mensajes. Toca **La familia dice que sí al cobro por CoDi** y su calendario cambia a push CoDi.
2. Con **Sofía** adelanta: aviso tres días antes, aviso de víspera y, el día de pago a las 9:00, **push CoDi + WhatsApp**. Toca **La familia acepta en su banco**: queda pagada y el resumen suma lo cobrado, con comisión $0.
3. Con otra familia no aceptes y sigue adelantando: push nuevo a las 18:00, push y QR al día siguiente, liga de pago al día 3 y, al día 5, el caso pasa al colegio.

**C. Inscripción en el chat (pestaña «Inscripción», 1 minuto)**

1. Toca las respuestas de la familia hasta confirmar el monto.
2. Abre la notificación del banco y toca **Aceptar**.
3. La tarjeta pasa a **Inscrito · Pagado**. En «Eventos del servidor» se ve la cadena: `Webhook … firma ✓ · monto y ref ✓ · conciliado`, la factura timbrada y los avisos al colegio y a la familia.

La pestaña **Cobrar a un contacto** hace lo mismo para cualquier cobro del colegio desde un formulario.

**D. El panel del colegio (1 minuto)**

En https://hackathoncodibackend.superleads.mx se ve al equipo de agentes (campaña, seguimiento, soporte, cobranza, conciliación, facturación y admisiones) con su estado, y a las familias en un tablero por etapa. Los botones de **Mueve la demostración** hacen que una familia conteste, se atore, llegue el día de la colegiatura o entre un pago.

**E. Cuando quien inscribe es un agente de IA (terminal, 1 minuto)**

```bash
DEMO=https://hackathoncodi.superleads.mx
UA='User-Agent: Mozilla/5.0'

# 1. La oferta del colegio, legible por agentes
curl -s -H "$UA" $DEMO/agente/oferta.json

# 2. Pedir el lugar: responde 402 con el cobro CoDi en pesos
curl -s -i -H "$UA" -X POST $DEMO/api/agente/apartar \
  -H 'Content-Type: application/json' -d '{"programa":"1-primaria"}'

# 3. En la demo, la aprobación de la familia en su banco se simula así
curl -s -H "$UA" -X POST $DEMO/api/demo/aceptar \
  -H 'Content-Type: application/json' -d '{"payment_token":"<payment_token del paso 2>"}'

# 4. Consultar otra vez: responde 200 con "status": "inscrito"
curl -s -i -H "$UA" $DEMO/api/agente/apartar/<payment_token>
```

**F. El cobro real**

El 7 de diciembre Inscrito cobró de verdad contra `api.pey.mx` (producción): un push CoDi de $0.01, aceptado en la app del banco y conciliado solo, en la cuenta de pruebas que publica pey. El servicio conectado al API real no se deja abierto al público porque mueve dinero de verdad.

El video muestra ese cobro de punta a punta: `POST /codi/pn`, la solicitud en la app del banco, el webhook firmado y el pago conciliado con su clave de rastreo.

**Bounty WordPress**

Inscribimos al bounty de WordPress el plugin «Paga con CoDi». El entregable del bounty es solo la carpeta `wordpress/` del repositorio (rama `hackaton-aws`): el plugin y su backend propio (stack `PagaConCodi`, AWS CDK, Lambda y API Gateway en Python, DynamoDB), separado de Inscrito.

**G. Revisar el código**

Repositorio: https://github.com/victorgalloo/inscripcion-codi, rama `hackaton-aws` (Python 3.12, AWS CDK).

```bash
bash aws/check.sh    # pruebas + cdk synth del stack
```

Dónde mirar, en `aws/inscrito/`:

- `pagos/`: cliente del API de pey (push, QR y consulta de transacción).
- `webhooks.py` y `conciliacion.py`: firma, repetidos y comparación de monto y referencia.
- `vencimiento.py`: qué pasa cuando un cobro vence o se rechaza.
- `activacion.py` y `embudo.py`: agentes de adopción. `cobranza.py`: agente de cobranza. `facturador.py`: agente de facturación.
- `agente.py`: la oferta para agentes y el flujo 402.

**Qué es real y qué es simulado en la demo**

| Pieza | Estado |
|---|---|
| Servidor, panel, webhooks firmados, conciliación, vencimientos y calendario de cobranza | Real (AWS Lambda y DynamoDB) |
| Aviso al celular del colegio | Real |
| Cobro CoDi en la demo pública | Simulado: un proveedor de pruebas genera el cobro y el webhook firmado |
| WhatsApp y app del banco | Simulados en pantalla |
| Mensajes de los agentes | Respuestas preparadas; los montos y ligas nunca los escribe un modelo |
| Factura | Lógica real; timbrado simulado, sin validez fiscal |
| Colegio, familias, montos y celulares | Ficticios |
<!-- fin -->

## Comprobado el 1-dic en local (rama `hackaton`, commit 36d86c5)

| Parte | Qué se corrió | Resultado |
|---|---|---|
| A | cargar familias → adelantar ×2 → activar CoDi → adelantar ×3 → aceptar | Pasos `adopcion`, `aviso_previo`, `aviso_vispera`, `cobro_dia`, `reintento_tarde`; pago conciliado; resumen 1 de 3 pagadas, $4,700 cobrados. Por API, no con clics en el navegador |
| B | lead → cobro push → aceptar | `Inscrito · Pagado`, webhook con firma, factura timbrada (simulada), dos avisos con HTTP 200 |
| D | apartar → consultar → aceptar → consultar | 402 → 402 → 200 → 200 con `status: inscrito` |
| F | `npm run check` | 130 pruebas en verde |
| C, E | — | Sin correr: C no se tocó; E no existe todavía |
| Demo pública (1-dic, 22:14, commit b012898) | `GET /`, `/api/config`, `/llms.txt`, `/agente/oferta.json`; parte D completa | 200 en las cuatro; dice «Inscrito» y trae la pestaña Colegiaturas; D: 402 → aceptar 200 → 200 con `status: inscrito`. A, B y C no se corrieron en la pública |

## Comprobado el 4-dic en la demo de AWS (https://hackathoncodi.superleads.mx, publicada en `0880afa`)

| Parte | Qué se corrió | Resultado |
|---|---|---|
| A | Navegador a 1440 px: Ibarra → «¿Es seguro?» → «Pagó el cobro de prueba» → «Sí»; Quintero → frase libre | Soporte contesta la duda; Ibarra pasa a «Registrada en CoDi» con «Dijo que sí»; embudo de 3 a 4 registradas; frase libre: banco BBVA y su guía |
| B | Navegador: Mateo adelantar → activó → dice que sí; Sofía adelantar ×3 → acepta | Mateo «sin su sí: solo mensajes» y luego push; Sofía pagada al primer push, $4,700 cobrados (pronto pago), comisión $0 |
| C | Navegador: dos respuestas → banner del banco → Aceptar | «Inscrito · Pagado», webhook firma ✓ monto y ref ✓, factura timbrada, dos avisos HTTP 200 |
| D | Navegador: carga del panel | 7 agentes con estado y embudo; los botones no se tocaron hoy (probados el 2-dic) |
| E | `curl` pasos 1 a 4 | 200 → 402 (`www-authenticate: x402-codi … amount="4850"`) → 402 → aceptar 200 → 200 `status: inscrito` |
| Cobrar a un contacto, G | — | Sin correr hoy (`aws/check.sh`: 343 pruebas + synth el 2-dic, en el cierre del hito 8) |
| Errores de consola | las tres pasadas | 0 |

Sin el encabezado `User-Agent` de navegador, el nombre propio contesta 403 (lo pone Cloudflare): por eso va en la parte E.
