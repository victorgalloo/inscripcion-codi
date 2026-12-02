// «Equipo»: el panel del colegio donde se ve trabajar a los agentes de Inscrito. Sin frameworks: todo lo que se
// dibuja sale de GET /api/equipo (aws/inscrito/equipo.py), que lo arma con el tablero de la escuela. Aquí no hay
// cifras: lo que la API no sabe llega como null y se dice «sin dato».
// Los botones de demostración solo usan rutas de demo que ya existían (/api/demo/*).

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const SIN_DATO = "sin dato";
const CADA_MS = 2500;
const MAX_ACTIVIDAD = 12; // en pantalla; la API trae más
const ZONA = "America/Mexico_City";

// ── La escuela de esta visita: la del parámetro, o una demo nueva que queda en la dirección ──
const params = new URLSearchParams(location.search);
function nuevaEscuela() {
  const a = "abcdefghijklmnopqrstuvwxyz0123456789";
  const r = crypto.getRandomValues(new Uint8Array(12));
  return "demo-" + Array.from(r, (b) => a[b % a.length]).join("");
}
const valida = (e) => /^demo-[a-z0-9]{8,24}$/.test(e || "");
const pedida = params.get("escuela");
const escuela = valida(pedida) ? pedida : nuevaEscuela();
const nueva = escuela !== pedida;
sessionStorage.setItem("escuela", escuela); // la portada y sus pestañas leen la escuela de aquí
if (nueva) {
  const u = new URL(location.href);
  u.searchParams.set("escuela", escuela);
  history.replaceState(null, "", u);
}
// Regreso a la demo: en el nombre del panel («…backend.»), al nombre del frente; si no, a «/» del mismo sitio.
const frente = location.hostname.includes("backend.") ? `${location.protocol}//${location.hostname.replace("backend.", ".")}` : "";
$("#volver").href = `${frente}/?escuela=${encodeURIComponent(escuela)}`;

async function api(ruta, cuerpo) {
  const res = await fetch(ruta, cuerpo
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ escuela, ...cuerpo }) }
    : undefined);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}
const leerEquipo = () => api(`/api/equipo?escuela=${encodeURIComponent(escuela)}`);
const leerTablero = () => api(`/api/tablero?escuela=${encodeURIComponent(escuela)}`);

