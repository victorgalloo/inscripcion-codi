# Revisión de Grok Build (1-dic-2026) · hallazgos cerrados

El 1-dic se le pidió a Grok Build (Grok 4.7) una revisión de solo lectura del código de pagos de `aws/` sobre el
commit `e7d45f5`. Aquí van los cuatro hallazgos que se comprobaron contra el código y se cerraron en el hito
«hallazgos», cada uno con el commit que lo cierra y su prueba. Los números de línea son de `e7d45f5`. Lo que la
revisión marcó y quedó fuera a propósito está en [`aws/README.md`](../../aws/README.md#lo-que-falta), «Conocido
y fuera del hito hallazgos».

| Hallado | Gravedad (Grok) | Cerrado en | Prueba |
|---|---|---|---|
| Un aviso que no encuentra el cobro queda cerrado para siempre | alta | `fb57c0d` | `aws/tests/test_hallazgo_webhook_visto.py` |
| Consultar el apartado marca pagado aunque pey no mande monto | alta | `4e08120` | `aws/tests/test_hallazgo_consulta_sin_monto.py` |
| En modo pey el Flow cobra hasta $12,000 a cualquier celular | media | `0e96860` | `aws/tests/test_hallazgo_flow_pey.py` |
| Un texto de la familia puede colar un monto o una liga en la respuesta | media | `6dbfd9f` | `aws/tests/test_hallazgo_filtro_mensaje.py` |

## Un aviso que no encuentra el cobro queda cerrado para siempre · alta · `aws/inscrito/tablero.py:319`

**Hallado.** `aplicar_pago` mete el `webhook-id` en `webhooks` también cuando el resultado es `sin_cobro`, y un id
ya visto responde `duplicado` sin volver a conciliar. El cobro se crea en pey antes de `guardar_cobro`; si el aviso
llega en ese hueco, el reintento de pey no concilia. Arreglo propuesto: guardar el id solo cuando el resultado sea
`conciliado`, `duplicado` o `no_coincide`.

**→ Cerrado en `fb57c0d`.** Así quedó. `_aplicar_pago_colegiatura` tenía el mismo hueco (el push sale antes de
que su cobro quede guardado y el aviso daba `no_coincide` por «referencia de otro cobro»): esa referencia ya no
deja el id guardado. `AlmacenMemoria` (`agente.py`) sigue la misma regla.

## Consultar el apartado marca pagado aunque pey no mande monto · alta · `aws/inscrito/agente.py:424`

**Hallado.** Si `estado_cobro` dice `PAGADO` y no trae `montoMXN`, el poll copia el monto y la referencia del
cobro local y llama a `aplicar_pago`. La referencia ni siquiera sale de pey. El vencimiento no hace eso: sin monto
pone `NaN` y va a revisión. Arreglo propuesto: si falta el monto del proveedor, `NaN` y el mismo rechazo que en
`vencimiento.py`.

**→ Cerrado en `4e08120`.** Sin monto de pey, `NaN` y revisión. `estado_cobro` de pey devuelve además
`metadata.numRef` como `referencia`, y la consulta y el vencimiento la usan cuando viene (si no viene, la del
cobro, que se buscó en pey por su propio id). Según el OpenAPI de pey, `GET /transaction/{id}` y
`GET /transaction/codi/qr/{id}` traen `amount` en cada transacción pagada.

## En modo pey el Flow cobra hasta $12,000 a cualquier celular · media · `aws/inscrito/api.py:336`

**Hallado.** `solo_ficticios` solo vale en mock. Con proveedor pey, el formulario acepta un celular de 10 dígitos y
un monto de hasta $12,000. Arreglo propuesto: mantener el filtro hasta tener un cajero autenticado y bajar el tope
al monto de prueba de pey.

**→ Cerrado en `0e96860`.** En modo pey el único celular válido es `celularPrueba` del secreto (escrito o de la
lista) y el monto máximo es `PEY_MONTO_PRUEBA_MXN`. Otro celular, otro monto o sin los dos configurados: error de
formulario sin llamar a pey.

## Un texto de la familia puede colar un monto o una liga en la respuesta · media · `aws/inscrito/ia/adopcion.py:80`

**Hallado.** `mensaje_seguro` rechaza `$`, la palabra «pesos», `http`, seis dígitos y unos TLD. No rechaza
«paga 4850», un `$` de ancho completo ni `bit.ly` o `wa.me`. Prueba propuesta: forzar la salida
`entra a bit.ly/x y aparta con 150` y ver `fuente: grok`. Arreglo propuesto: permitir solo texto y los
marcadores, y armar ligas y montos únicamente al sustituir.

**→ Cerrado en `6dbfd9f`.** Normaliza con NFKC antes de revisar; rechaza 2 o más dígitos seguidos (también con
espacio, coma, punto o guion entre ellos), cualquier `palabra.tld` con TLD de 2 o más letras pegado al punto y
una `/` pegada a letras o dígitos. Un punto final seguido de espacio pasa. `{monto}` y `{liga}` siguen
permitidos donde tocan.
