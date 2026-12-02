"""Facturacion: la única puerta entre Inscrito y quien timbra los CFDI. Port de `src/facturacion/tipos.ts`.

Misma idea que `PagosCoDi`: el agente facturador (facturador.py), el tablero y las rutas /api/facturas solo
conocen esta interfaz y este contrato JSON (diccionarios con las MISMAS llaves que el TypeScript). Hay dos
implementaciones:

  - `FacturacionMock` (facturacion/mock.py): timbrado SIMULADO para la demo pública. UUID con forma real,
    PDF y XML de muestra marcados «SIMULADO, sin validez fiscal».
  - `FacturacionHttp` (facturacion/proveedor_http.py): cualquier proveedor de timbrado (PAC) por HTTP.
    Manda ESTE contrato canónico y espera ESTA respuesta canónica. Conectar un proveedor concreto = un
    traductor delgado detrás de FACTURACION_URL, o una clase nueva que implemente `Facturacion`.

Reglas del CFDI 4.0 (Anexo 20) que aplica este contrato:
  - Tipo de comprobante «I» (ingreso), exportación «01» (no aplica), moneda MXN.
  - Forma de pago «03» (transferencia electrónica de fondos): CoDi viaja por SPEI.
  - Método de pago «PUE» (pago en una sola exhibición): solo se factura lo ya pagado.
  - Sin datos fiscales de la familia → público en general: RFC genérico XAXX010101000, régimen «616»
    (sin obligaciones fiscales), uso «S01» (sin efectos fiscales) y como código postal el del lugar de
    expedición (el del colegio).
  - Servicios de enseñanza con reconocimiento de validez oficial: exentos de IVA (Ley del IVA, art. 15,
    fracc. IV). Objeto de impuesto «02» con traslado de IVA («002») tipo factor «Exento»: total = subtotal.
  - Unidad «E48» (unidad de servicio).
  - Complemento IEDU 1.0: OPCIONAL por concepto. Lleva nombre y CURP del alumno: viaja al proveedor y
    NUNCA se guarda aquí.

Clave de producto o servicio (c_ClaveProdServ) por nivel: no se fija en el código (no se confirmó contra el
catálogo vigente del SAT). Cada colegio la configura (FACTURACION_CLAVES_PRODSERV); mientras tanto se usa
«01010101» («No existe en el catálogo»).

Formas (las mismas del TS): SolicitudFactura, Factura, SolicitudCancelacion, EventoFactura, RegistroFactura.
"""

from __future__ import annotations

import math
import re
from typing import Any, Literal, Protocol

ProveedorFacturacion = Literal["mock", "http"]
Factura = dict[str, Any]
SolicitudFactura = dict[str, Any]
RegistroFactura = dict[str, Any]

# RFC genérico para operaciones con el público en general (receptor sin datos fiscales).
RFC_PUBLICO_EN_GENERAL = "XAXX010101000"
NOMBRE_PUBLICO_EN_GENERAL = "PUBLICO EN GENERAL"
REGIMEN_PUBLICO_EN_GENERAL = "616"  # c_RegimenFiscal: Sin obligaciones fiscales
USO_PUBLICO_EN_GENERAL = "S01"  # c_UsoCFDI: Sin efectos fiscales
FORMA_PAGO_TRANSFERENCIA = "03"  # c_FormaPago: transferencia electrónica (CoDi es SPEI)
CLAVE_UNIDAD_SERVICIO = "E48"  # c_ClaveUnidad: unidad de servicio
CLAVE_PROD_SERV_SIN_CONFIGURAR = "01010101"  # «No existe en el catálogo», hasta que el colegio configure la suya

NIVELES = ("Preescolar", "Primaria", "Secundaria", "Profesional técnico", "Bachillerato o su equivalente")
EVENTOS = ("factura.timbrada", "factura.cancelada", "factura.rechazada")


class Facturacion(Protocol):
    proveedor: ProveedorFacturacion

    def emitir(self, solicitud: SolicitudFactura) -> Factura:
        """Timbra un CFDI de ingreso. Idempotente por `solicitud["llave"]`."""
        ...

    def consultar(self, id_: str) -> Factura: ...
    def cancelar(self, id_: str, solicitud: dict[str, Any]) -> Factura: ...

    def archivo(self, factura: Factura, formato: str) -> dict[str, Any]:
        """`{"tipo": content-type, "cuerpo": bytes | str}`."""
        ...


