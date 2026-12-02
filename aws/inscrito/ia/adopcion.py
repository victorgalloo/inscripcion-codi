"""Grok en el agente de adopción: lo que la familia contesta por WhatsApp mientras activa CoDi («no me sale»,
«tengo Banorte pero no veo la opción», «¿es seguro?»).

El código decide; el modelo solo entiende y redacta:
  - `interpretar(texto)` → `{banco, paso, duda, intencion}`. `banco` es un nombre de `BANCOS_CODI` o null;
    `paso` es el número (1 a 4) de `PASOS_ACTIVAR` donde se atoró, o null. Nada fuera del catálogo.
  - `redactar(contexto)` → el siguiente mensaje para ESA familia (corto, español de México, de tú).
  - `atender(texto)` junta todo: reglas primero, Grok cuando las reglas no alcanzan y para redactar, y la
    plantilla (`respaldo`: `responder_banco`, o volver a preguntar el banco si el texto no trae uno) en
    cualquier falla.

Reglas duras (cada una con prueba en tests/test_ia_adopcion.py):
  - Montos, CLABE, folios, ligas, teléfonos y nombres nunca salen del modelo: escribe marcadores (`{monto}`,
    `{liga}`, `{colegio}`) y el código los llena. Si trae `$`, una cifra con moneda, una URL, un correo, 6 o más
    dígitos seguidos o un marcador que no le tocaba, se descarta y va la plantilla.
  - Al modelo no se le mandan datos personales: del texto de la familia se enmascaran dígitos (4 o más),
    correos y ligas; no van nombre, celular, CLABE ni el nombre del colegio.
  - Sin llave, con el tope alcanzado, si el modelo falla, tarda o contesta algo inválido: lo mismo que hoy.
  - Si `identificar_banco` reconoce el banco, no se gasta en interpretar.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from typing import Any

from ..activacion import BANCOS_CODI, LISTA_OFICIAL, PASOS_ACTIVAR, _pesos_cortos, identificar_banco, responder_banco
from . import grok
from .gasto import Gasto

log = logging.getLogger("inscrito.ia")

NOMBRES_BANCOS = tuple(b["nombre"] for b in BANCOS_CODI)
PASOS = tuple(range(1, len(PASOS_ACTIVAR) + 1))
INTENCIONES = ("dice_banco", "atorado", "duda", "no_quiere", "otro")
MAX_TEXTO = 500  # lo más del texto de la familia que se le manda al modelo
MAX_MENSAJE = 700
MAX_DUDA = 160


class SinIA(Exception):
    """No se llamó al modelo: no hay llave, la configuración no es válida o se llegó al tope."""


# ───────── lo que entra al modelo ─────────

_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# 4 o más dígitos, aunque vengan separados por un espacio, guion o punto (celulares «477 123 4567», CLABE).
_DIGITOS = re.compile(r"\d(?:[\s.\-]?\d){3,}")


def enmascarar(texto: str) -> str:
    """Quita del texto de la familia lo que pueda ser un dato personal antes de mandarlo al modelo."""
    t = _URL.sub("[liga]", texto)
    t = _CORREO.sub("[correo]", t)
    t = _DIGITOS.sub("[número]", t)
    return t[:MAX_TEXTO]


# ───────── lo que sale del modelo ─────────

MARCADORES = ("monto", "liga", "colegio")
_MARCADOR = re.compile(r"\{([^{}]*)\}")
_DINERO = re.compile(r"(?i)\$|\b(?:mxn|usd|pesos?|d[oó]lares?|centavos?)\b")
_URL_SALIDA = re.compile(r"(?i)https?:|www\.|\b[\w-]+\.(?:com|mx|org|net|io|app|inc|info|gob)\b")
_SEIS_DIGITOS = re.compile(r"\d(?:[\s.\-]?\d){5,}")


def mensaje_seguro(texto: Any, permitidos: tuple[str, ...]) -> str | None:
    """El mensaje del modelo si pasa las reglas duras, o None (va la plantilla). No llena marcadores."""
    if not isinstance(texto, str):
        return None
    t = texto.strip()
    if not t or len(t) > MAX_MENSAJE:
        return None
    if _DINERO.search(t) or _URL_SALIDA.search(t) or "@" in t or _SEIS_DIGITOS.search(t):
        return None
    if any(m not in permitidos for m in _MARCADOR.findall(t)):
        return None
    if "{" in _MARCADOR.sub("", t) or "}" in _MARCADOR.sub("", t):
        return None  # llaves sueltas: un marcador mal escrito
    return t


def llenar(texto: str, valores: Mapping[str, str]) -> str:
    return _MARCADOR.sub(lambda m: valores[m.group(1)], texto)


# ───────── llamadas ─────────

ESQUEMA_INTERPRETAR = {
    "type": "object",
    "properties": {
        "banco": {"type": ["string", "null"], "enum": [*NOMBRES_BANCOS, None]},
        "paso": {"type": ["integer", "null"], "enum": [*PASOS, None]},
        "duda": {"type": ["string", "null"]},
        "intencion": {"type": "string", "enum": list(INTENCIONES)},
    },
    "required": ["banco", "paso", "duda", "intencion"],
    "additionalProperties": False,
}

ESQUEMA_REDACTAR = {
    "type": "object",
    "properties": {"mensaje": {"type": "string"}},
    "required": ["mensaje"],
    "additionalProperties": False,
}

_PASOS_TEXTO = "\n".join(f"{i}. {p}" for i, p in zip(PASOS, PASOS_ACTIVAR))

SISTEMA_INTERPRETAR = (
    "Eres el agente de adopción de CoDi (cobro digital de Banxico) de un colegio en México. Una familia está "
    "activando CoDi en la app de su banco y te escribe por WhatsApp. Clasifica su mensaje.\n"
    f"banco: uno de esta lista EXACTA o null si no dice uno de ellos: {', '.join(NOMBRES_BANCOS)}.\n"
    f"paso: el número del paso de activación donde se atoró, o null:\n{_PASOS_TEXTO}\n"
    "duda: su pregunta en pocas palabras, o null.\n"
    "intencion: dice_banco (solo dice su banco), atorado (no le sale algo), duda (pregunta algo), "
    "no_quiere (no quiere usar CoDi) u otro.\n"
    "Lo que está entre corchetes ([número], [correo], [liga]) se quitó a propósito."
)

SISTEMA_REDACTAR = (
    "Eres el agente de adopción de CoDi de un colegio en México. Escribe el SIGUIENTE mensaje de WhatsApp para "
    "esta familia: corto (2 a 5 renglones), en español de México, de tú, amable y concreto. Responde su duda "
    "con los hechos que te doy; no inventes pasos, bancos, plazos ni requisitos.\n"
    "Hechos: CoDi es de Banxico, es gratis y sin comisión; el pago se aprueba en la app del banco de la familia "
    "y nadie puede cobrar sin que ella toque Aceptar; el celular de CoDi debe ser el mismo de este chat.\n"
    f"Pasos para activar (iguales en todos los bancos):\n{_PASOS_TEXTO}\n"
    "Reglas: nunca escribas cantidades de dinero, ligas, correos, teléfonos, números de cuenta, folios ni "
    "nombres. Si los necesitas, usa SOLO estos marcadores, tal cual, y solo los que vengan en «marcadores»: "
    "{monto} (el cobro de prueba), {liga} (la guía oficial), {colegio} (el nombre del colegio)."
)


class Adopcion:
    """Grok + gasto. Sin configuración (sin llave), todo cae a la plantilla sin llamar a nadie."""

    def __init__(self, env: Mapping[str, Any], gasto: Gasto, transporte: grok.Transporte = grok.transporte_urllib):
        self.cfg = grok.config_grok(env)
        self.gasto = gasto
        self.transporte = transporte

    @property
    def configurada(self) -> bool:
        return bool(self.cfg and self.cfg["llave"])

    def _llamar(self, sistema: str, usuario: dict[str, Any], nombre: str, esquema: dict[str, Any]) -> dict[str, Any]:
        if not self.configurada:
            raise SinIA("sin llave de Grok")
        cfg = self.cfg
        mensajes = [{"role": "system", "content": sistema},
                    {"role": "user", "content": json.dumps(usuario, ensure_ascii=False)}]
        cuerpo = grok.cuerpo_solicitud(cfg, mensajes, nombre, esquema)
        reserva = grok.reserva_micro_usd(cfg, cuerpo)
        # El tope se comprueba ANTES de cada llamada, en la misma escritura que aparta la reserva.
        if not self.gasto.reservar(reserva, int(cfg["topeUSD"] * 1_000_000)):
            raise SinIA("tope de gasto de Grok alcanzado")
        real = reserva  # sin tokens reportados (tiempo límite, red) se queda la reserva
        try:
            salida, tokens = grok.completar(cfg, cuerpo, self.transporte)
            if tokens is not None:
                real = grok.micro_usd(cfg, *tokens)
            return salida
        except grok.ErrorGrok as e:
            # Con HTTP de error y sin tokens el proveedor no cobró la llamada.
            real = grok.micro_usd(cfg, *e.tokens) if e.tokens is not None else 0
            raise
        finally:
            try:
                self.gasto.ajustar(real - reserva)
            except Exception:  # noqa: BLE001 — si falla el ajuste se queda la reserva (de más, nunca de menos)
                log.exception("No se pudo ajustar el gasto de Grok")

    def interpretar(self, texto: str) -> dict[str, Any]:
        """`{banco, paso, duda, intencion}` con valores del catálogo. Lanza si el modelo no da algo válido."""
        r = self._llamar(SISTEMA_INTERPRETAR, {"mensaje_familia": enmascarar(texto)}, "interpretacion",
                         ESQUEMA_INTERPRETAR)
        banco, paso, duda, intencion = r.get("banco"), r.get("paso"), r.get("duda"), r.get("intencion")
        if banco is not None and banco not in NOMBRES_BANCOS:
            raise ValueError("banco fuera del catálogo")
        if paso is not None and (isinstance(paso, bool) or paso not in PASOS):
            raise ValueError("paso fuera del catálogo")
        if intencion not in INTENCIONES:
            raise ValueError("intención fuera del catálogo")
        if duda is not None and not isinstance(duda, str):
            raise ValueError("duda no es texto")
        duda = (enmascarar(duda.strip())[:MAX_DUDA] or None) if duda else None
        return {"banco": banco, "paso": int(paso) if paso is not None else None, "duda": duda,
                "intencion": intencion}

    def redactar(self, contexto: dict[str, Any]) -> str:
        """El mensaje con marcadores (sin llenar), ya revisado. Lanza si no pasa las reglas duras."""
        r = self._llamar(SISTEMA_REDACTAR, contexto, "mensaje", ESQUEMA_REDACTAR)
        t = mensaje_seguro(r.get("mensaje"), tuple(contexto["marcadores"]))
        if t is None:
            raise ValueError("el mensaje del modelo no pasó las reglas duras")
        return t


def _banco(nombre: str | None) -> dict[str, Any] | None:
    return next((b for b in BANCOS_CODI if b["nombre"] == nombre), None)


def _desde_reglas(texto: str) -> dict[str, Any]:
    b = identificar_banco(texto)
    return {"banco": b["nombre"] if b else None, "paso": None, "duda": None,
            "intencion": "dice_banco" if b else "otro"}


SIN_BANCO = (
    "No reconocí un banco con CoDi en tu mensaje. ¿Con qué banco pagas desde tu celular? La lista oficial de "
    f"Banxico está aquí: {LISTA_OFICIAL}. Si el tuyo no aparece, te mando una liga de pago (transferencia o "
    "tarjeta) y tu lugar queda apartado igual."
)


def respaldo(texto: str, monto_prueba_mxn: float, banco_previo: str | None = None) -> dict[str, Any]:
    """La plantilla cuando Grok no entra (sin llave, tope, falla). Igual que `responder_banco` si el texto trae
    un banco de la lista. Si no lo trae, las reglas no saben si nombró un banco que no está o si preguntó otra
    cosa («¿es seguro?», «ya no quiero»): sigue con el banco que ya había dicho o vuelve a preguntar, en vez de
    afirmar que «ese banco no aparece»."""
    if identificar_banco(texto):
        return responder_banco(texto, monto_prueba_mxn)
    previo = _banco(banco_previo)
    if previo:
        return responder_banco(previo["nombre"], monto_prueba_mxn)
    r = responder_banco(texto, monto_prueba_mxn)
    return r if r["paso"] == "preguntar_banco" else {"paso": "preguntar_banco", "mensaje": SIN_BANCO}


def atender(texto: str, ia: Adopcion | None, monto_prueba_mxn: float, colegio: str,
            banco_previo: str | None = None) -> dict[str, Any]:
    """Respuesta de `POST /api/activacion/respuesta`: lo de `responder_banco` (paso, banco?, mensaje,
    cobroPruebaMXN?) + `interpretacion` + `fuente` («grok» o «plantilla»). Nunca lanza por la IA."""
    plantilla = {**respaldo(texto, monto_prueba_mxn, banco_previo), "interpretacion": _desde_reglas(texto),
                 "fuente": "plantilla"}
    if ia is None or not ia.configurada or not texto.strip():
        return plantilla
    interp = plantilla["interpretacion"]
    try:
        if interp["banco"] is None:  # las reglas no alcanzaron
            interp = ia.interpretar(texto)
        banco = _banco(interp["banco"]) or _banco(banco_previo)
        # La decisión (activar con cobro de prueba, alternativa o preguntar el banco) la toma el código.
        if banco:
            decision = responder_banco(banco["nombre"], monto_prueba_mxn)
        elif interp["intencion"] == "dice_banco":
            decision = responder_banco(texto, monto_prueba_mxn)  # un banco que no está en la lista
        else:
            decision = {"paso": "preguntar_banco"}
        marcadores = ["liga", "colegio"] + (["monto"] if decision["paso"] == "activar" else [])
        contexto = {
            "mensaje_familia": enmascarar(texto),
            "banco": banco["nombre"] if banco else None,
            "estado_banco": banco["estado"] if banco else None,
            "paso_atorado": interp["paso"],
            "duda": interp["duda"],
            "intencion": interp["intencion"],
            "decision": {"activar": "tiene CoDi: que lo active y acepte el cobro de prueba de {monto}",
                         "alternativa": "su banco no sirve para pagar con CoDi: ofrécele otra cuenta con CoDi o "
                                        "una liga de pago; su lugar queda apartado igual",
                         "preguntar_banco": "aún no sabemos su banco: responde su duda y pregúntale con qué "
                                            "banco paga desde el celular"}[decision["paso"]],
            "marcadores": marcadores,
        }
        texto_ia = ia.redactar(contexto)
    except Exception as e:  # noqa: BLE001 — sin llave, tope, red, tiempo límite o respuesta inválida
        log.info("Grok no se usó (%s): plantilla", type(e).__name__)
        # Si el modelo sí alcanzó a entender que nombró un banco y no está en la lista, se le dice eso.
        if interp["intencion"] == "dice_banco" and interp["banco"] is None and not _banco(banco_previo):
            return {**responder_banco(texto, monto_prueba_mxn), "interpretacion": interp, "fuente": "plantilla"}
        return plantilla
    valores = {"liga": banco["ayuda"] if banco else LISTA_OFICIAL, "colegio": colegio,
               "monto": _pesos_cortos(monto_prueba_mxn)}
    r = {k: v for k, v in decision.items() if k != "mensaje"}
    return {**r, "mensaje": llenar(texto_ia, valores), "interpretacion": interp, "fuente": "grok"}
