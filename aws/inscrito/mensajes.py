"""Lo que el agente le dice a la familia por WhatsApp alrededor del cobro CoDi (port de `src/mensajes.ts`).

Antes del push: nombre EXACTO del beneficiario (la razón social que verá en su banco), monto, concepto,
referencia, hasta qué hora vale y «sin comisión». Así la familia reconoce el cobro y no lo reporta como
desconocido (Reglas del SPEI, regla 9a. Bis, fracc. V, incisos c y h). Ver docs/regulacion.md.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

ZONA_HORARIA = "America/Mexico_City"

AVISO_PRIVACIDAD = (
    "Aviso de privacidad (demo): usamos el celular de este chat solo para enviarte el cobro CoDi "
    "y lo compartimos con el proveedor de pagos (Pey) para ese fin."
)


def pesos(n: float) -> str:
    """`toLocaleString("es-MX", {style: "currency", currency: "MXN"})`: «$4,850.00»."""
    return ("-" if n < 0 else "") + f"${abs(n):,.2f}"


def _zona(nombre: str):
    try:
        from zoneinfo import ZoneInfo  # noqa: PLC0415

        return ZoneInfo(nombre)
    except Exception:  # noqa: BLE001 — sin tzdata: el centro de México es UTC-6 fijo desde 2022
        return timezone(timedelta(hours=-6))


def fecha_hora(unix_seg: float, zona: str = ZONA_HORARIA) -> str:
    """«14/11/2026 15:30» en la hora del centro de México."""
    return datetime.fromtimestamp(unix_seg, _zona(zona)).strftime("%d/%m/%Y %H:%M")


RUTA_PRIVACIDAD = "/privacidad"  # public/privacidad.html: el aviso completo (responsable, datos, ARCO)


def mensaje_antes_del_cobro(c: dict[str, Any], razon_social: str, zona: str = ZONA_HORARIA, origen: str = "") -> str:
    """Texto que se manda ANTES de que llegue el push o junto al QR. Cierra con la liga al aviso de privacidad
    (`origen` es el sitio público; sin él, la ruta queda relativa)."""
    if c["medio"] == "push":
        cel = f" (celular {c['celular']})" if c.get("celular") else ""
        intro = f"Te envío una solicitud de cobro CoDi a la app de tu banco{cel}. Revisa que diga:"
        cierre = ("Ábrela y toca Aceptar. También puedes Rechazarla o Posponerla. "
                  "Si no te llega, te mando un QR o una liga de pago.")
    else:
        intro = "Escanea este QR CoDi desde la app de tu banco. Revisa que diga:"
        cierre = "Si no puedes escanearlo, te mando una liga de pago."
    return "\n".join([
        intro,
        f"• Beneficiario: {razon_social}",
        f"• Monto: {pesos(c['montoMXN'])}, sin comisión",
        f"• Concepto: {c['concepto']}",
        f"• Referencia: {c['referencia']}",
        f"• Vale hasta: {fecha_hora(c['expiraEn'], zona)} (hora del centro)",
        cierre,
        f"Aviso de privacidad y tus derechos: {origen}{RUTA_PRIVACIDAD}",
    ])


# ───────────────────────── consentimiento del cobro por CoDi (Reglas §7.3 b) ─────────────────────────
# El cobro de prueba pagado NO basta: la colegiatura solo llega como push a quien dijo que sí aquí.

PREGUNTA_COBRO_CODI = (
    "Una pregunta más: ¿quieres que tu colegiatura de cada mes te llegue aquí como solicitud de cobro CoDi a la "
    "app de tu banco? Antes de cada una te digo quién cobra, cuánto y por qué concepto, y tú decides si la "
    "aceptas. Contesta SÍ o NO. Si después cambias de opinión, escribe «ya no quiero el cobro por CoDi»."
)

CONSENTIMIENTO_SI = (
    "Listo, anotado. Tu colegiatura te llegará como solicitud CoDi a la app de tu banco, siempre con el aviso "
    "de quién cobra, cuánto y el concepto. Si cambias de opinión, escribe «ya no quiero el cobro por CoDi»."
)

CONSENTIMIENTO_NO = (
    "Va, no te mando solicitudes CoDi. Te aviso el monto de cada colegiatura por aquí y, si quieres pagar con "
    "CoDi, me pides el QR («QR») y te lo mando."
)

CONSENTIMIENTO_RETIRO = (
    "Hecho: ya no te llegan solicitudes CoDi a tu banco. Te sigo avisando el monto por aquí y, si quieres pagar "
    "con CoDi, me pides el QR («QR»). Si quieres volver a recibirlas, dímelo."
)

CONSENTIMIENTO_NO_ENTENDI = "¿Quieres recibir la colegiatura como solicitud CoDi a tu banco? Contesta SÍ o NO."


# ───────────────────────── factura (agente facturador; se conecta en el hito 2) ─────────────────────────

def fecha(unix_seg: float, zona: str = ZONA_HORARIA) -> str:
    """«30/11/2026» en la hora del centro de México."""
    return fecha_hora(unix_seg, zona)[:10]


def mensaje_factura_lista(f: dict[str, Any], datos_fiscales_hasta: float | None = None,
                          zona: str = ZONA_HORARIA) -> str:
    """La factura llega sola. Si salió a público en general, ofrece cambiarla a nombre de la familia."""
    lineas = [
        f"🧾 Ya quedó tu factura de {f['descripcion']} por {pesos(f['total'])} (IVA exento, servicios educativos).",
        f"Folio fiscal: {f.get('uuid') or 'en proceso'}. Te dejo el PDF y el XML.",
    ]
    if f["publicoEnGeneral"]:
        antes = f" antes del {fecha(datos_fiscales_hasta, zona)}" if datos_fiscales_hasta else ""
        lineas.append(
            f"Salió a «público en general» porque no tengo tus datos fiscales. Si la quieres a tu nombre, mándame{antes}: "
            "RFC, nombre o razón social (como en tu constancia), código postal, régimen fiscal y uso del CFDI "
            "(p. ej. D10, servicios educativos). La cambio yo, no tienes que hacer nada más.")
    else:
        lineas.append(f"Está a nombre de {f['receptor']}.")
    return "\n".join(lineas)


def mensaje_factura_sustituida(f: dict[str, Any]) -> str:
    return "\n".join([
        f"🧾 Listo: tu factura de {f['descripcion']} ({pesos(f['total'])}) ya está a nombre de {f['receptor']}.",
        f"Folio fiscal nuevo: {f.get('uuid') or 'en proceso'}. La de público en general quedó cancelada y sustituida por esta.",
    ])


def aviso_factura_al_colegio(familia: str, monto_mxn: float, intentos: int, error: str) -> str:
    """Aviso al colegio cuando el proveedor de timbrado falla: el cobro NO se toca."""
    s = "" if intentos == 1 else "s"
    return (f"No se pudo timbrar la factura de {familia} ({pesos(monto_mxn)}) tras {intentos} intento{s}: {error}. "
            "El pago CoDi sigue conciliado. Emítela desde el tablero (POST /api/facturas) cuando el proveedor "
            "de facturación responda.")
