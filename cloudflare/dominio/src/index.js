// Pasa cada petición tal cual a Inscrito en AWS (CloudFront → S3 / API Gateway → Lambda).
// Cloudflare solo pone el nombre; la página, la API y los datos siguen en AWS. No guarda nada.
//
//   hackathoncodi.superleads.mx         todo igual (la demo de siempre)
//   hackathoncodibackend.superleads.mx  «/» se sirve con el contenido de «/equipo» (reescritura interna, sin
//                                       redirección); lo demás pasa igual (/api/*, /equipo.js, /privacidad…)

// Nombres en los que «/» es el panel del colegio.
export const PANELES = ["hackathoncodibackend.superleads.mx"];

/** A dónde va la petición `url` (URL pública) en el origen `origen` (ORIGEN, la URL de CloudFront). */
export function destino(url, origen) {
  const u = new URL(url);
  const o = new URL(origen);
  const ruta = PANELES.includes(u.hostname.toLowerCase()) && u.pathname === "/" ? "/equipo" : u.pathname;
  return new URL(ruta + u.search, o.origin);
}

/** Un Location que apunta al origen se devuelve con el nombre público; cualquier otro queda igual. */
export function reescribirLocation(location, origen, publico) {
  if (!location) return location;
  const o = new URL(origen).origin;
  return location === o || location.startsWith(o + "/") ? new URL(publico).origin + location.slice(o.length) : location;
}

export default {
  async fetch(req, env) {
    const u = new URL(req.url);
    const h = new Headers(req.headers);
    h.set("x-forwarded-host", u.host);
    h.delete("host");
    const r = await fetch(destino(req.url, env.ORIGEN), {
      method: req.method,
      headers: h,
      body: ["GET", "HEAD"].includes(req.method) ? undefined : req.body,
      redirect: "manual",
      // Sin esto Cloudflare guarda 4 horas los .js y .css que pasan por aquí: tras publicar en AWS, el nombre
      // propio seguía sirviendo el equipo.js anterior junto al equipo.html nuevo.
      cache: "no-store",
    });
    const sal = new Headers(r.headers);
    // El origen (S3) no manda Cache-Control en las páginas: que el navegador pregunte siempre (hay ETag).
    if (!sal.has("cache-control")) sal.set("cache-control", "no-cache");
    const loc = sal.get("location");
    if (loc) sal.set("location", reescribirLocation(loc, env.ORIGEN, u.origin));
    return new Response(r.body, { status: r.status, statusText: r.statusText, headers: sal });
  },
};
