# Inscrito · guion del video (≤ 3 min)

Versión 6 · 11-dic-2026 (la 5 es del 10-dic, la 4 del 9-dic, la 3 del 8-dic, la 2 del 1-dic, la 1 del 27-nov). Regla del hackatón (§10): el video tiene que enseñar **un cobro CoDi
completo**, desde que se genera hasta que el proyecto reacciona. Aquí ese cobro es real (API de pey en producción) y
aparece en la escena 3. Todo lo demás (familia, colegio, montos) es ficticio.

Qué cambió en la versión 6: voz en off recortada para leerse en voz alta con aire (speech v5): mismas ideas y cifras, menos palabras en las escenas 0, 1, 3, 4, 5 y 7.

Qué cambió en la versión 5: la escena 0 dice por qué ahora (desde octubre cobrar con tarjeta le cuesta a un colegio de 300 alumnos unos 100 mil pesos más al año) y dura 20 s en vez de 15 (speech v4).

Qué cambió en la versión 4: la voz en off nombra el API de pey y sus piezas (solicitud al celular, QR, aviso firmado) y dice que la solicitud solo sale con consentimiento (speech v3).

Qué cambió en la versión 3: la escena 3 ya tiene toma real (push de $0.01 pagado el 7-dic, ver «Qué falta») y el
cierre suma el mercado inmediato. La escena 5 marca lo que el código todavía no hace.

Qué cambió en la versión 2: el peso va en la adopción. El video abre con que a CoDi le falta quien lo venda y el
primer agente se presenta como un proceso comercial cuyo cierre es la familia registrada.

**Historia en una línea:** CoDi no despegó porque nadie lo vende. Inscrito pone un equipo de agentes a hacerlo para
el colegio: uno lleva a cada familia hasta que queda registrada, otro cobra cada colegiatura por CoDi y el tercero
manda la factura. La familia paga con un toque y el dinero llega directo a la cuenta del colegio.

**Personajes (ficticios):** Mariana, mamá de Leo (2.º de primaria) · Colegio Valle Alto, 300 alumnos · colegiatura
$4,850 · día de pago: el 10 de cada mes.

**Pantalla:** a la izquierda el celular de Mariana (WhatsApp y su app del banco), a la derecha el tablero del colegio.
Voz en off en primera persona del equipo.

