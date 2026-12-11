// Modo «Colegiaturas»: el agente de cobranza lleva la colegiatura del mes de cada familia (avisos,
// push CoDi el día de pago, reintentos, aviso al colegio) y el agente de adopción entra antes con
// quien aún no tiene CoDi. En la demo el reloj avanza a mano; todo el estado vive en el Worker
// (src/agenda-cobranza.ts) y aquí solo se dibuja. Familias ficticias.
//
// Push solo a quien lo aceptó (Reglas §7.3 b). La Lambda de AWS manda `plan.aceptoCobroCodi`: sin CoDi activo o
// sin el sí de la familia, ningún paso manda push (solo el WhatsApp con el monto y un QR si lo pide). El Worker
// de Cloudflare todavía no trae ese campo: sin él se dibuja como antes.

const $ = (s) => document.querySelector(s);
const pesos = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN" });
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const fecha = (seg) => new Date(seg * 1000).toLocaleString("es-MX", {
  timeZone: "America/Mexico_City", weekday: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const dia = (seg) => new Date(seg * 1000).toLocaleDateString("es-MX", {
  timeZone: "America/Mexico_City", day: "numeric", month: "short", year: "numeric",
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
// Los mismos pasos cuando la familia no aceptó el push: solo mensajes y el QR si lo pide.
const SIN_PUSH = {
  aviso_previo: "Aviso: monto y fecha de pago (sin solicitud CoDi)",
  aviso_vispera: "Aviso de víspera (sin solicitud CoDi)",
  cobro_dia: "WhatsApp con el monto · QR si lo pide (sin push)",
  reintento_tarde: "Recordatorio · QR si lo pide (sin push)",
  reintento_siguiente: "Recordatorio · QR si lo pide (sin push)",
  ultimo_aviso: "Último aviso · QR o liga si los pide (sin push)",
};
const conConsentimiento = (p) => "aceptoCobroCodi" in p;
const aceptaPush = (p) => p.codiActivo && (!conConsentimiento(p) || p.aceptoCobroCodi === true);
const qrs = {}; // colegiaturaId → SVG del último QR pedido (solo en esta pestaña)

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
    ? kpi(`${r.conCodi} de ${r.familias}`, "familias con CoDi que aceptaron el cobro", r.conCodi === r.familias) +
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

// Nombre de un paso: si ya se hizo, según lo que de verdad mandó; si falta, según el sí de hoy.
function nombrePaso(c, t, nombre) {
  const hecho = c.mensajes.find((m) => m.tipo === t);
  // Si ya se hizo, manda lo que de verdad salió: D+1 y D+3 llevan push Y QR (antes se leían «sin push»); un QR
  // sin push es que la familia lo pidió; un aviso sin cobro sigue el sí de la familia.
  const push = hecho?.medios.includes("push") || (!hecho?.medios.includes("qr") && aceptaPush(c.plan));
  return !push && SIN_PUSH[t] ? SIN_PUSH[t] : nombre;
}

function chipCodi(p) {
  if (!p.codiActivo) return `<span class="chip">Sin CoDi · solo mensajes</span>`;
  if (!conConsentimiento(p)) return `<span class="chip si">CoDi activo</span>`;
  if (p.aceptoCobroCodi) return `<span class="chip si">CoDi activo · aceptó el cobro${p.aceptoEn ? ` el ${esc(dia(p.aceptoEn))}` : ""}</span>`;
  return `<span class="chip">CoDi activo · ${p.retiroEn ? "retiró su sí" : "sin su sí"}: solo mensajes</span>`;
}

function tarjeta(c) {
  const p = c.plan;
  const pasos = PASOS.filter(([t]) => t !== "adopcion" || !p.codiActivo || c.hechos.includes("adopcion"));
  const cobra = ["cobro_dia", "reintento_tarde", "reintento_siguiente", "ultimo_aviso"];
  const ultimoQueCobra = [...cobra].reverse().find((t) => c.hechos.includes(t));
  const puedePedirQr = conConsentimiento(p) && !c.pagada && ultimoQueCobra && !aceptaPush(p) &&
    !c.cobros.some((k) => k.tipo === ultimoQueCobra && k.medio === "qr");
  const siguiente = c.pagada ? undefined : pasos.find(([t]) => !c.hechos.includes(t))?.[0];
  const ultimo = c.mensajes.at(-1);
  const cobro = c.cobros.at(-1);
  const terminada = c.pagada || !siguiente;
  const clase = c.pagada ? " pagada" : c.hechos.includes("escalar_colegio") ? " colegio" : "";
  return `<article class="familia${clase}" data-id="${esc(c.id)}">
    <header><div><b>${esc(p.alumno)}</b><small>Colegiatura de ${MESES[c.mes - 1]} · ${pesos(p.montoMXN)} · día ${p.diaDePago} · cel. ${esc(p.celular)}</small></div>
      ${chipCodi(p)}</header>
    <div>${estado(c)} <small>Reloj de la demo: ${esc(fecha(c.reloj))}</small></div>
    <ol class="pasos">${pasos.map(([t, cuando, nombre]) =>
      `<li class="${c.hechos.includes(t) ? "hecho" : t === siguiente ? "siguiente" : ""}">
        <span>${c.hechos.includes(t) ? "✓" : t === siguiente ? "→" : "·"}</span><span class="cuando">${cuando}</span><span>${esc(nombrePaso(c, t, nombre))}</span></li>`).join("")}
    </ol>
    ${ultimo ? `<div class="ultimo"><small>Último mensaje · ${esc(ultimo.medios.join(" + "))}</small>${esc(ultimo.texto)}</div>` : ""}
    ${cobro && !c.pagada ? `<small>Cobro CoDi vigente${cobro.medio === "qr" ? " (QR que pidió la familia)" : ""}: ${pesos(cobro.montoMXN)} · ref. ${esc(cobro.referencia)}</small>` : ""}
    ${cobro?.medio === "qr" && !c.pagada && qrs[c.id] ? `<div class="qr" style="max-width:180px;margin:6px auto">${qrs[c.id]}</div>` : ""}
    <div class="acciones">
      ${terminada ? "" : `<button data-accion="avanzar">⏩ Adelantar al siguiente paso</button>`}
      ${!p.codiActivo && !c.pagada ? `<button data-accion="activar-codi">La familia activó CoDi</button>` : ""}
      ${conConsentimiento(p) && p.codiActivo && !p.aceptoCobroCodi && !c.pagada ? `<button data-accion="consentimiento" data-texto="Sí, quiero recibir la colegiatura por CoDi">La familia dice que sí al cobro por CoDi</button>` : ""}
      ${conConsentimiento(p) && p.aceptoCobroCodi && !c.pagada ? `<button data-accion="consentimiento" data-texto="Ya no quiero el cobro por CoDi">«Ya no quiero el cobro por CoDi»</button>` : ""}
      ${puedePedirQr ? `<button data-accion="qr">La familia pide el QR</button>` : ""}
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
  const extra = b.dataset.texto ? { texto: b.dataset.texto } : {};
  accion(async () => {
    const r = await api(`/api/demo/colegiatura/${b.dataset.accion}`, { colegiaturaId, ...extra });
    if (r.qrSvg) qrs[colegiaturaId] = r.qrSvg;
  });
};

window.addEventListener("modo", (ev) => { if (ev.detail === "colegiaturas") refrescar(); });
setInterval(refrescar, 3000);
refrescar();