// ── Horas (hora del centro de México) ──
function hora(ms) {
  if (typeof ms !== "number") return SIN_DATO;
  const d = new Date(ms);
  const dia = (x) => x.toLocaleDateString("es-MX", { timeZone: ZONA });
  const hh = d.toLocaleTimeString("es-MX", { timeZone: ZONA, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return dia(d) === dia(new Date()) ? hh : `${d.toLocaleDateString("es-MX", { timeZone: ZONA, day: "numeric", month: "short" })} ${hh}`;
}
const num = (n) => (typeof n === "number" ? String(n) : SIN_DATO);
const familiasTexto = (n) => (n === 1 ? "1 familia" : `${n} familias`);

// ── Estado de la página ──
let ultimo = null;
let vista = "agentes";
let elegido = null; // id del agente cuya ficha está abierta
const dibujado = {}; // lo último que se pintó en cada zona: así no se redibuja (ni se pierde el foco) sin cambios

function pintar(zona, html) {
  if (dibujado[zona] === html) return;
  dibujado[zona] = html;
  $(zona).innerHTML = html;
}

const ETAPAS = [
  ["contactada", "Contactadas"],
  ["activando", "Activando CoDi"],
  ["registrada", "Registradas en CoDi"],
  ["primer_cobro", "Primer cobro"],
];

function claseDe(estado) {
  return estado === "atorado" ? "atorado" : estado === "necesita_persona" ? "persona" : "";
}

function dibujarArriba(e) {
  $("#colegio").textContent = e.colegio || SIN_DATO;
  const r = e.registradas || {};
  const cifra = $("#cifra");
  cifra.textContent = typeof r.de === "number" ? `${r.n} de ${r.de}` : SIN_DATO;
  cifra.classList.toggle("verde", typeof r.de === "number" && r.n > 0);
  const m = e.embudo || {};
  const partes = [
    `<b>${num(m.contactadas)}</b> contactadas`, `<b>${num(m.activando)}</b> activando`,
    `<b>${num(m.registradas)}</b> registradas`, `<b>${num(m.primerCobro)}</b> con primer cobro`,
  ];
  let linea = partes.join(" → ");
  if (typeof m.facturadas === "number" && m.facturadas > 0) linea += ` · <b>${m.facturadas}</b> facturadas`;
  if (typeof m.noQuieren === "number" && m.noQuieren > 0) linea += ` · <b>${m.noQuieren}</b> no quieren CoDi`;
  pintar("#embudo", `${linea} <span class="rotulo">(acumulado)</span>`);
}

function dibujarLista(e) {
  pintar("#lista-agentes", e.agentes.map((a) => {
    const col = e.columnas.find((c) => c.id === a.estado);
    return `<li><button type="button" data-agente="${esc(a.id)}" aria-current="${a.id === elegido && vista === "ficha"}">` +
      `<span>${esc(a.nombre)}</span><span class="rotulo">${esc(col ? col.nombre : SIN_DATO)}</span></button></li>`;
  }).join(""));
}

function dibujarAgentes(e) {
  pintar("#columnas-agentes", e.columnas.map((c) => {
    const suyos = e.agentes.filter((a) => a.estado === c.id);
    const tarjetas = suyos.map((a) =>
      `<button type="button" class="tarjeta ${claseDe(a.estado)}" data-agente="${esc(a.id)}" data-columna="${esc(c.id)}">` +
      `<h4>${esc(a.nombre)}</h4><p>${esc(a.papel)}</p><p class="ahora">${esc(a.ahora ?? SIN_DATO)}</p>` +
      `<span class="rotulo">${familiasTexto(a.familias.length)} · ${num(a.cuenta)} hoy</span></button>`).join("");
    return `<section class="columna" data-columna="${esc(c.id)}" aria-label="${esc(c.nombre)}">` +
      `<header><h3>${esc(c.nombre)}</h3><span class="rotulo">${suyos.length}</span></header>` +
      (tarjetas || `<p class="vacia">Nadie aquí</p>`) +
      `<p class="regla">${esc(c.regla)}</p></section>`;
  }).join(""));
}

function dibujarFamilias(e) {
  pintar("#columnas-familias", ETAPAS.map(([id, nombre]) => {
    const suyas = e.familias.filter((f) => f.etapa === id);
    const tarjetas = suyas.map((f) => {
      const clase = f.situacion === "atorada" ? "atorado" : f.situacion === "para_el_colegio" ? "persona" : "";
      const quien = f.agenteNombre ? `La trae: ${esc(f.agenteNombre)}` : "Ningún agente la trae ahora";
      const marca = id === "registrada" || id === "primer_cobro" ? `<span class="marca-hecho">✓ ${esc(f.paso)}</span>` : `<p>${esc(f.paso)}</p>`;
      return `<article class="tarjeta ${clase}" data-familia="${esc(f.id)}"><h4>${esc(f.familia)}</h4>${marca}` +
        `<span class="rotulo">${quien}</span><p>${esc(f.siguiente ?? SIN_DATO)}</p></article>`;
    }).join("");
    return `<section class="columna" data-etapa="${id}" aria-label="${nombre}">` +
      `<header><h3>${nombre}</h3><span class="rotulo">${suyas.length}</span></header>` +
      (tarjetas || `<p class="vacia">Ninguna familia</p>`) + `</section>`;
  }).join(""));
  const no = e.familias.filter((f) => f.etapa === "no_quiere");
  pintar("#no-quieren", no.length ? `<strong>No quieren CoDi:</strong> ${no.map((f) => esc(f.familia)).join(", ")}. ` +
    "Nadie les vuelve a escribir; si escriben, se les contesta." : "");
}

function dibujarFicha(e) {
  const a = e.agentes.find((x) => x.id === elegido);
  const tab = $("#tab-ficha");
  if (!a) {
    tab.hidden = true;
    return;
  }
  tab.hidden = false;
  tab.textContent = `Ficha: ${a.nombre}`;
  const col = e.columnas.find((c) => c.id === a.estado);
  const familias = a.familias.length
    ? `<ul>${a.familias.map((f) => `<li class="tarjeta ${f.situacion === "atorada" ? "atorado" : f.situacion === "para_el_colegio" ? "persona" : ""}">` +
      `<h4>${esc(f.familia)}</h4><p>${esc(f.paso)}</p><p>${esc(f.siguiente ?? SIN_DATO)}</p></li>`).join("")}</ul>`
    : `<p class="vacia">No trae familias ahora.</p>`;
  const hechos = a.hechos.length
    ? `<ol class="hechos">${a.hechos.map((h) => `<li class="${h.ok ? "" : "mal"}"><span class="hora">${esc(hora(h.en))}</span>` +
      `<span class="quien">${h.ok ? "hecho" : "salió mal"}</span><span class="texto">${esc(h.texto)}</span></li>`).join("")}</ol>`
    : `<p class="vacia">Todavía no hace nada en este colegio.</p>`;
  pintar("#ficha", `<header><p class="rotulo">${esc(col ? col.nombre : SIN_DATO)} · ${num(a.cuenta)} hoy</p>` +
    `<h2>${esc(a.nombre)}</h2></header><p>${esc(a.papel)}</p>` +
    `<section><h3>Ahora</h3><p class="ahora">${esc(a.ahora ?? SIN_DATO)}</p></section>` +
    `<section><h3>Sus familias (${a.familias.length})</h3>${familias}</section>` +
    `<section><h3>Lo que ha hecho</h3>${hechos}</section>`);
}

function dibujarActividad(e) {
  pintar("#actividad", e.actividad.length
    ? e.actividad.slice(0, MAX_ACTIVIDAD).map((h) => `<li class="${h.ok ? "" : "mal"}"><span class="hora">${esc(hora(h.en))}</span>` +
      `<span class="quien">${esc(h.agenteNombre || "Inscrito")}</span><span class="texto">${esc(h.texto)}</span></li>`).join("")
    : `<li><span class="texto">Todavía no pasa nada en este colegio.</span></li>`);
}

function dibujar(e) {
  ultimo = e;
  dibujarArriba(e);
  dibujarLista(e);
  dibujarAgentes(e);
  dibujarFamilias(e);
  dibujarFicha(e);
  dibujarActividad(e);
}

function mostrar(v) {
  vista = v;
  for (const id of ["agentes", "familias", "ficha"]) {
    $(`#vista-${id}`).hidden = id !== v;
    $(`#tab-${id}`).setAttribute("aria-selected", String(id === v));
  }
  if (ultimo) dibujar(ultimo);
}
function abrirFicha(id) {
  elegido = id;
  if (ultimo) dibujarFicha(ultimo);
  mostrar("ficha");
}
$("#tab-agentes").onclick = () => mostrar("agentes");
$("#tab-familias").onclick = () => mostrar("familias");
$("#tab-ficha").onclick = () => mostrar("ficha");
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-agente]");
  if (b) abrirFicha(b.dataset.agente);
});