def texto_js(v: Any) -> str:
    """`String(v ?? "")` de JavaScript."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def primero(o: dict[str, Any], *llaves: str) -> Any:
    """`o.a ?? o.b ?? …`: el primer valor que no sea null."""
    for k in llaves:
        if o.get(k) is not None:
            return o[k]
    return None


# ───────────────────────── validaciones ─────────────────────────

# RFC: 3 (moral) o 4 (física) letras, fecha AAMMDD y homoclave de 3.
RFC_RE = re.compile(r"[A-ZÑ&]{3,4}[0-9]{6}[A-Z0-9]{3}")
UUID_RE = re.compile(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}", re.IGNORECASE)


def normalizar_datos_fiscales(d: dict[str, Any]) -> dict[str, str]:
    return {
        "rfc": d["rfc"].strip().upper(),
        "nombre": re.sub(r"\s+", " ", d["nombre"].strip().upper()),
        "codigoPostal": d["codigoPostal"].strip(),
        "regimenFiscal": d["regimenFiscal"].strip(),
        "usoCfdi": d["usoCfdi"].strip().upper(),
    }


def validar_datos_fiscales(d: dict[str, Any]) -> None:
    if not RFC_RE.fullmatch(d["rfc"]):
        raise ValueError("RFC inválido")
    if d["rfc"] == RFC_PUBLICO_EN_GENERAL:
        raise ValueError("Para facturar a tu nombre usa tu RFC, no el genérico")
    if not d["nombre"] or len(d["nombre"]) > 254:
        raise ValueError("Falta el nombre o razón social")
    if not re.fullmatch(r"[0-9]{5}", d["codigoPostal"]):
        raise ValueError("El código postal debe tener 5 dígitos")
    if not re.fullmatch(r"[0-9]{3}", d["regimenFiscal"]):
        raise ValueError("El régimen fiscal es una clave de 3 dígitos (p. ej. 605)")
    if not re.fullmatch(r"[A-Z][0-9]{2}", d["usoCfdi"]):
        raise ValueError("El uso del CFDI es una clave como D10 o G03")


def datos_fiscales_de(o: dict[str, Any]) -> dict[str, str]:
    """Datos fiscales a partir de un cuerpo JSON cualquiera (lanza si faltan)."""
    d = normalizar_datos_fiscales({
        "rfc": texto_js(o.get("rfc")),
        "nombre": texto_js(primero(o, "nombre", "razonSocial")),
        "codigoPostal": texto_js(primero(o, "codigoPostal", "cp")),
        "regimenFiscal": texto_js(o.get("regimenFiscal")),
        "usoCfdi": texto_js(o.get("usoCfdi")),
    })
    validar_datos_fiscales(d)
    return d


def validar_cancelacion(c: dict[str, Any]) -> None:
    """c_MotivoCancelacion: 01 con errores con relación (exige folio sustituto), 02 con errores sin relación,
    03 no se llevó a cabo la operación, 04 operación nominativa relacionada en una factura global."""
    if c.get("motivo") not in ("01", "02", "03", "04"):
        raise ValueError("Motivo de cancelación inválido (01 a 04)")
    if c["motivo"] == "01" and not UUID_RE.fullmatch(c.get("folioSustitucion") or ""):
        raise ValueError("El motivo 01 exige el folio fiscal (UUID) del CFDI que sustituye")
    if c["motivo"] != "01" and c.get("folioSustitucion"):
        raise ValueError("El folio de sustitución solo va con el motivo 01")


def interpretar_evento_factura(payload: Any) -> dict[str, Any]:
    """Convierte el cuerpo de un webhook (ya verificado) en un EventoFactura."""
    if not isinstance(payload, dict) or texto_js(payload.get("tipo")) not in EVENTOS:
        raise ValueError("Evento de facturación no soportado")
    f = payload.get("factura")
    if not isinstance(f, dict) or not isinstance(f.get("id"), str) or not isinstance(f.get("llave"), str):
        raise ValueError("El evento no trae la factura")
    return {"tipo": payload["tipo"], "factura": {**f, "metadatos": f.get("metadatos") if f.get("metadatos") is not None else {}}}


def centavos(n: float) -> float:
    """Redondeo a centavos (Math.round de JavaScript)."""
    r = math.floor(n * 100 + 0.5) / 100
    return int(r) if r.is_integer() else r
