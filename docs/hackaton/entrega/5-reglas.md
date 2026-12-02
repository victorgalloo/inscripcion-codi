# Cumplimiento de las Reglas · lista de control

Reglas del Hackatón México 2026 ([hackatonmexico.com/reglas](https://hackatonmexico.com/reglas), versión del
4-nov-2026), leídas completas y comparadas con el proyecto el 1-dic-2026. `[x]` = cumplido y comprobado; `[ ]` = falta.
`verificar.py` cuenta las casillas de las dos primeras secciones: con una sola abierta, la entrega no se envía.

## Lo que descalifica o deja la entrega como «no entregada»

- [x] §6.2 Genera un Mensaje de Cobro CoDi por el API de pey y reacciona a su resultado (push de $0.01 pagado y conciliado por webhook el 24-nov contra `api.pey.mx`).
- [ ] §6.3, §7.3(c) y §8.2 El cobro de la entrega corre en ambiente productivo y cae en una cuenta del titular de las credenciales (hoy cae en la cuenta de pruebas que publica pey).
- [ ] §6.2 y §10.1 La demo pública genera un cobro CoDi real por el API (hoy es simulada: «una integración simulada no cumple»).
- [ ] §7.3(b) El push de colegiatura solo sale a familias con CoDi activo que aceptaron ese cobro; a las demás, solo el mensaje con el QR. Nada de cobros masivos no solicitados.
- [x] §7.3(a) Antes de cada cobro la familia ve quién cobra, cuánto y por qué concepto.
- [x] §7.4 No revende ni sustituye el API: es un producto propio (admisiones y cobranza de un colegio) que lo integra. Cada colegio es titular de su cuenta; Inscrito nunca concentra fondos.
- [x] §6.8 y §7.6 El nombre es «Inscrito» y ningún texto lo presenta como oficial, aliado o respaldado por pey o Banco de México.
- [x] §8.6 Sin llaves en el repositorio ni en código del navegador (revisadas las ramas y el historial el 1-dic).
- [ ] §16.3 Aviso de privacidad propio y completo, público en la demo en `/privacidad` (hoy hay una línea).
- [x] §16.4 Solo datos ficticios en la demo y en el repositorio.
- [ ] §16.4 En el video no se ve el nombre, la cuenta ni el teléfono de una persona ajena al equipo.
- [ ] §9.2 Declaración de componentes previos y de terceros sin pendientes.
- [x] §9.6 Declarado que el proyecto no está en otro concurso.
- [x] §13.3 Cada cifra de la descripción tiene fuente comprobable.
- [ ] §10.1 Video de máximo 3 minutos con un cobro CoDi completo.
- [ ] §4.3 y §5.3 Proyecto postulado en el portal, con sus integrantes, antes del 10-dic 23:59.
- [x] §7.7 Preguntas de zona gris enviadas a legal@pey.mx antes del 10-dic 23:59 (enviadas el 1-dic; la respuesta es vinculante y aún no llega).

## Bounty de WordPress (§15)

- [ ] §15.2 Inscrito al bounty en el portal antes del 10-dic 23:59 (al 1-dic el portal no tiene dónde inscribirlo; se pidió por correo a pey el mismo día).
- [ ] §15.4 El entregable es separable: vive en `wordpress/`, con su propio stack y sin importar código de Inscrito. Lo que se cede es esa carpeta y nada más.
- [ ] §15.1 y §15.7 Texto del Reto y modelo de contrato de cesión leídos antes de inscribirse.

## Después de entregar (no las cuenta el verificador)

- §10.4 Sin cambios sustanciales a la demo del 12-dic 23:59 al anuncio de resultados.
- §11.5 La representante está localizable del 12 al 14-dic (el jurado puede pedir una demostración de 20 minutos).
- §10.5 Demo, video y repositorio accesibles hasta el anuncio; recomendado hasta el 31-ene-2027.
- §14.3 Para cobrar un premio: identificación, RFC o constancia fiscal y cuenta a nombre de la representante, en 15 días.
