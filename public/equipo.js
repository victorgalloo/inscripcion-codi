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

// ── Horas (hora del centro de México): sin segundos; las de hoy solo la hora, las de otro día con su fecha ──
const diaDe = (ms) => new Date(ms).toLocaleDateString("es-MX", { timeZone: ZONA });
const esHoy = (ms) => diaDe(ms) === diaDe(Date.now());
const fechaCorta = (ms) => new Date(ms).toLocaleDateString("es-MX", { timeZone: ZONA, day: "numeric", month: "short" }).replace(".", "");
function hora(ms) {
  if (typeof ms !== "number") return SIN_DATO;
  const hh = new Date(ms).toLocaleTimeString("es-MX", { timeZone: ZONA, hour: "numeric", minute: "2-digit" })
    .replace(/\s*([ap])\.\s?m\./i, (_, x) => ` ${x.toLowerCase()}. m.`);
  return esHoy(ms) ? hh : `${fechaCorta(ms)}, ${hh}`;
}
// La línea que separa los días en una lista de hechos.
function nombreDia(ms) {
  if (esHoy(ms)) return "Hoy";
  if (diaDe(ms) === diaDe(Date.now() - 86400000)) return "Ayer";
  const t = new Date(ms).toLocaleDateString("es-MX", { timeZone: ZONA, weekday: "long", day: "numeric", month: "short" }).replace(".", "");
  return t[0].toUpperCase() + t.slice(1);
}
// Hace cuánto, contra la hora en que la API armó la respuesta (así no depende del reloj de este equipo).
function haceCuanto(ms, ahora) {
  const s = Math.max(0, Math.round((ahora - ms) / 1000));
  if (s < 60) return `Hace ${s} s`;
  if (s < 3600) return `Hace ${Math.floor(s / 60)} min`;
  if (s < 86400) return `Hace ${Math.floor(s / 3600)} h`;
  const d = Math.floor(s / 86400);
  return d === 1 ? "Hace 1 día" : `Hace ${d} días`;
}
const num = (n) => (typeof n === "number" ? String(n) : SIN_DATO);
const familiasTexto = (n) => (n === 1 ? "1 familia" : `${n} familias`);
// Concordancia: «1 no quiere CoDi», «2 no quieren CoDi».
const cuantas = (n, uno, varios) => (typeof n === "number" ? `<b>${n}</b> ${n === 1 ? uno : varios}` : `<b>${SIN_DATO}</b> ${varios}`);
// En minúscula tras «Hace 20 s:», salvo que empiece con el nombre de una familia («Familia Navarro: …»).
const minuscula = (t) => (t && !/^Familia /.test(t) ? t[0].toLowerCase() + t.slice(1) : t);
// Rótulo corto del estado para la barra (una línea por agente); el nombre de la columna no cambia.
const CORTO = { trabajando: "Trabaja", esperando: "Espera", atorado: "Atorado", necesita_persona: "Al colegio" };

// ── Estado de la página ──
let ultimo = null;
let vista = "agentes";
let elegido = null; // id del agente cuya ficha está abierta
const dibujado = {}; // lo último que se pintó en cada zona: así no se redibuja (ni se pierde el foco) sin cambios

function pintar(zona, html) {
  if (dibujado[zona] === html) return;
  dibujado[zona] = html;
  const caja = $(zona);
  // Si el foco de teclado estaba en una tarjeta o un agente de esta zona, vuelve a la misma tras redibujar.
  const activo = document.activeElement;
  const enfocado = caja.contains(activo) && activo.dataset.agente ? activo.dataset.agente : null;
  caja.innerHTML = html;
  if (enfocado) caja.querySelector(`[data-agente="${CSS.escape(enfocado)}"]`)?.focus({ preventScroll: true });
}

