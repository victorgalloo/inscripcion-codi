# Entrega · 2 · Instrucciones para probar el proyecto (máximo 1000 palabras)

Borrador 1 · 1-dic-2026. Solo cuenta lo que está entre las dos marcas. Cada paso se corrió el 1-dic contra la rama
`hackaton` en local (`npm run dev`). La demo pública se actualizó el 1-dic (commit b012898): trae la pestaña
Colegiaturas, la puerta para agentes y el nombre «Inscrito»; ahí se corrió la parte D. Lo que va entre ⟦ ⟧ falta.

<!-- inicio -->
**Demo:** https://inscripcion-codi.noisy-shape-4fc9.workers.dev
No pide registro. Todos los datos son ficticios y la demo no mueve dinero: el chat de WhatsApp y la app del banco son simulados en pantalla. El cobro real con CoDi está en el video y en la parte E.

Arriba hay tres pestañas. El orden que recomendamos:

**A. Adopción y cobranza (pestaña «Colegiaturas», 2 minutos)**

1. Toca **Cargar familias de ejemplo**. Aparecen tres familias con su colegiatura del mes.
2. Elige una que diga **Sin CoDi** y toca **⏩ Adelantar al siguiente paso**. El agente de adopción le manda la guía para activar CoDi en su banco.
3. Toca **La familia activó CoDi**. La etiqueta cambia a **CoDi activo** y sube el contador «familias con CoDi».
4. Sigue adelantando: aviso tres días antes, aviso de víspera y, el día de pago a las 9:00, **push CoDi + WhatsApp**.
5. Toca **La familia acepta en su banco**. La familia queda pagada y el resumen suma lo cobrado, con comisión $0.
6. Con otra familia no aceptes y sigue adelantando: push nuevo a las 18:00, push y QR al día siguiente, último recordatorio al día 3 y, al día 5, el caso pasa al colegio y el agente deja de insistir.

**B. Inscripción en el chat (pestaña «Inscripción», 1 minuto)**

1. Toca las respuestas de la familia en el chat hasta confirmar el monto.
2. Cuando aparezca la notificación del banco, ábrela y toca **Aceptar**.
3. La tarjeta pasa a **Inscrito · Pagado**. En «Eventos del servidor» se ve la cadena completa: `webhook … firma ✓ · monto y ref ✓`, la factura timbrada y los avisos al colegio y a la familia.
4. Para ver el respaldo, repite con **Rechazar**: el agente manda un QR CoDi con referencia nueva. Con **(Demo) No contesto y pasan los 30 min** se ve el vencimiento: el servidor consulta el estado del cobro y ofrece uno nuevo.

Opcional: toca **📲 Recibe el aviso en tu celular** y escanea el QR para recibir en tu teléfono el aviso que le llega al colegio.

**C. Cobrar a un contacto (pestaña «Cobrar a un contacto», 1 minuto)**

Toca **Cobrar a un contacto** y luego **📋 Cobrar con CoDi**. Llena monto y concepto, elige a Mariana y toca **Enviar cobro**. En el celular de la derecha abre la notificación del banco y toca **Pagar**. El chat de caja dice «✅ … pagó».

**D. Cuando quien inscribe es un agente de IA (terminal, 1 minuto)**

```bash
DEMO=https://inscripcion-codi.noisy-shape-4fc9.workers.dev

# 1. La oferta del colegio, legible por agentes
curl -s $DEMO/agente/oferta.json

# 2. Pedir el lugar: responde 402 con el cobro CoDi en pesos
curl -s -i -X POST $DEMO/api/agente/apartar \
  -H 'Content-Type: application/json' -d '{"programa":"1-primaria"}'

# 3. En la demo, la aprobación de la familia en su banco se simula así
curl -s -X POST $DEMO/api/demo/aceptar \
  -H 'Content-Type: application/json' -d '{"payment_token":"<payment_token del paso 2>"}'

# 4. Consultar otra vez: responde 200 con "status": "inscrito"
curl -s -i $DEMO/api/agente/apartar/<payment_token>
```

**E. El cobro real**

⟦Pendiente: liga del servicio conectado al API de pey en producción con la cuenta propia del equipo, monto del cobro de prueba y a qué celular llega el push. Hoy existe un servicio de pruebas que cobra $0.01 a la cuenta de pruebas que publica pey; lo pagado ahí no se devuelve.⟧

El video muestra ese cobro de punta a punta: `POST /codi/pn`, la solicitud en la app del banco, el webhook firmado y el pago conciliado con su clave de rastreo.

**F. Correrlo y revisar el código**

Repositorio: https://github.com/victorgalloo/inscripcion-codi (rama `hackaton`). Requiere Node 22.18 o superior.

```bash
npm ci
node -e "console.log('CODI_WEBHOOK_SECRET=whsec_'+require('crypto').randomBytes(32).toString('base64'))" > .dev.vars
npm run dev      # http://localhost:8787
npm run check    # tipos + 130 pruebas + empaquetado
```

⟦La versión sobre AWS (CDK, Lambda y API Gateway en Python, DynamoDB) está en la rama `hackaton-aws`: `bash aws/check.sh` corre 181 pruebas y arma el stack. Falta desplegarla.⟧

Dónde mirar:

- `src/pagos/pey.ts`: cliente del API de pey (push, QR y consulta de transacción).
- `src/webhooks.ts` y `src/conciliacion.ts`: firma, repetidos y comparación de monto y referencia.
- `src/vencimiento.ts`: qué pasa cuando un cobro vence o se rechaza.
- `src/activacion.ts`: agente de adopción. `src/cobranza.ts`: agente de cobranza. `src/facturador.ts`: agente de facturación.
- `src/agente.ts`: la oferta para agentes y el flujo 402.

**Qué es real y qué es simulado en la demo**

| Pieza | Estado |
|---|---|
| Servidor, tablero, webhooks firmados, conciliación, vencimientos y calendario de cobranza | Real |
| Aviso al celular del colegio | Real |
| Cobro CoDi en la demo pública | Simulado: un proveedor de pruebas genera el cobro y el webhook, que se entrega firmado por HTTP |
| Chat de WhatsApp y app del banco | Simulados en pantalla |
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
