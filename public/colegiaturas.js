// Modo «Colegiaturas»: el agente de cobranza lleva la colegiatura del mes de cada familia (avisos,
// push CoDi el día de pago, reintentos, aviso al colegio) y el agente de adopción entra antes con
// quien aún no tiene CoDi. En la demo el reloj avanza a mano; todo el estado vive en el Worker
// (src/agenda-cobranza.ts) y aquí solo se dibuja. Familias ficticias.

const $ = (s) => document.querySelector(s);
const pesos = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN" });
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const fecha = (seg) => new Date(seg * 1000).toLocaleString("es-MX", {
  timeZone: "America/Mexico_City", weekday: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];

// Mismo orden que el calendario de src/cobranza.ts.
const PASOS = [
  ["adopcion", "D-5", "Agente de adopción: guía para activar CoDi"],
  ["aviso_previo", "D-3", "Aviso: «el día de pago te llega la solicitud CoDi»"],
  ["aviso_vispera", "D-1", "Aviso de víspera"],
  ["cobro_dia", "Día 9:00", "Push CoDi + WhatsApp (con pronto pago)"],
  ["reintento_tarde", "Día 18:00", "Push CoDi nuevo"],
  ["reintento_siguiente", "D+1", "Push CoDi + QR de respaldo"],
  ["ultimo_aviso", "D+3", "Push CoDi + QR + liga de pago"],
  ["escalar_colegio", "D+5", "Pasa al colegio; el agente deja de insistir"],
];
const NOMBRE = Object.fromEntries(PASOS.map(([t, , n]) => [t, n]));

const escuela = () => sessionStorage.getItem("escuela");

async function api(ruta, cuerpo) {
  const res = await fetch(ruta, cuerpo
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ escuela: escuela(), ...cuerpo }) }
    : undefined);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.status);
  return data;
}

let ocupado = false;
async function accion(fn) {
  if (ocupado) return;
  ocupado = true;
  try {
    await fn();
  } catch (e) {
    alert(`No se pudo: ${e.message}`);
  } finally {
    ocupado = false;
    await refrescar();
  }
}

function kpi(valor, etiqueta, ok = false) {
  return `<div class="kpi${ok ? " ok" : ""}"><b>${esc(valor)}</b><small>${esc(etiqueta)}</small></div>`;
}

function dibujarResumen(r) {
  poner("#col-resumen", r.familias
    ? kpi(`${r.conCodi} de ${r.familias}`, "familias con CoDi (agente de adopción)", r.conCodi === r.familias) +
      kpi(`${r.pagadas} de ${r.familias}`, "colegiaturas pagadas", r.pagadas === r.familias) +
      kpi(r.pagadasALaPrimera, "pagadas al primer push") +
      kpi(r.cobrosCodi, "cobros CoDi enviados") +
      kpi(pesos(r.montoCobradoMXN), "cobrado · comisión $0", r.montoCobradoMXN > 0) +
      kpi(r.paraElColegio, "pasan al colegio")
    : "");
}

function estado(c) {
  if (c.pagada) return `<span class="chip si">✓ Pagada · ${esc(NOMBRE[c.pagadaCon] ?? "")}</span>`;
  if (c.hechos.includes("escalar_colegio")) return `<span class="chip">Con el colegio</span>`;
  return `<span class="chip">Por cobrar</span>`;
}

function tarjeta(c) {
  const p = c.plan;
  const pasos = PASOS.filter(([t]) => t !== "adopcion" || !p.codiActivo || c.hechos.includes("adopcion"));
  const siguiente = c.pagada ? undefined : pasos.find(([t]) => !c.hechos.includes(t))?.[0];
  const ultimo = c.mensajes.at(-1);
  const cobro = c.cobros.at(-1);
  const terminada = c.pagada || !siguiente;
  const clase = c.pagada ? " pagada" : c.hechos.includes("escalar_colegio") ? " colegio" : "";
  return `<article class="familia${clase}" data-id="${esc(c.id)}">
    <header><div><b>${esc(p.alumno)}</b><small>Colegiatura de ${MESES[c.mes - 1]} · ${pesos(p.montoMXN)} · día ${p.diaDePago} · cel. ${esc(p.celular)}</small></div>
      <span class="chip${p.codiActivo ? " si" : ""}">${p.codiActivo ? "CoDi activo" : "Sin CoDi"}</span></header>
    <div>${estado(c)} <small>Reloj de la demo: ${esc(fecha(c.reloj))}</small></div>
    <ol class="pasos">${pasos.map(([t, cuando, nombre]) =>
      `<li class="${c.hechos.includes(t) ? "hecho" : t === siguiente ? "siguiente" : ""}">
        <span>${c.hechos.includes(t) ? "✓" : t === siguiente ? "→" : "·"}</span><span class="cuando">${cuando}</span><span>${esc(nombre)}</span></li>`).join("")}
    </ol>
    ${ultimo ? `<div class="ultimo"><small>Último mensaje · ${esc(ultimo.medios.join(" + "))}</small>${esc(ultimo.texto)}</div>` : ""}
    ${cobro && !c.pagada ? `<small>Cobro CoDi vigente: ${pesos(cobro.montoMXN)} · ref. ${esc(cobro.referencia)}</small>` : ""}
    <div class="acciones">
      ${terminada ? "" : `<button data-accion="avanzar">⏩ Adelantar al siguiente paso</button>`}
      ${!p.codiActivo && !c.pagada ? `<button data-accion="activar-codi">La familia activó CoDi</button>` : ""}
      ${cobro && !c.pagada ? `<button data-accion="aceptar" class="primario">La familia acepta en su banco</button>` : ""}
    </div>
  </article>`;
}

// Solo se redibuja lo que cambió: si no, el refresco cada 3 s reemplaza los botones a media acción.
function poner(sel, html) {
  const el = $(sel);
  if (el.dataset.html !== html) {
    el.innerHTML = html;
    el.dataset.html = html;
  }
}

function dibujar(e) {
  const cs = e.colegiaturas ?? [];
  $("#col-iniciar").textContent = cs.length ? "Empezar el mes de nuevo" : "Cargar familias de ejemplo";
  dibujarResumen(e.cobranza ?? { familias: 0 });
  poner("#col-familias", cs.length
    ? cs.map(tarjeta).join("")
    : `<p class="muted">Carga las familias de ejemplo para ver al agente trabajar el mes completo.</p>`);
}

async function refrescar() {
  if ($("#modo-colegiaturas").hidden || !escuela()) return;
  try {
    dibujar(await api(`/api/tablero?escuela=${encodeURIComponent(escuela())}`));
  } catch {
    /* sin conexión: reintenta en el siguiente ciclo */
  }
}

$("#col-iniciar").onclick = () => accion(() => api("/api/demo/colegiaturas", {}));
$("#col-familias").onclick = (ev) => {
  const b = ev.target.closest("button[data-accion]");
  if (!b) return;
  const colegiaturaId = b.closest(".familia").dataset.id;
  accion(() => api(`/api/demo/colegiatura/${b.dataset.accion}`, { colegiaturaId }));
};

window.addEventListener("modo", (ev) => { if (ev.detail === "colegiaturas") refrescar(); });
setInterval(refrescar, 3000);
refrescar();
