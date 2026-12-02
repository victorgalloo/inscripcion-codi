// Modo real (pey): aviso propio, en su bloque, de que el cobro es de verdad, de cuánto y a quién. En modo
// simulado no muestra nada: la página ya dice que no es un cobro real. No cambia ni reordena lo que ya existe.

/** El texto del aviso para un `/api/config`, o null si no es modo real. */
export function textoModoReal(c) {
  if (!c || c.proveedor !== "pey") return null;
  const monto = Number(c.cuota && c.cuota.montoMXN);
  const pesos = Number.isFinite(monto) && monto > 0
    ? new Intl.NumberFormat("es-MX", { style: "currency", currency: "MXN" }).format(monto) + " MXN"
    : "el monto de prueba";
  const quien = (c.escuela && c.escuela.razonSocial) || "el titular de la CLABE";
  const push = c.pushReal
    ? "La solicitud a la app del banco solo llega al celular de prueba del equipo; tú puedes pagar con el QR."
    : "Solo hay QR: no se manda ninguna solicitud a ningún celular.";
  return `Modo real: este cobro es de verdad. Se cobran ${pesos} (monto de prueba) por CoDi a través de pey, ` +
    `y el dinero llega a la CLABE de ${quien}. Lo pagado no se devuelve. ${push} ` +
    "El «No es un cobro real» del pie de página es del modo simulado.";
}

if (typeof document !== "undefined") {
  const aviso = document.getElementById("modo-real");
  if (aviso) {
    fetch("/api/config")
      .then((r) => (r.ok ? r.json() : null))
      .then((c) => {
        const texto = textoModoReal(c);
        if (texto) {
          aviso.textContent = texto;
          aviso.hidden = false;
        }
      })
      .catch(() => {});
  }
}
