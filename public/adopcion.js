// Modo «Adopción»: el equipo de agentes que acompaña a cada familia a registrarse en CoDi. El embudo
// (contactadas → activando → registradas → primer cobro, y aparte las que no quisieron) vive en la Lambda
// (aws/inscrito/embudo.py); aquí solo se dibuja y se simula lo que contesta la familia. Familias ficticias.
//
// La pestaña solo aparece si /api/config trae «ia»: el mismo public/ lo sirve el Worker de Cloudflare, que no
// tiene las rutas /api/demo/adopcion/*. El selector de pestañas vive en contacto.js; este módulo no lo cambia:
// escucha su evento «modo» y se oculta cuando se elige otra pestaña.

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const hora = (seg) => new Date(seg * 1000).toLocaleString("es-MX", {
  timeZone: "America/Mexico_City", weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const escuela = () => sessionStorage.getItem("escuela");

const ETAPA = {
  contactada: "Contactada",
  activando: "Activando CoDi",
  registrada: "Registrada en CoDi",
  primer_cobro: "Primer cobro con CoDi",
  no_quiere: "No quiso CoDi",
};
const AGENTE = { campana: "Agente de campaña", seguimiento: "Agente de seguimiento", soporte: "Agente de soporte" };
const INTENCION = {
  dice_banco: "Dijo su banco",
  atorado: "Necesita ayuda con un paso",
  duda: "Tiene una duda",
  no_quiere: "No quiere usar CoDi",
  otro: "No quedó claro qué necesita",
};
const DUDA = {
  seguridad: "Pregunta si es seguro",
  costo: "Pregunta si cuesta o cobra comisión",
  que_es: "Pregunta qué es CoDi",
  datos: "Pregunta qué datos le piden",
};
const escrito = (f) => (f === "grok" ? "la IA" : "una respuesta preparada (sin IA)");
const FRASES = ["Tengo Banorte", "No me sale", "¿Es seguro?", "Ya no quiero"];

let familias = [];
let estado = null; // último bloque «adopcion» del tablero
let elegida = null; // familiaId
let ultimo = null; // lo que hizo el agente en la última acción de esta pestaña
let ia = null; // /api/config → ia
let ocupado = false;
let cargaAutomatica = false;

async function api(ruta, cuerpo) {
  const res = await fetch(ruta, cuerpo
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ escuela: escuela(), ...cuerpo }) }
    : undefined);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.status);
  return data;
}

// Solo se redibuja lo que cambió: el refresco no borra lo que se está escribiendo ni mueve el foco.
function poner(sel, html) {
  const el = $(sel);
  if (el.dataset.html !== html) {
    el.innerHTML = html;
    el.dataset.html = html;
    return true;
  }
  return false;
}

function kpi(valor, etiqueta, ok = false) {
  return `<div class="kpi${ok ? " ok" : ""}"><b>${esc(valor)}</b><small>${esc(etiqueta)}</small></div>`;
}

function dibujarNumeros(e) {
  poner("#ad-embudo",
    kpi(e.contactadas, "familias contactadas") +
    kpi(e.activando, "activando CoDi") +
    kpi(e.registradas, "registradas en CoDi", e.registradas > 0) +
    kpi(e.primerCobro, "con su primer cobro por CoDi", e.primerCobro > 0));
  const gasto = ia && ia.gastoUSD != null ? `US$${ia.gastoUSD.toFixed(2)} de US$${ia.topeUSD}` : "sin dato";
  poner("#ad-aparte",
    kpi(e.noQuieren, "no quisieron CoDi") +
    kpi(gasto, `gastado en IA del tope · ${ia?.configurada ? "Respuestas escritas con IA" : "Respuestas escritas con plantillas"}`));
}

function fichaCorta(f) {
  const atoro = f.pasoAtorado ? ` · se atoró en el paso ${f.pasoAtorado}` : "";
  const quien = f.agente ? AGENTE[f.agente] : "Ya nadie la sigue";
  return `<button data-id="${esc(f.familiaId)}" aria-pressed="${f.familiaId === elegida}">
    <b>${esc(f.familia)} · ${esc(f.alumno)}</b>
    <span><span class="chip${f.etapa === "registrada" || f.etapa === "primer_cobro" ? " si" : ""}">${esc(ETAPA[f.etapa] ?? f.etapa)}</span></span>
    <small>${esc(f.banco ? `Banco: ${f.banco}` : "Aún no dice su banco")}${esc(atoro)}</small>
    <small>${esc(quien)} · cel. ${esc(f.celular)}</small>
  </button>`;
}

function burbuja(m) {
  const quien = m.de === "agente"
    ? `<small>${esc(AGENTE[m.agente] ?? "Agente")} · lo escribió ${esc(escrito(m.fuente))}</small>` : "";
  return `<div class="msg ${m.de === "agente" ? "agente" : "familia"}">${quien}${esc(m.texto)}<span class="hora">${esc(hora(m.en))}</span></div>`;
}

