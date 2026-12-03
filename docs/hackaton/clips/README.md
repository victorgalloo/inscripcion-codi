# Clips

## `inscrito-402-codi.mp4` (60 s, 1920×1080, 3-dic-2026)

«402 en pesos con CoDi»: el asistente de IA de una familia consulta la oferta del colegio, pide el lugar, recibe
`HTTP 402` con el cobro CoDi en MXN, la familia aprueba en su banco y el agente recibe `200` con `status: inscrito`.

- Las respuestas del terminal son las que dio la demo publicada (`https://hackathoncodi.superleads.mx`) el
  3-dic-2026 a las 07:18 (CDMX), recortadas para caber en pantalla: oferta → 402 → aceptar → 200 `Inscrito · Pagado`.
- En esa demo el cobro es simulado (`provider: mock`) y los datos son ficticios; la pantalla del banco es una
  ilustración genérica. El clip lo dice en pantalla. El cobro real por la API de pey va en el video final.
- Fuente: `inscrito-402-codi.html` se anima con `render(t)` y se renderiza cuadro por cuadro (25 fps) con Playwright
  + ffmpeg. Sirve como el tramo de 15–20 s del video final (escena 6 de `../guion-video.md`).
