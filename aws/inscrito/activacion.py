"""Activación de CoDi dentro del chat, ANTES del primer cobro (port de `src/activacion.ts`).

CoDi no despegó porque nadie gana comisión y nadie lo enseña. Inscrito lo enseña en el momento justo: la
familia dice su banco, el agente le dice si ese banco ofrece CoDi, cómo activarlo ahí mismo y le manda un
cobro de prueba chiquito. Si el banco no aparece, no se inventa nada: se ofrece QR desde otra app o liga.

Fuente de la lista: codi.org.mx/secundarias/instituciones.html (Banxico), leída el 25-nov-2026.
Estado de cada banco: «paga» (puede aceptar cobros CoDi), «no_paga_temporal» (Banxico avisa que hoy no
procesa CoDi) o «solo_cobra» (solo cobra con la App CoDi Banxico: no sirve para pagar).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from .mensajes import (
    CONSENTIMIENTO_NO,
    CONSENTIMIENTO_NO_ENTENDI,
    CONSENTIMIENTO_RETIRO,
    CONSENTIMIENTO_SI,
    PREGUNTA_COBRO_CODI,
)


def _b(nombre: str, alias: list[str], ayuda: str, estado: str = "paga") -> dict[str, Any]:
    return {"nombre": nombre, "alias": tuple(alias), "estado": estado, "ayuda": ayuda}


BANCOS_CODI: tuple[dict[str, Any], ...] = (
    _b("BBVA", ["bbva", "bancomer"], "https://www.bbva.mx/personas/servicios-digitales/codi-cobro-digital.html"),
    _b("Banorte", ["banorte", "ixe"], "http://www.banorte.com/codi"),
    _b("Santander", ["santander"], "https://www.santander.com.mx/personas/santander-digital/codi.html"),
    _b("Banamex", ["banamex", "citibanamex", "citi"], "https://www.banamex.com/codi/"),
    _b("HSBC", ["hsbc"], "https://www.hsbc.com.mx/digital/codi/"),
    _b("Scotiabank", ["scotiabank", "scotia"], "https://www.scotiabank.com.mx/Acerca-de-Scotiabank/servicios-bancarios/codi.aspx"),
    _b("Banco Azteca", ["azteca", "banco azteca"], "https://www.bancoazteca.com.mx/educacion-financiera/tus-finanzas/finanzas-personales/banca-digital/que-es-codi.html"),
    _b("BanCoppel", ["bancoppel", "coppel"], "https://www.bancoppel.com/cobros_digitales/codi.html"),
    _b("Inbursa", ["inbursa"], "https://www.inbursa.com/Portal/?page=Document/doc_view_section.asp&id_document=13650&id_category=44"),
    _b("BanBajío", ["bajio", "banbajio"], "https://www.bb.com.mx/webcenter/portal/BanBajio/personas/p-banca-electronica/CoDi"),
    _b("Banregio", ["banregio"], "https://www.banregio.com/codi.php"),
    _b("Hey Banco", ["hey", "hey banco"], "https://banco.hey.inc"),
    _b("Afirme", ["afirme"], "https://www.afirme.com/Personas/Banca-en-linea/Afirme-Movil-Lite/Codi.html"),
    _b("Ve por Más", ["ve por mas", "vepormas", "bx+"], "https://www.vepormas.com/fwpf/portal/documents/codi"),
    _b("Compartamos Banco", ["compartamos"], "https://www.compartamos.com.mx/codi/"),
    _b("Mifel", ["mifel"], "https://www.mifel.com.mx/CoDiBancaMifel.html"),
    _b("Banco Base", ["banco base", "bbase"], "https://recursos.bancobase.com/codi-la-nueva-forma-de-pagar-en-mexico"),
    _b("Monex", ["monex"], "https://www.monex.com.mx/portal/contenido/84/tipos-de-cobranza"),
    _b("Bancrea", ["bancrea"], "https://www.bancrea.com/index.php/codi"),
    _b("Consubanco", ["consubanco"], "https://www.consubanco.com/otrasopciones/codi"),
    _b("Fincomún", ["fincomun"], "https://www.fincomun.com.mx/codi/index.php"),
    _b("Banco Inmobiliario Mexicano", ["inmobiliario", "bim"], "https://www.bim.mx/Portal/?page=Document/doc_view_section.asp&id_document=7401"),
    _b("PagaTodo", ["pagatodo"], "https://www.pagatodo.com/pequenos-comercios.html"),
    _b("STP", ["stp"], "https://stp.mx/cobro-digital/"),
    _b("Sabadell", ["sabadell"], "https://www.bancosabadell.mx/personas/es/producto/codi"),
    _b("Actinver", ["actinver"], "https://www.actinver.com/webcenter/portal/Actinver/Productos_y_Servicios/Asesoria_Profesional/Inversiones/CoDi"),
    _b("Bansí", ["bansi"], "https://www.bansi.com.mx/"),
    _b("Intercam", ["intercam"], "https://www.intercam.com.mx/personas/codi-cobro-digital/", "no_paga_temporal"),
    _b("Multiva", ["multiva"], "https://www.multiva.com.mx/wps/wcm/connect/Banco/Banco+Multiva/Productos/Banca+Personal/Servicios/Codi/", "no_paga_temporal"),
    _b("Kapital", ["kapital"], "https://www.codi.org.mx/secundarias/instituciones.html", "no_paga_temporal"),
    _b("ASP Integra", ["asp", "asp integra"], "https://aspintegraopciones.com/codi-paga-facil", "no_paga_temporal"),
    _b("Dondé Banco", ["donde", "donde banco"], "https://www.dondebanco.com/codi.html", "solo_cobra"),
    _b("Invex", ["invex"], "https://invex.com/codi", "solo_cobra"),
)

LISTA_OFICIAL = "https://www.codi.org.mx/secundarias/instituciones.html"


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos ni signos: «BanBajío» → «banbajio»."""
    t = "".join(c for c in unicodedata.normalize("NFD", texto) if not "\u0300" <= c <= "\u036f").lower()
    t = re.sub(r"[^a-z0-9+ ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def identificar_banco(texto: str) -> dict[str, Any] | None:
    """Encuentra el banco en lo que escribió la familia («tengo bancomer y nu» → BBVA). Gana el alias más largo."""
    t = f" {normalizar(texto)} "
    mejor: tuple[dict[str, Any], int] | None = None
    for banco in BANCOS_CODI:
        for alias in banco["alias"]:
            if f" {alias} " in t and (mejor is None or len(alias) > mejor[1]):
                mejor = (banco, len(alias))
    return mejor[0] if mejor else None


# Pasos que publica Banxico; son iguales en todos los bancos (cambia el nombre del menú).
PASOS_ACTIVAR = (
    "Abre la app de tu banco y busca la sección CoDi (suele estar en Pagar, Transferir o Más).",
    "Toca Activar CoDi y acepta los términos.",
    "Confirma tu número de celular: tiene que ser este mismo con el que me escribes.",
    "Elige la cuenta de donde saldrán tus pagos. Listo.",
)

PREGUNTA_BANCO = (
    "Antes de mandarte el cobro: ¿con qué banco pagas desde tu celular? Así te digo si ya tienes CoDi "
    "(es gratis y sin comisión) y, si no, cómo activarlo en un minuto."
)

ALTERNATIVA = (
    "Si tienes otra cuenta en un banco con CoDi, te mando el cobro ahí. Si no, te mando una liga de pago "
    "(transferencia o tarjeta) y tu lugar queda apartado igual."
)


_RETIRO = re.compile(r"\b(ya no|no quiero|no me|deja de|dejen de|quita|cancela|baja)\b.*\b(codi|cobro|solicitud|push|banco)\b"
                     r"|\b(codi|cobro)\b.*\bya no\b")
_SI = re.compile(r"^(si|sip|claro|va|ok|okay|de acuerdo|acepto|si quiero|si por favor|por favor)\b")
_NO = re.compile(r"^(no|nop|no gracias|mejor no|prefiero que no)\b")


def interpretar_consentimiento(texto: str) -> str | None:
    """«si», «no», «retira» («ya no quiero el cobro por CoDi») o None si no se entiende. Reglas, sin IA: el sí
    tiene que ser claro."""
    t = normalizar(texto)
    if not t:
        return None
    if _RETIRO.search(t):
        return "retira"
    if _NO.match(t):
        return "no"
    if _SI.match(t):
        return "si"
    return None


def responder_consentimiento(texto: str) -> dict[str, Any]:
    """`{consentimiento: si|no|retira|None, acepta: bool|None, mensaje}`. Solo «si» deja `acepta=True`."""
    c = interpretar_consentimiento(texto)
    mensaje = {"si": CONSENTIMIENTO_SI, "no": CONSENTIMIENTO_NO, "retira": CONSENTIMIENTO_RETIRO}.get(
        c or "", CONSENTIMIENTO_NO_ENTENDI)
    return {"consentimiento": c, "acepta": None if c is None else c == "si", "mensaje": mensaje}


def _pesos_cortos(n: float) -> str:
    """es-MX, MXN, mínimo 0 decimales (2 si es menos de un peso), máximo 2: $1 · $0.01 · $1.5 · $4,850."""
    texto = f"{n:,.2f}"
    if n >= 1:
        texto = texto.rstrip("0").rstrip(".")
    return "$" + texto


def responder_banco(texto: str, monto_prueba_mxn: float = 1) -> dict[str, Any]:
    """Lo que responde el agente cuando la familia dice su banco. $1 en la demo; $0.01 con la cuenta de
    pruebas de pey. `{paso, banco?, mensaje, cobroPruebaMXN?}`; si viene cobroPruebaMXN, el agente manda ya
    un cobro de prueba por ese monto (push al celular del chat)."""
    if not normalizar(texto):
        return {"paso": "preguntar_banco", "mensaje": PREGUNTA_BANCO}
    banco = identificar_banco(texto)
    if not banco:
        return {"paso": "alternativa",
                "mensaje": f"Ese banco no aparece en la lista oficial de CoDi de Banxico ({LISTA_OFICIAL}). {ALTERNATIVA}"}
    if banco["estado"] == "no_paga_temporal":
        return {"paso": "alternativa", "banco": banco["nombre"],
                "mensaje": f"Banxico avisa que {banco['nombre']} por ahora no está procesando pagos CoDi. {ALTERNATIVA}"}
    if banco["estado"] == "solo_cobra":
        return {"paso": "alternativa", "banco": banco["nombre"],
                "mensaje": f"Con {banco['nombre']} CoDi sirve para cobrar, no para pagar. {ALTERNATIVA}"}
    prueba = _pesos_cortos(monto_prueba_mxn)
    return {
        "paso": "activar",
        "banco": banco["nombre"],
        "cobroPruebaMXN": monto_prueba_mxn,
        "mensaje": "\n".join([
            f"{banco['nombre']} sí tiene CoDi. Si nunca lo has usado, actívalo así:",
            *(f"{i + 1}. {p}" for i, p in enumerate(PASOS_ACTIVAR)),
            f"Guía de {banco['nombre']}: {banco['ayuda']}",
            f"Para probar te mando ahorita un cobro de {prueba} a tu app. Acéptalo y así sabemos que la "
            "inscripción te llegará sin problema.",
        ]),
    }


def mensaje_tras_prueba(resultado: str) -> str:
    """Respuesta cuando vuelve el resultado del cobro de prueba: «pagado», «rechazado» o «vencido». Si pagó, el
    flujo termina con la pregunta del cobro por CoDi: el $1 pagado no es un sí a recibir la colegiatura por push."""
    if resultado == "pagado":
        return ("Listo, tu CoDi funciona: sin comisión y te llega la confirmación al instante. "
                "Ahora sí te mando la inscripción.\n\n" + PREGUNTA_COBRO_CODI)
    return ("No se completó el cobro de prueba. Revisa que CoDi esté activo con este mismo celular y te lo "
            "vuelvo a mandar. " + ALTERNATIVA)
