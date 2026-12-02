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


# ───────────────────────── agente de adopción sin modelo (plantillas del respaldo) ─────────────────────────
# Cortas, de tú, sin cifras de dinero ni ligas: las únicas ligas las pone el código (lista oficial de Banxico y la
# guía del banco de BANCOS_CODI). Nada de plazos, límites ni requisitos de CoDi que no estén en activacion.py.

DUDA_SEGURIDAD = (
    "Es seguro: cada cobro lo autorizas tú dentro de la app de tu banco, y si no tocas Aceptar no se cobra nada. "
    "Inscrito y el colegio nunca ven tu contraseña ni tus datos bancarios. CoDi es del Banco de México y no cobra "
    "comisión."
)

DUDA_COSTO = (
    "No te cuesta nada: CoDi no cobra comisión.\n"
    "Pagas solo lo que te indique el colegio, igual que siempre."
)

DUDA_QUE_ES = (
    "CoDi es el cobro digital del Banco de México: el colegio te manda la solicitud y tú la apruebas en la app de tu banco.\n"
    "No dictas CLABE, no cargas efectivo y no tiene comisión."
)

DUDA_DATOS = (
    "Solo uso el celular de este chat para mandarte el cobro. Activar CoDi lo haces dentro de la app de tu banco.\n"
    "Nunca te voy a pedir tu contraseña, tu NIP ni los datos de tu tarjeta."
)

DUDAS = {"seguridad": DUDA_SEGURIDAD, "costo": DUDA_COSTO, "que_es": DUDA_QUE_ES, "datos": DUDA_DATOS}

# Tras contestar una duda, si todavía no sé su banco: retoma el paso (preguntar el banco). `{lista}` la llena el código.
PREGUNTA_BANCO_TRAS_DUDA = (
    "¿Con qué banco pagas desde tu celular? Así te digo si ya tienes CoDi y cómo activarlo. "
    "La lista oficial de Banxico está aquí: {lista}"
)

ATORADO_SIN_BANCO = (
    "Te ayudo. ¿Con qué banco pagas desde tu celular? Es para darte los pasos exactos para tu banco. "
    "La lista oficial de Banxico está aquí: {lista}"
)

# Ayuda de cada paso de PASOS_ACTIVAR (1 a 4). Son iguales en todos los bancos; cambia el nombre del menú.
AYUDA_PASO = {
    1: "Si no lo ves, busca «CoDi» en el buscador de la app, si tiene. Si tampoco aparece, actualiza la app desde la "
       "tienda de tu celular y vuelve a entrar.",
    2: "Si te marca error al activarlo, cierra la app por completo, vuelve a entrar e inténtalo otra vez.",
    3: "Revisa que pongas este mismo celular con el que me escribes. Si el código no te llega, revisa que tengas señal "
       "y pide que te lo reenvíen desde la app.",
    4: "Si no te deja elegir la cuenta, revisa en la app que esa cuenta esté activa y que sea tuya.",
}

ATORADO_PASO = "Vamos con el paso {n} en {banco}: {paso}\n{ayuda}"
ATORADO_TODOS = "Te ayudo con {banco}. Revisa en qué paso vas:"
ATORADO_CIERRE_PASO = "Cuando lo tengas activo, avísame y te mando el cobro de prueba."
ATORADO_CIERRE_TODOS = "Dime en qué número te quedaste y te digo qué hacer."

NO_QUIERE = (
    "Va, sin problema: no te vuelvo a escribir de CoDi. Si quieres, te mando una liga de pago por transferencia o "
    "tarjeta, y tu lugar en el colegio queda igual."
)


# ───────────────────────── embudo de adopción (embudo.py): campaña, seguimiento y soporte ─────────────────────────
# `{alumno}`, `{colegio}`, `{banco}` y `{n}` los llena el código.

CAMPANA_PRIMERO = (
    "Hola 👋 Te escribo de {colegio}. Este ciclo puedes pagar la colegiatura de {alumno} con CoDi: te llega a la app "
    "de tu banco, la apruebas con un toque y no tiene comisión. ¿Con qué banco pagas desde tu celular?"
)

CAMPANA_RECORDATORIO = (
    "Hola de nuevo 👋 Solo para saber con qué banco pagas desde tu celular. Con eso te digo si ya tienes CoDi y cómo "
    "activarlo en un minuto. Si prefieres no usarlo, dímelo y no te vuelvo a escribir de esto."
)

SEGUIMIENTO_SIN_BANCO = (
    "¿Con qué banco pagas desde tu celular? Así te digo si ya tienes CoDi y te paso los pasos para activarlo."
)

SEGUIMIENTO_PASO = (
    "¿Cómo vas con el paso {n} en {banco}? Si no te sale, dime qué te aparece en la pantalla y te ayudo."
)

SEGUIMIENTO_PRUEBA = (
    "¿Pudiste activar CoDi en {banco}? Cuando lo tengas, acepta el cobro de prueba en tu app y listo: ya puedes "
    "pagar así."
)

SEGUIMIENTO_PRUEBA_FALLIDA = (
    "¿Ya revisaste que CoDi esté activo en {banco} con este mismo celular? Dime y te vuelvo a mandar el cobro de prueba."
)

YA_REGISTRADA = "Tu CoDi ya quedó listo. Si tienes una duda, escríbemela aquí y te ayudo."
