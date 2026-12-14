# Entrega · 1 · Descripción del proyecto (máximo 500 palabras)

Borrador 1 · 1-dic-2026. Regla §10: problema, qué hace y cómo usa el API de pey. Solo cuenta lo que está entre
las dos marcas; eso es lo que se pega en el portal. Lo que va entre ⟦ ⟧ todavía no es cierto: se cumple o se quita
antes de enviar (`python3 docs/hackaton/entrega/verificar.py` no pasa mientras quede uno).

<!-- inicio -->
**Inscrito: tres agentes que llevan a las familias de un colegio a registrarse en CoDi y a pagar con él.**

**El problema.** CoDi es gratis, instantáneo y ya vive en la app del banco, pero casi ninguna familia lo tiene activo. No falla la tecnología: falta quien lo venda. Nadie gana comisión por promoverlo, así que nadie hace la campaña ni acompaña a la gente hasta que se registra. Por eso un colegio privado sigue dictando una CLABE, recibiendo la foto del comprobante y conciliando a mano. Si cobra con tarjeta, paga hasta 1.12 % de comisión.

**Qué hace.** Un equipo de tres agentes trabaja para el colegio dentro de WhatsApp:

1. **Adopción.** Trata el registro en CoDi como una venta que se cierra cuando la familia queda registrada. Le pregunta con qué banco paga, le da los pasos para activar CoDi en esa app y le manda un cobro de prueba de $1 para confirmar que quedó. El colegio ve cuántas familias ya pueden pagar sin comisión. Una vez registradas, el uso llega solo.
2. **Cobranza.** Avisa antes y, el día de pago, manda la solicitud de cobro CoDi solo a quien aceptó pagar así y un WhatsApp. Si no pagan, emite un cobro nuevo, agrega el QR y al quinto día le pasa el caso al colegio. Nunca reutiliza un cobro vencido.
3. **Facturación.** En cuanto el pago de una inscripción queda conciliado, emite la factura (CFDI 4.0) y la manda por el mismo chat.

La puerta de entrada es la inscripción: la familia pide informes y paga en la misma conversación. Si quien llega es su asistente de IA, recibe un `HTTP 402` en pesos con el cobro CoDi y la familia lo aprueba en su banco.

**Cómo usa el API de pey.**

- `POST /codi/pn`: la solicitud llega al celular del chat. Es el camino principal: basta ese número.
- `POST /codi/qr`: respaldo en el chat cuando el push se rechaza o no llega.
- Webhooks `codi.pn.payment_received` y `codi.qr.payment_received`: verificamos la firma, descartamos repetidos y comparamos monto y referencia contra el cobro original; si no coinciden, el pago queda en revisión.
- `GET /transaction/{id}` y `GET /transaction/codi/qr/{id}`: al vencer consultamos el estado, porque pey no avisa rechazos ni vencimientos, y emitimos un cobro nuevo.

Ya cobra de verdad: el 7 de diciembre, un push CoDi de $0.01 se pagó en 41 segundos y se concilió solo contra `api.pey.mx`, en la cuenta de pruebas que publica pey. ⟦El video muestra ese cobro.⟧

**Quién paga.** El colegio, solo por cada familia que queda registrada en CoDi; nunca una comisión por pago. Un colegio de 300 alumnos son hasta 3,300 cobros CoDi al año. El dinero va directo del banco de la familia al colegio: Inscrito nunca toca los fondos. Mercado inmediato: SuperLeads, donde trabaja el equipo, atiende admisiones de casi 100 instituciones, con más de 100 mil familias en sus chats.

En la demo pública el chat, el banco y el timbrado son simulados; el cobro real está en el video.
<!-- fin -->

## De dónde sale cada afirmación

| Afirmación | Fuente | Estado al 1-dic |
|---|---|---|
| Hasta 1.12 % de comisión con tarjeta | El Economista, 25-ago-2026 (colegios de básica que facturan más de $3.5 M: 0.75 % débito, 1.12 % crédito) | Leída el 20-nov; volver a abrirla antes de enviar |
| Adopción: banco, pasos (los que publica Banxico), cobro de prueba de $1 | `src/activacion.ts` | Construido; en la demo el registro se marca con un botón |
| Cobranza: avisos, push 9:00, reintentos, día 5 al colegio | `src/cobranza.ts`, `src/agenda-cobranza.ts` | Construido; probado en local el 1-dic |
| Push solo a quien aceptó pagar así | `aws/inscrito/cobranza.py` (`acepta_push`: CoDi activo y sí explícito; si no, WhatsApp + QR) | Leído el 6-dic en `hackaton-aws` (`af33041`); §7.3b comprobada el 4-dic |
| Factura al conciliar | `src/facturador.ts`, `aws/inscrito/tablero.py` | Sale al pagar la inscripción; la colegiatura no se factura (prueba `test_colegiatura_cobrada_e_inscripcion_cobrada_y_facturada`): el texto dice solo «inscripción» desde el 6-dic |
| `HTTP 402` en pesos | `src/agente.ts` | Construido; probado en local el 1-dic (402 → aceptar → 200) |
| Cuatro rutas del API y dos webhooks | `src/pagos/pey.ts`, `src/webhooks.ts` | Construido |
| Push de $0.01 pagado el 24-nov | Transacción guardada fuera del repo | Real, a la cuenta de pruebas que publica pey |
| Push de $0.01 pagado en 41 s el 7-dic | Aviso firmado de pey + grabación del celular, fuera del repo (enviado 20:02:59, pagado 20:03:40) | Real, a la cuenta de pruebas que publica pey. Ojo (14-dic): la respuesta 6 de pey solo la aceptaba si la CLABE propia no quedaba activa, y quedó activa el 10-dic; por eso el texto ya no dice «que pey autorizó» |
| Cobra solo por familia registrada | Modelo de negocio del equipo, decidido el 9-dic | Decisión de precio, no cifra; precios en pesos fuera del texto |
| Cobro real en cuenta propia | — | **Falta**: la cuenta propia en pey sigue en trámite |
| 3,300 cobros al año | 300 familias × (1 inscripción + 10 colegiaturas) | Cálculo propio |
| Cerca de 100 instituciones | Dato de SuperLeads | Victor confirmó el 1-dic que se nombra a SuperLeads |
| Más de 100 mil familias en sus chats | Conteo agregado de los sistemas de SuperLeads, corte 9-nov-2026: conversaciones con familias y aspirantes en las cuentas activas de clientes | Piso conservador: el total es varias veces mayor. Sin datos de ninguna cuenta |
