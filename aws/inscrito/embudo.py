"""Embudo de adopción por familia: la «venta» de Inscrito es la familia registrada en CoDi.

    contactada → activando → registrada → primer_cobro        (y, aparte, no_quiere)

Una ficha por familia (vive en el tablero de la escuela, `t["adopcion"]`, con la misma escritura condicional que lo
demás). Las transiciones las decide este código, nunca el modelo:

  - `contactada`   al salir el primer mensaje de la campaña (`contactar`).
  - `activando`    cuando la familia dice un banco con CoDi (paso `activar`) o pide ayuda con un paso (`atorado`).
  - `registrada`   cuando paga el cobro de prueba (`resultado_prueba(..., "pagado")`); ahí se le hace la pregunta del
                   cobro por CoDi (PREGUNTA_COBRO_CODI). El cobro de prueba pagado no es un sí.
  - `primer_cobro` solo cuando aceptó el cobro por CoDi Y se concilió su primera colegiatura (`primer_cobro`).
  - `no_quiere`    cuando lo dice; desde ahí `avanzar` ya no le manda nada.

Papel de cada agente (`agente`: quién la atiende ahora; `None` cuando ya nadie la sigue):
  - `campana`     el primer mensaje y los recordatorios a quien no ha contestado (2 como máximo).
  - `seguimiento` lleva a quien está activando: su banco, su paso, el cobro de prueba y la pregunta del sí.
  - `soporte`     contesta dudas y atorones.

Lo que entiende y redacta el agente sale de `ia.adopcion.atender` (reglas, Grok o plantilla); aquí solo se decide la
etapa y se guarda la conversación. El celular nunca sale completo (`publica`) y lo que escribe la familia se guarda
con los números largos enmascarados (un celular, una CLABE).

Lógica pura: sin storage ni red. Datos de la demo, todos ficticios: `fichas_de_ejemplo`.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from .activacion import BANCOS_CODI, interpretar_consentimiento, mensaje_tras_prueba
from .ia.adopcion import DUDAS, _desde_reglas
from .mensajes import (
    CAMPANA_PRIMERO,
    CAMPANA_RECORDATORIO,
    CONSENTIMIENTO_NO,
    CONSENTIMIENTO_NO_ENTENDI,
    CONSENTIMIENTO_RETIRO,
    CONSENTIMIENTO_SI,
    SEGUIMIENTO_PASO,
    SEGUIMIENTO_PRUEBA,
    SEGUIMIENTO_PRUEBA_FALLIDA,
    SEGUIMIENTO_SIN_BANCO,
    YA_REGISTRADA,
)
from .pagos.tipos import enmascarar_celular

Ficha = dict[str, Any]
# atender(texto, banco_previo) → lo de `ia.adopcion.atender`: {paso, banco?, mensaje, interpretacion, fuente, …}
Atender = Callable[[str, "str | None"], dict[str, Any]]

AVANCE = ("contactada", "activando", "registrada", "primer_cobro")
ETAPAS = (*AVANCE, "no_quiere")
AGENTES = ("campana", "seguimiento", "soporte")
MAX_RECORDATORIOS = 2  # de campaña, a quien no ha contestado
MAX_SEGUIMIENTOS = 2   # de seguimiento, por etapa
MAX_CONVERSACION = 24  # mensajes que se guardan por familia (el item de DynamoDB tiene tope de 400 KB)
MAX_TEXTO = 500
DIA = 24 * 3600

_NUMERO_LARGO = re.compile(r"\d(?:[\s.\-]?\d){7,}")


def privado(texto: str) -> str:
    """Lo que escribe la familia, sin números largos completos: «márcame al 55 0000 0042» → «… •• •••• ••42»."""
    return _NUMERO_LARGO.sub(lambda m: enmascarar_celular(re.sub(r"\D", "", m.group())), texto.strip()[:MAX_TEXTO])


def _banco(nombre: str | None) -> dict[str, Any] | None:
    return next((b for b in BANCOS_CODI if b["nombre"] == nombre), None)


def _agregar(f: Ficha, de: str, texto: str, en: int, agente: str | None = None, fuente: str | None = None) -> Ficha:
    m: dict[str, Any] = {"de": de, "texto": texto, "en": en}
    if agente:
        m["agente"] = agente
    if fuente:
        m["fuente"] = fuente
    return {**f, "conversacion": [*f["conversacion"], m][-MAX_CONVERSACION:], "actualizadaEn": en}


def _mover(f: Ficha, etapa: str) -> Ficha:
    """Cambia de etapa. `alcanzo` guarda todas las etapas del avance por las que ya pasó (el embudo es acumulado)."""
    if f.get("etapa") == etapa:
        return f
    alcanzo = list(f.get("alcanzo") or [])
    if etapa in AVANCE:
        for e in AVANCE[: AVANCE.index(etapa) + 1]:
            if e not in alcanzo:
                alcanzo.append(e)
    return {**f, "etapa": etapa, "alcanzo": alcanzo, "toques": 0}


def nueva_ficha(familia_id: str, familia: str, alumno: str, celular: str) -> Ficha:
    """Una familia todavía sin contactar (sin etapa)."""
    return {"familiaId": familia_id, "familia": familia, "alumno": alumno, "celular": celular, "etapa": None,
            "alcanzo": [], "banco": None, "pasoAtorado": None, "duda": None, "agente": None, "conversacion": [],
            "contesto": False, "recordatorios": 0, "toques": 0, "aceptoCobroCodi": None, "pregunta": None}


def contactar(f: Ficha, colegio: str, en: int) -> Ficha:
    """El primer mensaje de la campaña. Solo una vez."""
    if f.get("etapa"):
        raise ValueError("la familia ya fue contactada")
    f = _agregar(f, "agente", CAMPANA_PRIMERO.format(colegio=colegio, alumno=f["alumno"]), en, "campana", "plantilla")
    return {**_mover(f, "contactada"), "agente": "campana"}


# ───────── la familia contesta ─────────

def responder(f: Ficha, texto: str, en: int, atender: Atender) -> tuple[Ficha, dict[str, Any]]:
    """Guarda lo que escribió la familia y lo que contesta el agente, y mueve la etapa. Devuelve (ficha, salida) con
    `{interpretacion, mensaje, fuente, agente, paso, consentimiento?}`."""
    if not f.get("etapa"):
        raise ValueError("la familia todavía no fue contactada")
    f = {**_agregar(f, "familia", privado(texto), en), "contesto": True}
    if f["etapa"] in ("registrada", "primer_cobro"):
        return _responder_registrada(f, texto, en)
    r = atender(texto, f.get("banco"))
    i = r["interpretacion"]
    agente = "soporte" if i["intencion"] in ("duda", "atorado") else "seguimiento"
    if r.get("banco"):
        f = {**f, "banco": r["banco"]}
    if i.get("duda"):
        f = {**f, "duda": i["duda"]}
    if r["paso"] == "no_quiere":
        f = {**_mover(f, "no_quiere"), "pasoAtorado": None}
    elif r["paso"] == "activar" or (i["intencion"] == "atorado" and r["paso"] != "alternativa"):
        f = {**_mover(f, "activando"), "pasoAtorado": i["paso"] if i["intencion"] == "atorado" else None}
    f = _agregar(f, "agente", r["mensaje"], en, agente, r["fuente"])
    f = {**f, "agente": None if f["etapa"] == "no_quiere" else agente}
    salida = {"interpretacion": i, "mensaje": r["mensaje"], "fuente": r["fuente"], "agente": agente, "paso": r["paso"]}
    if r.get("cobroPruebaMXN") is not None:
        salida["cobroPruebaMXN"] = r["cobroPruebaMXN"]
    return f, salida


def _responder_registrada(f: Ficha, texto: str, en: int) -> tuple[Ficha, dict[str, Any]]:
    """Ya registrada: su sí o su no al cobro por CoDi (o el retiro), sus dudas, y nada de volver a activar."""
    i = _desde_reglas(texto)
    pendiente = f.get("pregunta") == "aceptoCobroCodi"
    acepto = f.get("aceptoCobroCodi") is True
    c = interpretar_consentimiento(texto)
    if c == "no" and i["intencion"] in ("atorado", "duda"):
        c = None  # «no me sale», «no sé si es seguro»: no es un no
    if c is None and i["intencion"] == "no_quiere" and (pendiente or acepto):
        c = "no"
    if c == "no" and acepto:
        c = "retira"
    if c == "retira" and not acepto:
        c = "no"
    if c in ("si", "no") and not pendiente and not (c == "si" and not acepto):
        c = None  # ya contestó: un «sí»/«no» suelto no cambia nada
    agente = "seguimiento"
    if c:
        mensaje = {"si": CONSENTIMIENTO_SI, "no": CONSENTIMIENTO_NO, "retira": CONSENTIMIENTO_RETIRO}[c]
        f = {**f, "aceptoCobroCodi": c == "si", "pregunta": None, "consentimientoEn": en}
    elif i["intencion"] == "duda" and i["duda"] in DUDAS:
        agente = "soporte"
        mensaje = DUDAS[i["duda"]] + (f"\n\n{CONSENTIMIENTO_NO_ENTENDI}" if pendiente else "")
    elif pendiente:
        mensaje = CONSENTIMIENTO_NO_ENTENDI
    else:
        mensaje = YA_REGISTRADA
    f = _agregar(f, "agente", mensaje, en, agente, "plantilla")
    f = {**f, "agente": "seguimiento" if f.get("pregunta") else agente if not c else None}
    salida: dict[str, Any] = {"interpretacion": i, "mensaje": mensaje, "fuente": "plantilla", "agente": agente,
                              "paso": "consentimiento" if c else "registrada"}
    if c:
        salida.update(consentimiento=c, acepta=c == "si")
    return f, salida


# ───────── cobro de prueba y primer cobro ─────────

def resultado_prueba(f: Ficha, resultado: str, en: int) -> tuple[Ficha, dict[str, Any]]:
    """Resultado del cobro de prueba. `pagado` → registrada y la pregunta del cobro por CoDi; `rechazado` o `vencido`
    → sigue activando. ValueError si a esa familia todavía no se le mandó un cobro de prueba."""
    if resultado not in ("pagado", "rechazado", "vencido"):
        raise ValueError("resultado debe ser pagado, rechazado o vencido")
    banco = _banco(f.get("banco"))
    if f.get("etapa") != "activando" or not banco or banco["estado"] != "paga":
        raise ValueError("esta familia no tiene un cobro de prueba pendiente (primero dice un banco con CoDi)")
    mensaje = mensaje_tras_prueba(resultado)
    if resultado == "pagado":
        f = {**_mover(f, "registrada"), "pasoAtorado": None, "pregunta": "aceptoCobroCodi", "registradaEn": en,
             "pruebaFallida": False}
        agente = "seguimiento"
    else:
        f = {**f, "pruebaFallida": True}
        agente = "soporte"
    f = {**_agregar(f, "agente", mensaje, en, agente, "plantilla"), "agente": agente}
    salida: dict[str, Any] = {"mensaje": mensaje, "agente": agente, "fuente": "plantilla", "resultado": resultado}
    if resultado == "pagado":
        salida["pregunta"] = "aceptoCobroCodi"
    return f, salida


def primer_cobro(f: Ficha, acepto: bool, en: int) -> Ficha:
    """Se concilió su primera colegiatura. Cuenta como `primer_cobro` solo si está registrada y aceptó el cobro por CoDi
    (`acepto`: el sí vigente del plan de colegiatura). Si no, la ficha no cambia."""
    if f.get("etapa") != "registrada" or not acepto:
        return f
    return {**_mover(f, "primer_cobro"), "primerCobroEn": en, "agente": None}


# ───────── el siguiente paso del agente (en la demo, a mano) ─────────

def avanzar(f: Ficha, en: int) -> tuple[Ficha, dict[str, Any]]:
    """Lo que le toca hacer al agente con esta familia: recordatorio de campaña, seguimiento de su banco o su paso, o
    recordarle la pregunta del sí. `no_quiere`, ya decidida o `primer_cobro`: nada."""
    etapa = f.get("etapa")
    mensaje, agente = None, None
    if etapa == "contactada" and not f.get("contesto"):
        if f["recordatorios"] < MAX_RECORDATORIOS:
            mensaje, agente = CAMPANA_RECORDATORIO, "campana"
            f = {**f, "recordatorios": f["recordatorios"] + 1}
    elif etapa in ("contactada", "activando") and f["toques"] < MAX_SEGUIMIENTOS:
        banco = _banco(f.get("banco"))
        if not banco:
            mensaje = SEGUIMIENTO_SIN_BANCO
        elif etapa == "activando" and f.get("pasoAtorado"):
            mensaje = SEGUIMIENTO_PASO.format(n=f["pasoAtorado"], banco=banco["nombre"])
        elif etapa == "activando" and f.get("pruebaFallida"):
            mensaje = SEGUIMIENTO_PRUEBA_FALLIDA.format(banco=banco["nombre"])
        elif etapa == "activando":
            mensaje = SEGUIMIENTO_PRUEBA.format(banco=banco["nombre"])
        else:
            mensaje = SEGUIMIENTO_SIN_BANCO  # dijo un banco que no paga con CoDi: ¿tiene otro?
        agente = "seguimiento"
        f = {**f, "toques": f["toques"] + 1}
    elif etapa == "registrada" and f.get("pregunta") and f["toques"] < 1:
        mensaje, agente = CONSENTIMIENTO_NO_ENTENDI, "seguimiento"
        f = {**f, "toques": f["toques"] + 1}
    if mensaje:
        f = {**_agregar(f, "agente", mensaje, en, agente, "plantilla"), "agente": agente}
    return f, {"mensaje": mensaje, "agente": agente, "fuente": "plantilla" if mensaje else None}


# ───────── lo que ve el navegador ─────────

def siguiente(f: Ficha) -> str:
    """Qué hará el agente con esta familia y cuándo, en palabras."""
    etapa = f.get("etapa")
    banco = f.get("banco")
    if etapa == "no_quiere":
        return "Nada: no quiere CoDi. Solo le contesta si vuelve a escribir."
    if etapa == "primer_cobro":
        return "Nada: ya pagó su primera colegiatura con CoDi."
    if etapa == "registrada":
        if f.get("pregunta"):
            return "Esperando su sí o su no al cobro por CoDi." + (" Mañana se lo recuerda." if f["toques"] < 1 else "")
        if f.get("aceptoCobroCodi"):
            return "Esperando su primera colegiatura por CoDi (la cobra el agente de cobranza)."
        return "Sin solicitudes CoDi: el agente de cobranza le avisa el monto y le manda el QR si lo pide."
    if etapa == "contactada" and not f.get("contesto"):
        if f["recordatorios"] < MAX_RECORDATORIOS:
            return "Recordatorio mañana si no contesta."
        return f"Sin respuesta tras {MAX_RECORDATORIOS} recordatorios: le toca al colegio llamarle."
    if f["toques"] >= MAX_SEGUIMIENTOS:
        return f"Sin avance tras {MAX_SEGUIMIENTOS} seguimientos: le toca al colegio llamarle."
    if etapa == "activando" and f.get("pasoAtorado"):
        return f"Mañana le pregunta cómo va con el paso {f['pasoAtorado']}."
    if etapa == "activando" and banco and f.get("pruebaFallida"):
        return "Esperando que revise CoDi para volver a mandarle el cobro de prueba."
    if etapa == "activando" and banco:
        return f"Esperando el cobro de prueba en {banco}. Mañana le recuerda."
    return "Esperando que diga su banco. Mañana le vuelve a preguntar."


def publica(f: Ficha) -> dict[str, Any]:
    """La ficha para el navegador: el celular enmascarado y sin contadores internos."""
    return {"familiaId": f["familiaId"], "familia": f["familia"], "alumno": f["alumno"],
            "celular": enmascarar_celular(f["celular"]), "etapa": f["etapa"], "banco": f.get("banco"),
            "pasoAtorado": f.get("pasoAtorado"), "duda": f.get("duda"), "agente": f.get("agente"),
            "aceptoCobroCodi": f.get("aceptoCobroCodi"), "pregunta": f.get("pregunta"),
            "conversacion": f["conversacion"], "siguiente": siguiente(f)}


def embudo(fichas: list[Ficha]) -> dict[str, int]:
    """Acumulado: una familia registrada cuenta también como contactada y activando."""
    def n(etapa: str) -> int:
        return sum(1 for f in fichas if etapa in (f.get("alcanzo") or []))

    return {"contactadas": n("contactada"), "activando": n("activando"), "registradas": n("registrada"),
            "primerCobro": n("primer_cobro"), "noQuieren": sum(1 for f in fichas if f.get("etapa") == "no_quiere")}


# ───────── demo ─────────

# Familias ficticias. Navarro, Ibarra y Salas son las mismas del agente de cobranza (demo.planes_de_ejemplo): su
# ficha se enlaza con su plan de colegiatura por `familiaId`. Celulares 55 0000 00xx: no son números reales.
FAMILIAS_DEMO = (
    ("fam-navarro", "Familia Navarro", "Sofía", "5500000011", ["Tengo BBVA", "pagado", "Sí"]),
    ("fam-ibarra", "Familia Ibarra", "Mateo", "5500000012", ["Tengo Banorte", "No encuentro la opción de CoDi en la app"]),
    ("fam-salas", "Familia Salas", "Lucía", "5500000013", ["¿Es seguro?", "Uso Santander", "pagado", "Sí, por favor"]),
    ("fam-quintero", "Familia Quintero", "Emilia", "5500000014", []),
    ("fam-olvera", "Familia Olvera", "Diego", "5500000015", ["Banamex", "pagado", "Sí", "primer_cobro"]),
    ("fam-rendon", "Familia Rendón", "Valentina", "5500000016", ["Prefiero pagar con transferencia"]),
)


def fichas_de_ejemplo(ahora: int, colegio: str, atender: Atender) -> list[Ficha]:
    """Las 6 familias de la demo, cada una llevada por las MISMAS funciones de arriba (con las plantillas), así su
    etapa y su conversación salen del código: una por etapa, Ibarra atorada en el paso 1 y Rendón que no quiere."""
    fichas = []
    for k, (fid, familia, alumno, celular, guion) in enumerate(FAMILIAS_DEMO):
        en = ahora - 3 * DIA + k * 600
        f = contactar(nueva_ficha(fid, familia, alumno, celular), colegio, en)
        for paso in guion:
            en += 3600
            if paso == "pagado":
                f, _ = resultado_prueba(f, "pagado", en)
            elif paso == "primer_cobro":
                f = primer_cobro(f, f.get("aceptoCobroCodi") is True, en)
            else:
                f, _ = responder(f, paso, en, atender)
        fichas.append(f)
    return fichas
