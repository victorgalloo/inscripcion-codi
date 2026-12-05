# Modo real de la demo (pey): qué cambia y lista de verificación

La demo publicada (`UrlSitio` del stack «Inscrito», hoy https://d3fv9aox1k7lu1.cloudfront.net) corre en modo
simulado. Las Reglas §6.2 y §10.1 piden una demo que cobre de verdad. Este documento deja escrito qué hace la demo en
modo real y cómo se cambia. **El cambio lo hace la gerencia** cuando la CLABE «Inscrito Banorte» esté «Active» en
portal.pey.mx → Finanzas → CoDi. Nada de esto llama a pey ni crea cobros por sí solo.

Comprobación automática (solo lectura): `python3 aws/modo_real_check.py <UrlSitio>`. Pruebas:
`aws/tests/test_modo_real.py`.

## Servicio aparte para el cobro real (decisión del 4-dic-2026)

En modo pey se apagan los botones simulados (lista de abajo), o sea el recorrido de adopción y colegiaturas que ve el
jurado. Por eso el cobro real va en un **stack aparte**, «InscritoReal», y la demo «Inscrito» se queda en simulado:

    cd aws/infra && AWS_PROFILE=hermes-admin AWS_REGION=us-east-1 JSII_RUNTIME_PACKAGE_CACHE=disabled \
      npx -y aws-cdk@2 deploy InscritoReal --app "$HOME/.cache/inscrito-venv/bin/python app.py" \
      -c stack=InscritoReal -c proveedor=pey -c montoPrueba=0.01 -c beneficiario="<titular de la CLABE>" \
      --require-approval never

- Secreto propio `inscritoreal/pey` (el de la demo, `inscrito/pey`, no se toca), tabla, Lambdas y CloudFront propios.
- Sin nombres propios: solo su dominio de CloudFront (la lista `dominios` es de la demo principal).
- El synth acepta solo «Inscrito» o «Inscrito<Nombre>»; otro nombre falla.
- Después del primer deploy: cargar `peyApiKey`, `webhookSecret` (el `whsec_…` del webhook de pey que apunte a
  `<UrlSitio>/webhooks/codi` de este stack), `bankAccountId` y `celularPrueba` en `inscritoreal/pey`, forzar
  contenedores nuevos y correr `python3 aws/modo_real_check.py <UrlSitio>`.
- Desplegarlo cuesta $0.40 al mes por secreto y $0.01 por cobro: necesita el sí de Victor
  («CoDi cobra con la cuenta de prueba»).

## Qué cambia con `-c proveedor=pey`

Revisado contra `inscrito/pagos/pey.py`, `inscrito/modo.py`, `inscrito/api.py`, `inscrito/agente.py`,
`inscrito/tablero.py` y `docs/procesador-pagos.md`.

**Se apagan (responden 403 «solo en modo mock», sin llamar a pey):**

- `POST /api/demo/aceptar` (por `leadId`, `cobroContactoId` o `payment_token`) y `POST /api/demo/vencer`: el banco
  simulado. En modo real el pago lo confirma solo el webhook firmado de pey en `/webhooks/codi`.
- `POST /api/demo/flow` (el cliente de WhatsApp simulado).
- `POST /api/demo/colegiaturas` y `POST /api/demo/colegiatura/{avanzar,activar-codi,consentimiento,qr,aceptar}`.
- `POST /api/demo/adopcion/{iniciar,respuesta,prueba,avanzar}`.

**Siguen encendidas:**

- `POST /api/demo/iniciar`, `POST /api/leads`, `GET /api/tablero`: el tablero con los leads ficticios. No cobran.
- `POST /api/cobros`: el cobro de inscripción por el monto de prueba (`PEY_MONTO_PRUEBA_MXN`). **Push** solo al
  celular de prueba (`PEY_CELULAR_PRUEBA`, secreto `celularPrueba`), nunca al del lead; sin celular de prueba, el push
  responde 403 «usa QR». **QR** para cualquiera.
- `POST /api/inscripcion` y `/api/agente/apartar` (agente 402): push solo al celular de prueba; sin él, QR. El
  celular que mande el agente nunca recibe la solicitud.
- El WhatsApp Flow real (`/webhooks/whatsapp-flow`): solo cobra al celular de prueba y hasta el monto de prueba (hito
  «hallazgos» D).
- `/api/activacion*` (textos), `/api/facturas*` (timbrado simulado salvo `-c facturacion=http`).
- La alarma de cada minuto: el agente de cobranza no cobra en modo pey (`tablero._ejecutor_cobranza` lanza error a
  propósito) y las colegiaturas no se pueden crear (403).

**Un visitante cualquiera nunca dispara un cobro real a un tercero:** el único celular que puede recibir una
solicitud real es el de prueba, y todo cobro real es por el monto de prueba. Probado en
`test_push_real_solo_al_celular_de_prueba_con_el_monto_de_prueba`,
`test_sin_celular_de_prueba_el_push_es_403_y_el_visitante_solo_tiene_qr` y
`test_un_agente_con_el_celular_de_un_tercero_nunca_le_manda_push`.

### Qué ve el visitante en modo real

- Arriba, «CoDi vía Pey» (ya existía) y, debajo del encabezado, el aviso nuevo (`public/modo-real.js`): «Modo real:
  este cobro es de verdad. Se cobran $0.01 MXN (monto de prueba) por CoDi a través de pey, y el dinero llega a la
  CLABE de <beneficiario>. Lo pagado no se devuelve.», más si hay push (solo al celular de prueba) o solo QR, y que
  el «No es un cobro real» del pie es del modo simulado. En modo simulado el aviso queda oculto y la página dice lo
  mismo que hoy.
- El chat le dice antes del cobro quién cobra (`PEY_BENEFICIARIO`), cuánto ($0.01) y el concepto («Prueba Inscrito
  (apartado)»).
- El QR es real: escaneado desde la app del banco, paga $0.01 a la CLABE del titular.
- Los botones del banco simulado («Aceptar» y «(Demo) No lo pago y pasan los 30 min») y las pestañas «Colegiaturas» y «Adopción»
  responden con el error 403 de arriba.

### Hallazgos de la revisión y qué se hizo

- **El monto de prueba no era obligatorio:** con `-c proveedor=pey` y sin `-c montoPrueba`, la demo pública habría
  cobrado la cuota ficticia de $4,850 de verdad. Ahora el synth falla si falta `montoPrueba` (entre $0.01 y $1.00,
  dos decimales) o `beneficiario` (`infra/stack.py`, `validar_modo_real`; prueba
  `test_pey_exige_monto_de_prueba_hasta_un_peso_y_beneficiario`).
- **El pie dice «No es un cobro real» también en modo real.** No se cambió (no se cambian palabras existentes; el
  estilo nuevo va en otra rama): el aviso nuevo lo aclara. Cambiar el pie según el modo lo decide quien lleve el
  diseño.
- **Con celular de prueba, cualquier visitante puede mandarle solicitudes reales de $0.01 a ese celular** (no a un
  tercero). El único freno es el tope de la HTTP API (20 req/s). Si molesta, dejar `celularPrueba` vacío (solo QR) y
  llenarlo solo para grabar el video.
- **Datos que queden del modo simulado:** la tabla no se borra al cambiar de modo. Un lead con cobro simulado aún
  vigente hace que la alarma le pregunte a pey por un id que no existe (un GET, sin cobro) y deje un error en la
  bitácora; una colegiatura simulada deja un error por minuto («el agente de cobranza corre solo en modo mock»).
  Nada de eso cobra. Para evitarlo, cambiar cuando no haya cobros simulados vigentes (vigencia de 30 min).

## Lista de verificación (en orden)

| # | Paso | Quién | Comprobar |
|---|---|---|---|
| 0 | La CLABE «Inscrito Banorte» pasa a «Active» en portal.pey.mx → Finanzas → CoDi | pey | el portal dice «Active» |
| 1 | Crear la llave de producción ligada a esa CLABE; guardarla en la bóveda como `PEY_API_KEY` | gerencia | la llave aparece en el portal ligada a la CLABE |
| 2 | Registrar en pey el webhook `<UrlSitio>/webhooks/codi`; anotar su `whsec_…` | gerencia | el webhook aparece en el portal |
| 3 | Cargar el secreto `inscrito/pey`: `peyApiKey`, `webhookSecret` (el `whsec_…` de pey), `bankAccountId`, `celularPrueba` (o vacío = solo QR), con el script de `aws/README.md` («Desplegar») | gerencia | el script imprime «listo:» con esas llaves (solo nombres) |
| 4 | Redesplegar desde un checkout limpio de `hackaton-aws` con `-c proveedor=pey -c montoPrueba=0.01 -c beneficiario="<titular de la CLABE>"` (comando en `aws/README.md`) | gerencia | `cdk diff` antes: solo cambian las variables de las dos Lambdas y los assets; el deploy termina sin errores |
| 5 | `python3 aws/modo_real_check.py <UrlSitio>` | gerencia | sale «LISTO para el modo real»: modo real, $0.01, el titular correcto, webhook, `/api/demo/aceptar` y `/api/demo/vencer` en 403 |
| 6 | Abrir `<UrlSitio>`: ver el aviso de modo real con $0.01 y el titular | gerencia | el aviso se ve; «CoDi vía Pey» arriba |
| 7 | Primer cobro real de $0.01 (autorizado por Victor): Inscripción → pedir el QR (o el push al celular de prueba) → pagar desde la app del banco | gerencia | el lead pasa a «pagado» por el webhook real (no por un botón); llega el aviso de ntfy; en el portal de pey aparece el pago de $0.01 en la CLABE |
| 8 | Si algo falla: volver a simulado redesplegando sin `-c proveedor` | gerencia | `modo_real_check.py` dice «Modo simulado» |

La demo pública de Cloudflare (`src/`, `wrangler.jsonc`) no cambia con nada de esto, y no se cambia sin que Victor
vea antes el diseño.