const CONSENTIMIENTO = {
  si: "Contestó que sí al cobro por CoDi",
  no: "Contestó que no al cobro por CoDi",
  retira: "Ya no quiere el cobro por CoDi",
};

function entendio(i, consentimiento) {
  if (!i) return "";
  const paso = i.paso ? `Se atoró en el paso ${i.paso}` : i.intencion === "atorado" ? "No dijo en qué paso" : "—";
  const duda = i.duda ? DUDA[i.duda] ?? `Pregunta: ${i.duda}` : "—";
  return `<dl>
    <dt>Qué quiere</dt><dd>${esc(CONSENTIMIENTO[consentimiento] ?? INTENCION[i.intencion] ?? i.intencion)}</dd>
    <dt>Banco</dt><dd>${esc(i.banco ?? "No nombró un banco de la lista")}</dd>
    <dt>Paso</dt><dd>${esc(paso)}</dd>
    <dt>Duda</dt><dd>${esc(duda)}</dd>
  </dl>`;
}

function dibujarDetalle(f) {
  if (!f) {
    poner("#ad-detalle", `<article class="familia"><p class="muted">Elige una familia para ver su conversación y contestar como ella.</p></article>`);
    return;
  }
  const u = ultimo && ultimo.familiaId === f.familiaId ? ultimo : null;
  let hecho = "";
  if (u?.error) {
    hecho = `<article class="familia"><b>No se pudo</b><p>${esc(u.error)}</p></article>`;
  } else if (u) {
    hecho = `<article class="familia">
      <b>${esc(u.titulo)}</b>
      ${u.interpretacion ? `<small>Qué entendió el agente</small>${entendio(u.interpretacion, u.consentimiento)}` : ""}
      ${u.mensaje ? `<small>Qué contestó</small><div class="ultimo">${esc(u.mensaje)}</div>
        <small>Lo escribió ${esc(escrito(u.fuente))} · ${esc(AGENTE[u.agente] ?? "")}</small>`
        : `<p class="muted">El agente no tiene nada que mandarle ahora.</p>`}
    </article>`;
  }
  const puedePagar = f.etapa === "activando" && f.banco;
  poner("#ad-detalle", `${hecho}
    <article class="familia">
      <header><div><b>${esc(f.familia)} · ${esc(f.alumno)}</b><small>Celular ${esc(f.celular)}</small></div>
        <span class="chip${f.etapa === "registrada" || f.etapa === "primer_cobro" ? " si" : ""}">${esc(ETAPA[f.etapa] ?? f.etapa)}</span></header>
      <dl>
        <dt>Banco</dt><dd>${esc(f.banco ?? "Aún no lo dice")}</dd>
        <dt>Se atoró</dt><dd>${esc(f.pasoAtorado ? `En el paso ${f.pasoAtorado}` : "No")}</dd>
        <dt>Su duda</dt><dd>${esc(f.duda ? DUDA[f.duda] ?? f.duda : "Ninguna")}</dd>
        <dt>La atiende</dt><dd>${esc(f.agente ? AGENTE[f.agente] : "Ya nadie la sigue")}</dd>
        ${f.etapa === "registrada" || f.etapa === "primer_cobro"
          ? `<dt>Cobro por CoDi</dt><dd>${esc(f.pregunta ? "Falta que conteste sí o no" : f.aceptoCobroCodi ? "Dijo que sí" : "Dijo que no")}</dd>` : ""}
        <dt>Qué sigue</dt><dd>${esc(f.siguiente)}</dd>
      </dl>
      <div class="acciones">
        <button data-accion="prueba" ${puedePagar ? "" : "disabled"}>Pagó el cobro de prueba</button>
        <button data-accion="avanzar">Siguiente paso del agente</button>
      </div>
    </article>`);
}

function dibujarTelefono(f) {
  $("#ad-titulo").textContent = f ? `${f.familia} · ${f.alumno}` : "Elige una familia";
  const chat = $("#ad-chat");
  const cambio = poner("#ad-chat", f
    ? f.conversacion.map(burbuja).join("")
    : `<p class="muted">Aquí ves lo que se escriben la familia y los agentes.</p>`);
  if (cambio) chat.scrollTop = chat.scrollHeight;
  const frases = f ? [...FRASES, ...(f.pregunta ? ["Sí", "No"] : [])] : [];
  poner("#ad-frases", frases.map((t) => `<button type="button" data-frase="${esc(t)}">${esc(t)}</button>`).join(""));
  for (const el of $("#ad-form").elements) el.disabled = !f;
}