async function refrescar() {
  try {
    dibujar(await leerEquipo());
  } catch (err) {
    $("#demo-estado").textContent = `No se pudo leer el equipo: ${err.message}`;
  }
}

// ── Botones de demostración (rutas de demo que ya existen) ──
const decir = (t) => { $("#demo-estado").textContent = t; };

const acciones = {
  // La primera familia contactada que no ha contestado dice su banco; si no queda, una atorada dice que ya pudo.
  async contesta() {
    const { adopcion } = await leerTablero();
    const familias = adopcion.familias;
    const sinContestar = familias.find((f) => f.etapa === "contactada" && f.agente === "campana");
    const atorada = familias.find((f) => f.etapa === "activando" && f.pasoAtorado);
    const [f, texto] = sinContestar ? [sinContestar, "Tengo BBVA"] : atorada ? [atorada, "Listo, ya lo activé"] : [];
    if (!f) return "Ya contestaron todas las familias de la campaña.";
    await api("/api/demo/adopcion/respuesta", { familiaId: f.familiaId, texto });
    return `${f.familia} escribió: «${texto}».`;
  },
  // Una familia que va activando (o recién contactada) pide ayuda con un paso.
  async atora() {
    const { adopcion } = await leerTablero();
    const familias = adopcion.familias;
    const f = familias.find((x) => x.etapa === "activando" && !x.pasoAtorado && x.agente === "seguimiento") ||
      familias.find((x) => x.etapa === "contactada");
    if (!f) return "No hay una familia activando CoDi que se pueda atorar.";
    const texto = "No me aparece la opción de CoDi en la app";
    await api("/api/demo/adopcion/respuesta", { familiaId: f.familiaId, texto });
    return `${f.familia} escribió: «${texto}».`;
  },
  // Adelanta el calendario de una colegiatura sin pagar: si la familia dio su sí, hasta su cobro CoDi.
  async dia() {
    const { colegiaturas } = await leerTablero();
    const pendientes = colegiaturas.filter((c) => !c.pagada && !c.hechos.includes("escalar_colegio"));
    const conSi = pendientes.find((c) => c.plan.codiActivo && c.plan.aceptoCobroCodi && !c.cobros.length);
    const c = conSi || pendientes[0];
    if (!c) return "Las colegiaturas del mes ya se pagaron o pasaron al colegio.";
    const antes = c.cobros.length;
    let r = null;
    for (let i = 0; i < 8; i++) {
      r = await api("/api/demo/colegiatura/avanzar", { colegiaturaId: c.id });
      if (!conSi || !r.paso || r.colegiatura.cobros.length > antes) break;
    }
    return `Colegiatura de ${c.plan.alumno}: ${r && r.paso ? "el agente de cobranza ya hizo su paso" : "ya no le quedan pasos"}.`;
  },
  // Paga lo que esté esperando pago: el cobro de prueba de una familia activando, una colegiatura o una inscripción.
  async pago() {
    const t = await leerTablero();
    for (const f of t.adopcion.familias.filter((x) => x.etapa === "activando" && x.banco && !x.pasoAtorado)) {
      try {
        await api("/api/demo/adopcion/prueba", { familiaId: f.familiaId, resultado: "pagado" });
        return `${f.familia} pagó su cobro de prueba.`;
      } catch { /* su banco no tiene cobro de prueba: sigue con la siguiente */ }
    }
    const c = t.colegiaturas.find((x) => !x.pagada && x.cobros.some((k) => k.id));
    if (c) {
      await api("/api/demo/colegiatura/aceptar", { colegiaturaId: c.id });
      return `La familia de ${c.plan.alumno} aceptó el cobro CoDi de su colegiatura.`;
    }
    const l = t.leads.find((x) => x.etapa === "cobro_enviado" && x.cobro && (x.cobro.estado || "vigente") === "vigente");
    if (l) {
      await api("/api/demo/aceptar", { leadId: l.id });
      return `${l.familia} aceptó el cobro CoDi de su inscripción.`;
    }
    return "Ningún cobro CoDi espera pago. Prueba «Una familia contesta» o «Llega el día de la colegiatura».";
  },
};

for (const [id, fn] of Object.entries(acciones)) {
  const b = $(`#btn-${id}`);
  b.onclick = async () => {
    b.disabled = true;
    try {
      decir(await fn());
    } catch (err) {
      decir(`No se pudo: ${err.message}`);
    } finally {
      b.disabled = false;
      await refrescar();
    }
  };
}

// ── Arranque ──
(async () => {
  let config = null;
  try {
    config = await api("/api/config");
  } catch { /* sin configuración: solo se lee */ }
  const demo = config?.proveedor === "mock";
  if (!demo) {
    for (const b of document.querySelectorAll(".demo button")) b.disabled = true;
    decir("Los botones de demostración solo funcionan con CoDi simulado.");
  } else {
    try {
      // Colegio nuevo (o vacío): las familias de ejemplo, como la portada y su pestaña «Adopción».
      const t = await leerTablero();
      if (!t.escuela) await api("/api/demo/iniciar", {});
      if (!t.adopcion.familias.length && !t.colegiaturas.length) await api("/api/demo/adopcion/iniciar", {});
    } catch (err) {
      decir(`No se pudo preparar la demostración: ${err.message}`);
    }
  }
  await refrescar();
  setInterval(refrescar, CADA_MS);
})();