| # | Tiempo | Escena | Qué se ve | Voz en off | Real o demo |
|---|---|---|---|---|---|
| 0 | 0:00–0:20 | El problema | Chat de un colegio: «¿me pasa la CLABE?», foto de un comprobante borroso, hoja de conciliación | «CoDi cobra gratis y al instante, y ya está en la app de tu banco. Casi nadie lo usa, porque nadie lo vende. Y desde octubre, cobrar con tarjeta le cuesta a un colegio de 300 alumnos unos 100 mil pesos más al año. Por transferencia, concilia a mano.» | Grabación de pantalla |
| 1 | 0:20–0:50 | **Agente 1 · Adopción** | WhatsApp: «¿Con qué banco pagas?» → Mariana contesta → pasos para activarlo en ESE banco → una duda de Mariana y su respuesta → cobro de prueba de $1 → «Listo, ya tienes CoDi» | «Inscrito pone a un equipo de agentes a hacer ese trabajo. El primero no cobra: vende el registro. Le pregunta a la familia su banco, le explica cómo activar CoDi en esa app, resuelve sus dudas en el mismo chat y le manda un cobro de prueba de un peso. Su meta: que la familia quede registrada.» | Demo (`src/activacion.ts`) |
| 2 | 0:50–1:05 | El embudo | Tablero: contactadas 300 · activando 41 · registradas 212, que sube a 213 | «El colegio ve el embudo completo. Y una vez registrada, el uso llega solo.» | Demo |
| 3 | 1:05–1:50 | **Agente 2 · Cobranza** (el cobro real) | Tablero: 10 de diciembre, 9:00. El agente manda el push CoDi y el WhatsApp. **En vivo:** llega la solicitud al celular → Mariana acepta en su banco → el webhook firmado llega → la fila pasa a «Pagado» con clave de rastreo | «El día de pago, el segundo agente le pide al API de pey una solicitud de cobro CoDi al celular de la familia y le manda un WhatsApp que la explica. Mariana acepta en su banco, pey nos avisa con un mensaje firmado… y en segundos el colegio lo ve pagado, con su clave de rastreo. Nadie concilió nada. La solicitud solo sale a quien aceptó pagar así; a los demás les llega un código QR.» | **Real**: `POST /codi/pn` en `api.pey.mx`, webhook `/webhooks/codi`, `GET /transaction/{id}` |
| 4 | 1:50–2:05 | La decisión del agente | Otra familia no paga: 18:00 nuevo push · día siguiente push + QR · día 3 último recordatorio · día 5 aviso al colegio | «Si alguien no paga, el agente no insiste a ciegas: manda un cobro nuevo, ofrece el QR y al quinto día pasa el caso al colegio.» | Demo (`src/cobranza.ts`) |
| 5 | 2:05–2:20 | **Agente 3 · Facturación** | En cuanto queda «Pagado»: factura de la colegiatura enviada por WhatsApp con PDF y XML | «En cuanto entra el pago, el tercer agente factura solo y se la manda a la familia. Nadie la pidió ni la capturó.» | Demo (`src/facturador.ts`). ⟦Hoy el código factura la inscripción, no la colegiatura: se graba con el pago de la inscripción o se cumple antes⟧ |
| 6 | 2:20–2:35 | Cuando quien llega es un agente | Un asistente de IA consulta `/agente/oferta.json`, pide el lugar y recibe `402` con el cobro CoDi; la familia aprueba en su banco; `200 Inscrito` | «Y si mañana quien inscribe es el asistente de IA de la familia, recibe un 402 en pesos con el cobro CoDi. La familia aprueba en su banco y el lugar queda apartado.» | Demo (`/api/agente/apartar`) |
| 7 | 2:35–3:00 | Cierre | Diagrama: adopción → cobranza → conciliación → factura. Cifras: «un colegio de 300 alumnos = hasta 3,300 cobros CoDi al año» y «más de 100 mil familias en los chats de SuperLeads». Lista del API: push, QR, webhooks, consulta de transacción | «Tres agentes y tres piezas de CoDi: solicitud al celular, código QR y aviso firmado. El colegio paga solo por cada familia registrada en CoDi, sin comisión por pago, y el dinero va directo del banco de la familia al del colegio: nunca lo tocamos. Y el primer mercado ya está en WhatsApp: SuperLeads, donde trabaja el equipo, atiende las admisiones de casi 100 instituciones, con más de 100 mil familias en sus chats. Listo: está inscrito.» | Gráfico |

## Qué falta para poder grabarlo (revisado el 1-dic contra el código)
1. **Embudo en el tablero** (escena 2): hoy solo existe el contador «familias con CoDi». Faltan «contactadas» y
   «activando».
2. **La duda de la familia contestada en el chat** (escena 1): hoy el agente pregunta el banco, da los pasos y manda
   el cobro de prueba; todavía no contesta dudas libres.
3. **Factura al pagar una colegiatura** (escena 5): hoy la factura sale al pagar la inscripción; al pagar una
   colegiatura no aparece.
4. **Toma real del push en el celular** (escena 3): hecha el 7-dic. Push de $0.01 a la cuenta de prueba que publica
   pey, pagado y conciliado por el aviso firmado. Editada el 10-dic en pantalla dividida (celular + tablero, 34 s,
   con un corte en la espera del inicio de sesión del banco), con saldos, nombre, cuentas, agenda y notificaciones
   tapados. Falta ponerle la voz en off y montarla con las demás escenas (la toma no va al repo).
5. **El mismo cobro con la cuenta propia en producción**, si se activa antes del envío; si no, pey autorizó por
   escrito usar la cuenta de prueba (respuesta del 1-dic).
6. **El nombre en pantalla:** resuelto el 1-dic; la demo ya dice «Inscrito» (regla §6.8).

## Reglas del guion
- La escena 3 no se recorta: es la que comprueba el requisito del cobro real.
- Se dice «usa CoDi», nunca algo que suene a producto oficial de pey o de Banxico.
- No aparece el nombre de ningún proveedor de facturación.
- Ningún dato de colegios o familias reales.
- No se nombra el enlace de pago como parte del API usado mientras el código no lo llame.
- Si pasa de 3:00, se recorta primero la escena 6, luego la 2.