function dibujar(a) {
  estado = a ?? null;
  familias = a?.familias ?? [];
  dibujarNumeros(a?.embudo ?? { contactadas: 0, activando: 0, registradas: 0, primerCobro: 0, noQuieren: 0 });
  $("#ad-iniciar").textContent = familias.length ? "Volver a cargar las familias de ejemplo" : "Cargar familias de ejemplo";
  if (elegida && !familias.some((f) => f.familiaId === elegida)) elegida = null;
  poner("#ad-familias", familias.length
    ? familias.map(fichaCorta).join("")
    : `<p class="muted">Carga las familias de ejemplo para ver a los agentes trabajar.</p>`);
  const f = familias.find((x) => x.familiaId === elegida);
  dibujarTelefono(f);
  dibujarDetalle(f);
}

async function leerIa() {
  try {
    ia = (await api("/api/config")).ia ?? null;
  } catch {
    /* se queda el último dato */
  }
}

async function refrescar() {
  if ($("#modo-adopcion").hidden || !escuela()) return;
  try {
    const e = await api(`/api/tablero?escuela=${encodeURIComponent(escuela())}`);
    // La primera vez se cargan solas, cuando la página ya inició la demo (si no, iniciarla las borraría).
    if (!cargaAutomatica && e.leads?.length && !e.adopcion?.familias?.length) {
      cargaAutomatica = true;
      await accion(() => api("/api/demo/adopcion/iniciar", {}));
      return;
    }
    dibujar(e.adopcion);
  } catch {
    /* sin conexión: reintenta en el siguiente ciclo */
  }
}

async function accion(fn) {
  if (ocupado) return;
  ocupado = true;
  try {
    await fn();
  } catch (e) {
    ultimo = { familiaId: elegida, error: e.message };
  } finally {
    ocupado = false;
    await leerIa();
    await refrescar();
  }
}

async function contestar(texto) {
  const familiaId = elegida;
  if (!familiaId || !texto.trim()) return;
  await accion(async () => {
    const r = await api("/api/demo/adopcion/respuesta", { familiaId, texto });
    ultimo = { familiaId, titulo: `La familia escribió: «${texto}»`, ...r };
  });
}

// ── Eventos ──
$("#ad-iniciar").onclick = () => accion(async () => {
  await api("/api/demo/adopcion/iniciar", {});
  ultimo = null;
});
$("#ad-familias").onclick = (ev) => {
  const b = ev.target.closest("button[data-id]");
  if (!b) return;
  elegida = b.dataset.id;
  dibujar(estado);
  refrescar();
  $("#ad-texto").focus();
};
$("#ad-frases").onclick = (ev) => {
  const b = ev.target.closest("button[data-frase]");
  if (b) contestar(b.dataset.frase);
};
$("#ad-form").onsubmit = (ev) => {
  ev.preventDefault();
  const input = $("#ad-texto");
  const texto = input.value;
  input.value = "";
  contestar(texto);
};
$("#ad-detalle").onclick = (ev) => {
  const b = ev.target.closest("button[data-accion]");
  if (!b || !elegida) return;
  const familiaId = elegida;
  if (b.dataset.accion === "prueba") {
    accion(async () => {
      const r = await api("/api/demo/adopcion/prueba", { familiaId, resultado: "pagado" });
      ultimo = { familiaId, titulo: "La familia pagó el cobro de prueba", ...r };
    });
  } else {
    accion(async () => {
      const r = await api("/api/demo/adopcion/avanzar", { familiaId });
      ultimo = { familiaId, titulo: "Siguiente paso del agente", ...r };
    });
  }
};

// ── Pestaña ──
const tab = $("#tab-adopcion");
const OTRAS = ["inscripcion", "contacto", "colegiaturas"];

function mostrar() {
  for (const m of OTRAS) {
    $(`#modo-${m}`).hidden = true;
    $(`#tab-${m}`).setAttribute("aria-selected", "false");
  }
  $("#modo-adopcion").hidden = false;
  tab.setAttribute("aria-selected", "true");
  const u = new URL(location.href);
  u.searchParams.set("modo", "adopcion");
  history.replaceState(null, "", u);
  window.dispatchEvent(new CustomEvent("modo", { detail: "adopcion" }));
  refrescar();
}

// contacto.js cambia de pestaña y avisa con «modo»: si es otra, esta se oculta.
window.addEventListener("modo", (ev) => {
  if (ev.detail === "adopcion") return;
  $("#modo-adopcion").hidden = true;
  tab.setAttribute("aria-selected", "false");
});
tab.onclick = mostrar;

(async () => {
  let config = null;
  try {
    config = await api("/api/config");
  } catch {
    return;
  }
  if (!config || !("ia" in config)) return; // el Worker de Cloudflare no tiene estas rutas: la pestaña no aparece
  ia = config.ia;
  tab.hidden = false;
  const modo = new URLSearchParams(location.search).get("modo");
  if (!modo || modo === "adopcion") mostrar(); // primera pestaña: abre primero si nadie pidió otra
  setInterval(refrescar, 3000);
})();
