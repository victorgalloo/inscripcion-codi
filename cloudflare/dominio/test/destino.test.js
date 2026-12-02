// node --test cloudflare/dominio/test/ — sin red: un fetch falso hace de CloudFront.
import assert from "node:assert/strict";
import { test } from "node:test";
import worker, { destino, reescribirLocation } from "../src/index.js";

const ORIGEN = "https://d3fv9aox1k7lu1.cloudfront.net";
const FRENTE = "https://hackathoncodi.superleads.mx";
const PANEL = "https://hackathoncodibackend.superleads.mx";

test("en el frente todo pasa igual, «/» incluida", () => {
  assert.equal(destino(`${FRENTE}/`, ORIGEN).href, `${ORIGEN}/`);
  assert.equal(destino(`${FRENTE}/?escuela=demo-abc12345`, ORIGEN).href, `${ORIGEN}/?escuela=demo-abc12345`);
  assert.equal(destino(`${FRENTE}/equipo?escuela=demo-abc12345`, ORIGEN).href, `${ORIGEN}/equipo?escuela=demo-abc12345`);
});

test("en el panel «/» es /equipo (con su consulta) y lo demás pasa igual", () => {
  assert.equal(destino(`${PANEL}/`, ORIGEN).href, `${ORIGEN}/equipo`);
  assert.equal(destino(`${PANEL}/?escuela=demo-abc12345`, ORIGEN).href, `${ORIGEN}/equipo?escuela=demo-abc12345`);
  assert.equal(destino("https://HackathonCodiBackend.superleads.mx/", ORIGEN).href, `${ORIGEN}/equipo`);
  for (const ruta of ["/api/config", "/api/equipo?escuela=demo-abc12345", "/equipo.js", "/privacidad", "/index.html"]) {
    assert.equal(destino(`${PANEL}${ruta}`, ORIGEN).href, `${ORIGEN}${ruta}`);
  }
});

test("/api/config va a la misma ruta en los dos nombres", () => {
  assert.equal(destino(`${FRENTE}/api/config`, ORIGEN).href, `${ORIGEN}/api/config`);
  assert.equal(destino(`${PANEL}/api/config`, ORIGEN).href, `${ORIGEN}/api/config`);
});

test("un Location que apunta a CloudFront sale con el nombre público; otro queda igual", () => {
  assert.equal(reescribirLocation(`${ORIGEN}/privacidad`, ORIGEN, PANEL), `${PANEL}/privacidad`);
  assert.equal(reescribirLocation(ORIGEN, ORIGEN, FRENTE), FRENTE);
  assert.equal(reescribirLocation("/equipo", ORIGEN, FRENTE), "/equipo");
  assert.equal(reescribirLocation("https://otro.example/x", ORIGEN, FRENTE), "https://otro.example/x");
  assert.equal(reescribirLocation(`${ORIGEN}.atacante.example/x`, ORIGEN, FRENTE), `${ORIGEN}.atacante.example/x`);
});

test("el Worker reescribe en el panel, agrega x-forwarded-host y no sigue redirecciones", async (t) => {
  const vistas = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    vistas.push({ url: String(url), init });
    return new Response(null, { status: 301, headers: { location: `${ORIGEN}/equipo/` } });
  });
  const r = await worker.fetch(new Request(`${PANEL}/?escuela=demo-abc12345`, { headers: { host: "x" } }), { ORIGEN });
  assert.equal(vistas[0].url, `${ORIGEN}/equipo?escuela=demo-abc12345`);
  assert.equal(vistas[0].init.headers.get("x-forwarded-host"), "hackathoncodibackend.superleads.mx");
  assert.equal(vistas[0].init.headers.get("host"), null);
  assert.equal(vistas[0].init.redirect, "manual");
  assert.equal(vistas[0].init.cache, "no-store");
  assert.equal(r.status, 301);
  assert.equal(r.headers.get("location"), `${PANEL}/equipo/`);
});

test("lo que el origen manda sin Cache-Control sale con no-cache; el que lo trae lo conserva", async (t) => {
  let cabeceras = {};
  t.mock.method(globalThis, "fetch", async () => new Response("x", { status: 200, headers: cabeceras }));
  const sin = await worker.fetch(new Request(`${FRENTE}/equipo.js`), { ORIGEN });
  assert.equal(sin.headers.get("cache-control"), "no-cache");
  cabeceras = { "cache-control": "no-store" };
  const con = await worker.fetch(new Request(`${FRENTE}/api/config`), { ORIGEN });
  assert.equal(con.headers.get("cache-control"), "no-store");
});