// Lista de hechos con una línea por día cuando el día cambia.
function listaHechos(hs, quien) {
  let dia = null;
  return hs.map((h) => {
    const d = typeof h.en === "number" ? diaDe(h.en) : null;
    const linea = d && d !== dia ? `<li class="dia">${esc(nombreDia(h.en))}</li>` : "";
    if (d) dia = d;
    return linea + `<li class="${h.ok ? "" : "mal"}"><span class="hora">${esc(hora(h.en))}</span>` +
      `<span class="quien">${esc(quien(h))}</span><span class="texto">${esc(h.texto)}</span></li>`;
  }).join("");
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
  // Cada paso es un bloque que no se parte: el renglón solo se corta entre pasos.
  const pasos = [
    cuantas(m.contactadas, "contactada", "contactadas"), `→ ${cuantas(m.activando, "activando", "activando")}`,
    `→ ${cuantas(m.registradas, "registrada", "registradas")}`, `→ ${cuantas(m.primerCobro, "con primer cobro", "con primer cobro")}`,
  ];
  if (typeof m.facturadas === "number" && m.facturadas > 0) pasos.push(`· ${cuantas(m.facturadas, "facturada", "facturadas")}`);
  if (typeof m.noQuieren === "number" && m.noQuieren > 0) pasos.push(`· ${cuantas(m.noQuieren, "no quiere CoDi", "no quieren CoDi")}`);
  pintar("#embudo", `<span class="acumulado">Acumulado:</span>` + pasos.map((p) => `<span>${p}</span>`).join(""));
}

function dibujarLista(e) {
  pintar("#lista-agentes", e.agentes.map((a) => {
    const col = e.columnas.find((c) => c.id === a.estado);
    return `<li><button type="button" data-agente="${esc(a.id)}" aria-current="${a.id === elegido && vista === "ficha"}">` +
      `<span>${esc(a.nombre)}</span><span class="corto" title="${esc(col ? col.nombre : SIN_DATO)}">` +
      `${esc(CORTO[a.estado] || (col ? col.nombre : SIN_DATO))}</span></button></li>`;
  }).join(""));
}

// Una columna: título y cuenta juntos, debajo la nota; la que tiene tarjetas crece según cuántas trae.
function columna(atributos, nombre, n, nota, tarjetas) {
  const crece = n ? ` style="flex-grow: ${Math.min(n, 3)}"` : "";
  return `<section class="columna${n ? "" : " sin"}" ${atributos} aria-label="${esc(nombre)}"${crece}>` +
    `<header><h3>${esc(nombre)}</h3><span class="cuenta">${n}</span></header>` + nota +
    (n ? `<div class="tarjetas">${tarjetas}</div>` : "") + `</section>`;
}

// El pie de la tarjeta: sus familias; si no trae, lo último que hizo y hace cuánto (de sus `hechos`).
function pieDe(a, ahora) {
  const hoy = `${num(a.cuenta)} hoy`;
  if (a.familias.length) return `${familiasTexto(a.familias.length)} · ${hoy}`;
  const h = a.hechos[0];
  if (!h || typeof h.en !== "number") return `Sin familias · ${hoy}`;
  return `${haceCuanto(h.en, typeof ahora === "number" ? ahora : Date.now())}: ${minuscula(h.texto)}`;
}

