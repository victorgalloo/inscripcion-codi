# Nombres propios de Inscrito (Worker de Cloudflare)

Pone los nombres `hackathoncodi.superleads.mx` (la demo) y `hackathoncodibackend.superleads.mx` (el panel «Equipo»)
delante de la distribución de CloudFront del stack `Inscrito`. La página, la API y los datos siguen en AWS.

- Pasa cada petición tal cual a `ORIGEN` (variable en `wrangler.jsonc`, sin secretos) y agrega `x-forwarded-host`
  con el nombre público; CloudFront lo usa para las ligas solo si está en `dominios` de `aws/infra/cdk.json`.
- En `hackathoncodibackend…`, `/` se sirve con el contenido de `/equipo` (reescritura interna, sin redirección).
- No guarda nada: ni cookies, ni KV, ni registros propios, ni copia en caché (`cache: "no-store"`; lo que llega sin
  `Cache-Control` sale con `no-cache`, para que una publicación en AWS se vea al momento). Un `Location` que apunta a CloudFront sale con el nombre público.
- Por qué un Worker y no un alias de CloudFront: las llaves de Cloudflare disponibles no crean registros DNS sueltos.
- Pruebas: `node --test cloudflare/dominio/test/*.test.js`. Despliegue (lo hace la sesión del chat, no este repo):
  `npx wrangler deploy -c cloudflare/dominio/wrangler.jsonc`.
