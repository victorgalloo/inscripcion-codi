# Entrega del hackatón · lo que se sube al portal

Cierre único de postulación y entrega: **15-dic 23:59** (hora del centro de México; las reglas lo cambiaron el 8-dic, antes eran 10 y 12-dic). Meta del equipo: enviar el 12-dic. Una
entrega sin alguna pieza obligatoria, o con la demo o el video caídos al cierre, cuenta como no entregada (§10).

| # | Pieza | Regla | Archivo | Estado al 1-dic |
|---|---|---|---|---|
| 1 | Descripción | Obligatoria, máx. 500 palabras | [1-descripcion.md](1-descripcion.md) | Borrador 1 |
| 2 | Demo pública | Obligatoria, sin invitación | liga en [4-integrantes-y-enlaces.md](4-integrantes-y-enlaces.md) | Publicada la versión del 22-nov; falta subir la nueva |
| 3 | Video | Obligatorio, máx. 3 min, con un cobro CoDi completo | [../guion-video.md](../guion-video.md) | Guion versión 2; sin grabar |
| 4 | Componentes previos y de terceros | Obligatoria | [3-componentes.md](3-componentes.md) | Borrador 1 |
| 5 | Instrucciones para probar | Obligatoria, máx. 1000 palabras | [2-instrucciones.md](2-instrucciones.md) | Borrador 1, comprobado en local |
| 6 | Integrantes | Obligatoria, igual que en el portal | [4-integrantes-y-enlaces.md](4-integrantes-y-enlaces.md) | Un integrante |
| 7 | Repositorio, presentación, métricas, testimonios | Opcionales | [4-integrantes-y-enlaces.md](4-integrantes-y-enlaces.md) | Solo el repositorio |
| 8 | Cumplimiento de las Reglas | No se sube: es la lista de control propia | [5-reglas.md](5-reglas.md) | 8 de 20 al 1-dic |

En cada archivo, lo que se pega en el portal es lo que está entre `<!-- inicio -->` y `<!-- fin -->`. Lo marcado con
⟦ ⟧ todavía no es cierto o falta: se cumple o se quita antes de enviar.

## Revisar

```bash
python3 docs/hackaton/entrega/verificar.py
```

Cuenta palabras, busca pendientes y textos que no pueden ir, y comprueba que la demo pública responda y traiga lo
que piden las instrucciones. Solo sale en verde cuando el paquete se puede enviar.