function dibujarAgentes(e) {
  pintar("#columnas-agentes", e.columnas.map((c) => {
    const suyos = e.agentes.filter((a) => a.estado === c.id);
    const tarjetas = suyos.map((a) =>
      `<button type="button" class="tarjeta ${claseDe(a.estado)}" data-agente="${esc(a.id)}" data-columna="${esc(c.id)}">` +
      `<h4>${esc(a.nombre)}</h4><p class="papel">${esc(a.papel)}</p><p class="ahora">${esc(a.ahora ?? SIN_DATO)}</p>` +
      `<span class="pie">${esc(pieDe(a, e.generadoEn))}</span></button>`).join("");
    return columna(`data-columna="${esc(c.id)}"`, c.nombre, suyos.length, `<p class="regla">${esc(c.regla)}</p>`, tarjetas);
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
        `<span class="pie">${quien}</span><p>${esc(f.siguiente ?? SIN_DATO)}</p></article>`;
    }).join("");
    return columna(`data-etapa="${id}"`, nombre, suyas.length, suyas.length ? "" : `<p class="vacia">Ninguna familia</p>`, tarjetas);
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
    ? `<ol class="hechos">${listaHechos(a.hechos, (h) => (h.ok ? "hecho" : "salió mal"))}</ol>`
    : `<p class="vacia">Todavía no hace nada en este colegio.</p>`;
  pintar("#ficha", `<header><p class="rotulo">${esc(col ? col.nombre : SIN_DATO)} · ${num(a.cuenta)} hoy</p>` +
    `<h2>${esc(a.nombre)}</h2></header><p>${esc(a.papel)}</p>` +
    `<section><h3>Ahora</h3><p class="ahora">${esc(a.ahora ?? SIN_DATO)}</p></section>` +
    `<section><h3>Sus familias (${a.familias.length})</h3>${familias}</section>` +
    `<section><h3>Lo que ha hecho</h3>${hechos}</section>`);
}

function dibujarActividad(e) {
  pintar("#actividad", e.actividad.length
    ? listaHechos(e.actividad.slice(0, MAX_ACTIVIDAD), (h) => h.agenteNombre || "Inscrito")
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
    decir(`No se pudo leer el equipo: ${err.message}`);
  }
}

// ── Botones de demostración (rutas de demo que ya existen) ──
// El aviso bajo los botones: con ✓ verde si la acción salió bien.
function decir(t, ok = false) {
  const p = $("#demo-estado");
  p.textContent = t;
  p.classList.toggle("ok", ok);
}

// Lo que regresa una acción: el texto de lo que pasó, o `nada(…)` si no había a quién moverle algo.
const nada = (texto) => ({ texto, ok: false });

const acciones = {
  // La primera familia contactada que no ha contestado dice su banco; si no queda, una atorada dice que ya pudo.
  async contesta() {
    const { adopcion } = await leerTablero();
    const familias = adopcion.familias;
    const sinContestar = familias.find((f) => f.etapa === "contactada" && f.agente === "campana");
    const atorada = familias.find((f) => f.etapa === "activando" && f.pasoAtorado);
    const [f, texto] = sinContestar ? [sinContestar, "Tengo BBVA"] : atorada ? [atorada, "Listo, ya lo activé"] : [];
    if (!f) return nada("Ya contestaron todas las familias de la campaña.");
    await api("/api/demo/adopcion/respuesta", { familiaId: f.familiaId, texto });
    return `${f.familia} escribió: «${texto}».`;
  },
  // Una familia que va activando (o recién contactada) pide ayuda con un paso.
  async atora() {
    const { adopcion } = await leerTablero();
    const familias = adopcion.familias;
    const f = familias.find((x) => x.etapa === "activando" && !x.pasoAtorado && x.agente === "seguimiento") ||
      familias.find((x) => x.etapa === "contactada");
    if (!f) return nada("No hay una familia activando CoDi que se pueda atorar.");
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
    if (!c) return nada("Las colegiaturas del mes ya se pagaron o pasaron al colegio.");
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
    return nada("Ningún cobro CoDi espera pago. Prueba «Una familia contesta» o «Llega el día de la colegiatura».");
  },
};

for (const [id, fn] of Object.entries(acciones)) {
  const b = $(`#btn-${id}`);
  // Mientras trabaja queda «ocupado» (aria-disabled, no disabled: así el foco de teclado no se pierde). Al terminar,
  // si se tocó con el ratón o el dedo, suelta el foco para que no se quede marcado; con teclado el foco se queda.
  b.onclick = async (ev) => {
    if (b.getAttribute("aria-disabled") === "true") return;
    b.setAttribute("aria-disabled", "true");
    try {
      const r = await fn();
      if (typeof r === "string") decir(r, true);
      else decir(r.texto, r.ok);
    } catch (err) {
      decir(`No se pudo: ${err.message}`);
    } finally {
      b.removeAttribute("aria-disabled");
      if (ev.detail > 0) b.blur();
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
