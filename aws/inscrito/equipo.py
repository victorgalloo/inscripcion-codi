"""«Equipo»: qué hace cada agente de Inscrito ahora mismo, armado SOLO con lo que ya guarda el tablero.

Lo pide la página `public/equipo.html` por `GET /api/equipo?escuela=…`. Lógica pura: lee el tablero de la escuela
(leads, colegiaturas, fichas de adopción, facturas y bitácora), no guarda nada, no llama a pey ni a ningún modelo.

Los agentes salen del código, no de una lista: cada uno es un módulo que hace ese trabajo hoy.

  campana       embudo.py (contactar, avanzar: primer mensaje y hasta 2 recordatorios) · mensajes.CAMPANA_*
  seguimiento   embudo.py (responder, resultado_prueba, primer_cobro) · activacion.py · ia/adopcion.py
                (banco, cobro de prueba, la pregunta del sí al cobro por CoDi y también el «ya no quiero»)
  soporte       embudo.py (responder con duda o atorón; cobro de prueba fallido) · ia/adopcion.DUDAS
  cobranza      cobranza.py · agenda_cobranza.py · tablero._ejecutor_cobranza
  conciliacion  conciliacion.py (inscripción) · agenda_cobranza.marcar_pagada (colegiatura) · vencimiento.py ·
                webhooks.py · avisos.py (el aviso al colegio tras conciliar)
  facturacion   facturador.py · facturas.py (solo la inscripción: las colegiaturas no se facturan en el código)
  admisiones    api._crear_cobro · conciliacion.ETAPAS · whatsapp_flow.py (lead nuevo y cobro de la inscripción)

Columna de cada agente (`estado`), en este orden; la primera que se cumple gana:
  necesita_persona  tiene una familia que el código ya manda al colegio (recordatorios o seguimientos agotados,
                    colegiatura escalada, pago que no coincide, factura que no se pudo emitir).
  trabajando        su último hecho fue hace VENTANA_TRABAJANDO_S segundos o menos.
  atorado           tiene una familia trabada (un paso de la activación, el cobro de prueba, un cobro vencido) o su
                    último intento salió mal.
  esperando         lo demás: ya hizo su parte y le toca a la familia (o no trae familias).

Nada se inventa: lo que el tablero no sabe va como None. Montos, CLABE, ligas, RFC y celulares nunca salen de aquí
(`_limpiar` es la red final sobre toda la respuesta).
"""

from __future__ import annotations

import re
from typing import Any

from . import embudo
from .agenda_cobranza import siguiente_paso
from .cobranza import MESES, acepta_push
from .conciliacion import ETAPAS as ETAPAS_LEAD

VENTANA_TRABAJANDO_S = 90
MAX_HECHOS = 10
MAX_ACTIVIDAD = 30
OFFSET_CDMX_S = -6 * 3600

COLUMNAS = (
    {"id": "trabajando", "nombre": "Trabajando ahora",
     "regla": f"Hizo algo en los últimos {VENTANA_TRABAJANDO_S} segundos."},
    {"id": "esperando", "nombre": "Esperando a la familia",
     "regla": "Ya hizo su parte: ahora le toca a la familia, o no trae familias."},
    {"id": "atorado", "nombre": "Atorado",
     "regla": "Una familia se trabó en un paso, o su último intento salió mal."},
    {"id": "necesita_persona", "nombre": "Necesita a una persona",
     "regla": "Agotó sus intentos o un pago no cuadra: alguien del colegio habla con la familia."},
)

AGENTES = (
    {"id": "campana", "nombre": "Campaña",
     "papel": "Manda el primer mensaje y hasta 2 recordatorios para que la familia se sume a CoDi.",
     "codigo": ["embudo.py", "mensajes.py"], "espera": "que contesten"},
    {"id": "seguimiento", "nombre": "Seguimiento",
     "papel": "Lleva a cada familia por su banco, el cobro de prueba y el sí al cobro por CoDi; también recibe el «ya no quiero».",
     "codigo": ["embudo.py", "activacion.py", "ia/adopcion.py"], "espera": "su siguiente paso"},
    {"id": "soporte", "nombre": "Soporte",
     "papel": "Contesta dudas y ayuda a quien se atora en un paso o en el cobro de prueba.",
     "codigo": ["embudo.py", "ia/adopcion.py"], "espera": "su respuesta"},
    {"id": "cobranza", "nombre": "Cobranza",
     "papel": "El día de la colegiatura manda el cobro CoDi y los recordatorios; al celular solo con el sí de la familia.",
     "codigo": ["cobranza.py", "agenda_cobranza.py"], "espera": "el día de su colegiatura"},
    {"id": "conciliacion", "nombre": "Conciliación",
     "papel": "Casa cada pago CoDi con su cobro (monto y referencia) y lo marca pagado.",
     "codigo": ["conciliacion.py", "agenda_cobranza.py", "vencimiento.py", "webhooks.py"], "espera": "su pago CoDi"},
    {"id": "facturacion", "nombre": "Facturación",
     "papel": "Emite la factura de la inscripción al confirmarse el pago y se la manda a la familia.",
     "codigo": ["facturador.py", "facturas.py"], "espera": "que se timbre su factura"},
    {"id": "admisiones", "nombre": "Admisiones",
     "papel": "Atiende a la familia nueva en el chat y le manda el cobro CoDi de la inscripción.",
     "codigo": ["api.py", "conciliacion.py", "whatsapp_flow.py"], "espera": "que confirmen su inscripción"},
)
NOMBRES = {a["id"]: a["nombre"] for a in AGENTES}

ETAPA = {"contactada": "Contactada", "activando": "Activando CoDi", "registrada": "Registrada en CoDi",
         "primer_cobro": "Primer cobro con CoDi", "no_quiere": "No quiere CoDi"}
PASO_COBRANZA = {"adopcion": "invitación a pagar con CoDi", "aviso_previo": "aviso previo",
                 "aviso_vispera": "aviso de víspera", "cobro_dia": "cobro del día", "reintento_tarde": "reintento de la tarde",
                 "reintento_siguiente": "reintento del día siguiente", "ultimo_aviso": "último aviso",
                 "escalar_colegio": "pasa al colegio"}
ETAPA_LEAD = {e["id"]: e["nombre"] for e in ETAPAS_LEAD} | {"revision": "En revisión"}
FACTURA = {"timbrando": "Timbrando su factura", "pendiente": "Factura pendiente de timbre",
           "error": "No se pudo emitir la factura", "rechazada": "Factura rechazada"}

ATORADA, PARA_EL_COLEGIO = "atorada", "para_el_colegio"


# ───────── privacidad ─────────

_MONTO = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*\.\d{2}\s?MXN\b")
_LIGA = re.compile(r"https?://\S+|www\.\S+")
_NUMERO_LARGO = re.compile(r"\d(?:[\s.\-]?\d){7,}")
_RFC = re.compile(r"\b[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}\b")


def _limpiar(v: Any) -> Any:
    """Red final: ningún monto, liga, RFC ni número largo (celular, CLABE) sale en un texto."""
    if isinstance(v, str):
        v = _MONTO.sub("(monto)", v)
        v = _LIGA.sub("(liga)", v)
        v = _RFC.sub("(RFC)", v)
        return _NUMERO_LARGO.sub("••", v)
    if isinstance(v, dict):
        return {k: _limpiar(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_limpiar(x) for x in v]
    return v


def _plural(n: int, uno: str, varios: str) -> str:
    return f"{n} {uno if n == 1 else varios}"


# ───────── hechos: de la bitácora y de las conversaciones ─────────

def _hecho(en_ms: float, agente: str | None, texto: str, ok: bool = True, rechazo: bool = False) -> dict[str, Any]:
    # Al segundo: la bitácora guarda milisegundos y las conversaciones segundos; así se ordenan parejo.
    h = {"en": int(en_ms) // 1000 * 1000, "agente": agente, "texto": texto, "ok": ok}
    if rechazo:
        h["rechazo"] = True
    return h


def _paso(tipo: str) -> str:
    return PASO_COBRANZA.get(tipo, tipo.replace("_", " "))


def de_bitacora(e: dict[str, Any]) -> dict[str, Any] | None:
    """Una entrada de la bitácora del tablero → hecho de un agente, dicho sin montos, ligas ni celulares."""
    tipo, x, ok, en = e.get("tipo"), str(e.get("texto") or ""), bool(e.get("ok")), e.get("en") or 0
    if not isinstance(en, (int, float)):
        return None

    def h(agente: str | None, texto: str, ok_: bool = ok, rechazo: bool = False) -> dict[str, Any]:
        return _hecho(en, agente, texto, ok_, rechazo)

    if x.startswith("Agente de adopción · "):
        r = x.removeprefix("Agente de adopción · ")
        if m := re.fullmatch(r"(\d+) familias de ejemplo en el embudo", r):
            return h(None, f"Se cargaron {m[1]} familias de ejemplo")
        return h("seguimiento", r[:1].upper() + r[1:])
    if x.startswith("Consentimiento · "):
        r = x.removeprefix("Consentimiento · ")
        return h("seguimiento", r[:1].upper() + r[1:])
    if x.startswith("Agente de cobranza · "):
        r = x.removeprefix("Agente de cobranza · ")
        if m := re.fullmatch(r"(\d+) colegiaturas de (\d+)/(\d+) en agenda", r):
            mes = int(m[2])
            nombre = MESES[mes - 1] if 1 <= mes <= 12 else m[2]
            return h("cobranza", f"Puso en agenda {m[1]} colegiaturas de {nombre} {m[3]}")
        if m := re.match(r"(\w+) · push CoDi nuevo", r):
            return h("cobranza", f"Mandó una solicitud de cobro CoDi nueva al banco de la familia ({_paso(m[1])})")
        if m := re.match(r"(\w+) · la familia pidió el QR CoDi", r):
            return h("cobranza", f"Mandó el QR CoDi que pidió la familia ({_paso(m[1])})")
        if m := re.match(r"(.+?): sin pago tras (\d+) cobros CoDi", r):
            return h("cobranza", f"La colegiatura de {m[1]} sigue sin pago tras {m[2]} cobros CoDi: pasa al colegio", False)
        if r.startswith("error"):
            return h("cobranza", "Un paso de la cobranza falló", False)
        return h("cobranza", r)
    if m := re.match(r"WhatsApp a la familia de (.+?) \((\w+)\)", x):
        return h("cobranza", f"Le escribió a la familia de {m[1]}: {_paso(m[2])}")
    if x.startswith("WhatsApp · el bot mandó el Flow"):
        return h("admisiones", "Mandó por WhatsApp el formulario «Cobrar con CoDi»")
    if tipo == "webhook":
        if m := re.search(r"colegiatura de (.+?) pagada", x):
            return h("conciliacion", f"Casó el pago CoDi de la colegiatura de {m[1]} con su cobro: pagada", True)
        if "conciliado → Inscrito · Pagado" in x:
            return h("conciliacion", "Casó un pago CoDi con su cobro: inscripción pagada", True)
        if "conciliado → cobro a contacto pagado" in x:
            return h("conciliacion", "Casó un pago CoDi con su cobro: cobro a un contacto pagado", True)
        if "RECHAZADO" in x:
            return h("conciliacion", "Un pago CoDi no coincide con su cobro: pasa a revisión", False,
                     rechazo="colegiatura RECHAZADO" in x)
        if "repetido" in x:
            return h("conciliacion", "Llegó repetido el aviso de un pago: lo ignoró", True)
        return h("conciliacion", "Llegó un pago CoDi sin cobro que coincida", False)
    if tipo == "vencimiento":
        if "venció sin webhook" in x:
            return h("conciliacion", "Revisó un cobro vencido: no se pagó", True)
        if "PAID sin webhook · conciliado" in x:
            return h("conciliacion", "Encontró pagado un cobro sin aviso y lo casó", True)
        if "PAID sin webhook" in x:
            return h("conciliacion", "Encontró pagado un cobro sin aviso, pero no cuadra", False)
        return h("conciliacion", "No pudo consultar un cobro vencido", False)
    if tipo == "ntfy":
        quien = "al colegio" if "colegio" in x else "a la familia" if "familia" in x else "a quien cobró"
        return h("conciliacion", f"Avisó {quien} del pago" if ok else f"No pudo avisar {quien} del pago")
    if tipo == "factura":
        if m := re.match(r"Factura CFDI 4\.0 (\w+) · (.+?) · ", x):
            a_nombre = "público en general" if m[2] == "público en general" else "a nombre de la familia"
            return h("facturacion", f"Factura {m[1]} ({a_nombre})")
        if x.startswith("Factura sustituida"):
            return h("facturacion", "Cambió la factura a los datos fiscales de la familia")
        if re.match(r"Factura \S+ cancelada", x):
            return h("facturacion", "Canceló una factura")
        if m := re.match(r"Webhook factura\.(\w+)", x):
            return h("facturacion", f"El servicio de timbrado avisó: factura {m[1]}")
        return h("facturacion", "No pudo emitir la factura", False)
    if tipo == "cobro":
        if m := re.match(r"Mensaje de Cobro nuevo \((push|QR)", x):
            como = "al banco de la familia" if m[1] == "push" else "con QR en el chat"
            return h("admisiones", f"Mandó el cobro CoDi de la inscripción {como}")
        if x.startswith("Flow data_exchange"):
            return h("admisiones", "Mandó un cobro CoDi a un contacto (formulario de WhatsApp)")
    if tipo == "crm" and (m := re.match(r"Nuevo lead por WhatsApp: (.+)", x)):
        return h("admisiones", f"Familia nueva por WhatsApp: {m[1]}")
    return h(None, x)


def de_conversacion(f: dict[str, Any]) -> list[dict[str, Any]]:
    """Los mensajes que mandaron los agentes de adopción a esta familia (sin el texto: solo qué hicieron)."""
    hechos, previo = [], None
    primero = True
    for m in f.get("conversacion") or []:
        agente = m.get("agente")
        if m.get("de") == "agente" and agente in ("campana", "seguimiento", "soporte") and isinstance(m.get("en"), (int, float)):
            if agente == "campana":
                texto = f"Primer mensaje a {f['familia']}" if primero else f"Recordatorio a {f['familia']}"
            else:
                texto = f"Contestó a {f['familia']}" if previo == "familia" else f"Le escribió a {f['familia']}"
            hechos.append(_hecho(m["en"] * 1000, agente, texto))
            primero = False
        previo = m.get("de")
    return hechos


# ───────── las familias de cada agente ─────────

def _para_el_colegio(f: dict[str, Any]) -> bool:
    """La misma regla de embudo.siguiente: «le toca al colegio llamarle»."""
    e = f.get("etapa")
    if e == "contactada" and not f.get("contesto"):
        return (f.get("recordatorios") or 0) >= embudo.MAX_RECORDATORIOS
    return e in ("contactada", "activando") and (f.get("toques") or 0) >= embudo.MAX_SEGUIMIENTOS


def _atorada(f: dict[str, Any]) -> bool:
    return f.get("etapa") == "activando" and bool(f.get("pasoAtorado") or f.get("pruebaFallida"))


def _paso_ficha(f: dict[str, Any]) -> str:
    etapa = ETAPA.get(f.get("etapa") or "", "Sin contactar")
    if f.get("etapa") == "activando" and f.get("pasoAtorado"):
        return f"{etapa} · atorada en el paso {f['pasoAtorado']}"
    if f.get("etapa") == "activando" and f.get("pruebaFallida"):
        return f"{etapa} · el cobro de prueba no pasó"
    if f.get("banco") and f.get("etapa") in ("contactada", "activando"):
        return f"{etapa} · {f['banco']}"
    return etapa


def _familia_ficha(f: dict[str, Any]) -> dict[str, Any]:
    situacion = PARA_EL_COLEGIO if _para_el_colegio(f) else ATORADA if _atorada(f) else None
    return {"id": f["familiaId"], "familia": f["familia"], "paso": _paso_ficha(f), "siguiente": embudo.siguiente(f),
            "situacion": situacion}


def _nombre_de_colegiatura(c: dict[str, Any], fichas: list[dict[str, Any]]) -> str:
    fid = c["plan"].get("familiaId")
    f = next((x for x in fichas if x.get("familiaId") == fid), None)
    return f["familia"] if f else f"Familia de {c['plan'].get('alumno') or 'sin dato'}"


def _familias_cobranza(cs: list[dict[str, Any]], fichas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    salida = []
    for c in cs:
        if c.get("pagada"):
            continue
        hechos = c.get("hechos") or []
        escalada = "escalar_colegio" in hechos
        paso = f"Colegiatura · {_paso(hechos[-1])}" if hechos else "Colegiatura en agenda"
        try:
            p = siguiente_paso(c)
        except (KeyError, TypeError, ValueError):
            p = None
        if escalada:
            siguiente = "Nada: ya pasó al colegio."
        elif p is None:
            siguiente = "Ya no le quedan pasos este mes."
        elif p["cobra"] and "push" in p["medios"]:
            siguiente = f"Sigue: {_paso(p['tipo'])}, con solicitud de cobro CoDi a su banco."
        elif p["cobra"]:
            siguiente = f"Sigue: {_paso(p['tipo'])}, solo mensaje con el monto y QR si lo pide."
        else:
            siguiente = f"Sigue: {_paso(p['tipo'])}."
        if not acepta_push(c["plan"]) and not escalada:
            siguiente += " Sin su sí, no se le cobra al celular."
        salida.append({"id": c["id"], "familia": _nombre_de_colegiatura(c, fichas), "paso": paso, "siguiente": siguiente,
                       "situacion": PARA_EL_COLEGIO if escalada else None})
    return salida


def _vigente(cobro: dict[str, Any] | None) -> bool:
    return bool(cobro) and (cobro.get("estado") or "vigente") == "vigente"


def _familias_conciliacion(t: dict[str, Any], fichas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    salida = []
    for c in t.get("colegiaturas") or []:
        if not c.get("pagada") and c.get("cobros"):
            salida.append({"id": c["id"], "familia": _nombre_de_colegiatura(c, fichas),
                           "paso": f"Colegiatura · cobro CoDi enviado ({_paso(c['cobros'][-1].get('tipo') or '')})",
                           "siguiente": "Casarlo con su cobro en cuanto llegue el pago.", "situacion": None})
    for l in t.get("leads") or []:
        if l.get("etapa") == "revision":
            salida.append({"id": l["id"], "familia": l.get("familia") or "sin dato", "paso": "Inscripción · pago que no coincide",
                           "siguiente": "Alguien del colegio lo revisa o lo devuelve desde su banco.",
                           "situacion": PARA_EL_COLEGIO})
        elif l.get("etapa") == "cobro_enviado" and _vigente(l.get("cobro")):
            salida.append({"id": l["id"], "familia": l.get("familia") or "sin dato", "paso": "Inscripción · cobro CoDi enviado",
                           "siguiente": "Casarlo con su cobro en cuanto llegue el pago.", "situacion": None})
    return salida


def _familias_facturacion(leads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    salida = []
    for l in leads:
        r = l.get("factura") or {}
        estado = r.get("estado")
        if l.get("etapa") != "pagado" or estado not in FACTURA:
            continue
        error = estado in ("error", "rechazada")
        salida.append({"id": l["id"], "familia": l.get("familia") or "sin dato", "paso": f"Inscripción pagada · {FACTURA[estado]}",
                       "siguiente": "El colegio revisa la factura con su servicio de timbrado." if error
                       else "Mandarla a la familia en cuanto se timbre.",
                       "situacion": PARA_EL_COLEGIO if error else None})
    return salida


def _familias_admisiones(leads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    salida = []
    for l in leads:
        etapa = l.get("etapa")
        if etapa in ("pagado", "revision"):
            continue
        cobro = l.get("cobro")
        vencido = bool(cobro) and not _vigente(cobro)
        if vencido:
            siguiente = "Su cobro CoDi venció sin pago: hay que mandarle uno nuevo."
        elif etapa == "cobro_enviado":
            siguiente = "Esperando que acepte el cobro CoDi en su banco."
        elif etapa == "informes":
            siguiente = "Cuando confirme el grado, le manda el cobro CoDi de la inscripción."
        else:
            siguiente = "Esperando que pida informes por WhatsApp."
        salida.append({"id": l["id"], "familia": l.get("familia") or "sin dato",
                       "paso": f"Inscripción · {ETAPA_LEAD.get(etapa, 'sin dato')}", "siguiente": siguiente,
                       "situacion": ATORADA if vencido else None})
    return salida


# ───────── la columna y el «ahora» de cada agente ─────────

def estado_agente(familias: list[dict[str, Any]], hechos: list[dict[str, Any]], ahora_ms: int,
                  rechazos: int = 0) -> str:
    """La regla de las cuatro columnas (ver el docstring del módulo). `hechos`, del más nuevo al más viejo."""
    if rechazos or any(f["situacion"] == PARA_EL_COLEGIO for f in familias):
        return "necesita_persona"
    if hechos and ahora_ms - hechos[0]["en"] <= VENTANA_TRABAJANDO_S * 1000:
        return "trabajando"
    if any(f["situacion"] == ATORADA for f in familias) or (hechos and not hechos[0]["ok"]):
        return "atorado"
    return "esperando"


def _ahora(agente: dict[str, Any], estado: str, familias: list[dict[str, Any]], hechos: list[dict[str, Any]],
           rechazos: int) -> str:
    if estado == "necesita_persona":
        casos = [f for f in familias if f["situacion"] == PARA_EL_COLEGIO]
        n = len(casos) + rechazos
        detalle = f" {casos[0]['familia']}: {casos[0]['siguiente']}" if casos else " Un pago de colegiatura no coincide con su cobro."
        return f"{_plural(n, 'caso le toca', 'casos le tocan')} al colegio.{detalle}"
    if estado == "trabajando":
        return hechos[0]["texto"]
    if estado == "atorado":
        f = next((x for x in familias if x["situacion"] == ATORADA), None)
        if f:
            return f"{f['familia']}: {f['paso'].split(' · ', 1)[-1]}"
        return f"Su último intento salió mal: {hechos[0]['texto']}"
    if familias:
        return f"{_plural(len(familias), 'familia esperando', 'familias esperando')} {agente['espera']}"
    return "Sin familias en este momento"


def _inicio_del_dia_ms(ahora_ms: int) -> int:
    s = ahora_ms // 1000 + OFFSET_CDMX_S
    return (s - s % 86400 - OFFSET_CDMX_S) * 1000


# ───────── la respuesta ─────────

def equipo(t: dict[str, Any], ahora_ms: int, colegio: str | None = None) -> dict[str, Any]:
    """Lo que dibuja la página «Equipo» para el tablero `t` (el de tablero.py, tal como se guarda)."""
    fichas = [f for f in t.get("adopcion") or [] if f.get("familiaId") and f.get("familia")]
    leads = [l for l in t.get("leads") or [] if l.get("id")]
    colegiaturas = [c for c in t.get("colegiaturas") or [] if c.get("id") and isinstance(c.get("plan"), dict)]

    todos = [h for e in t.get("bitacora") or [] if isinstance(e, dict) and (h := de_bitacora(e))]
    for f in fichas:
        todos += de_conversacion(f)
    # Del más nuevo al más viejo; en el mismo segundo, el que va después en la lista (las conversaciones van después
    # de la bitácora) sale primero.
    todos = [h for _, h in sorted(enumerate(todos), key=lambda x: (x[1]["en"], x[0]), reverse=True)]

    familias_de = {
        **{a: [_familia_ficha(f) for f in fichas if f.get("agente") == a] for a in ("campana", "seguimiento", "soporte")},
        "cobranza": _familias_cobranza(colegiaturas, fichas),
        "conciliacion": _familias_conciliacion({**t, "colegiaturas": colegiaturas, "leads": leads}, fichas),
        "facturacion": _familias_facturacion(leads),
        "admisiones": _familias_admisiones(leads),
    }
    hoy = _inicio_del_dia_ms(ahora_ms)
    agentes = []
    for a in AGENTES:
        hechos = [h for h in todos if h["agente"] == a["id"]]
        familias = familias_de[a["id"]]
        rechazos = sum(1 for h in hechos if h.get("rechazo")) if a["id"] == "conciliacion" else 0
        estado = estado_agente(familias, hechos, ahora_ms, rechazos)
        agentes.append({
            "id": a["id"], "nombre": a["nombre"], "papel": a["papel"], "codigo": a["codigo"], "estado": estado,
            "ahora": _ahora(a, estado, familias, hechos, rechazos), "familias": familias,
            "hechos": [{"en": h["en"], "texto": h["texto"], "ok": h["ok"]} for h in hechos[:MAX_HECHOS]],
            "cuenta": sum(1 for h in hechos if h["en"] >= hoy),
            "ultimoEn": hechos[0]["en"] if hechos else None,
        })

    cobranza_ids = {c["plan"].get("familiaId") for c in colegiaturas if not c.get("pagada")}

    def quien(f: dict[str, Any]) -> str | None:
        if f.get("agente") in NOMBRES:
            return f["agente"]
        if f.get("etapa") == "registrada" and f["familiaId"] in cobranza_ids:
            return "cobranza"
        return None

    tablero_familias = []
    for f in fichas:
        if not f.get("etapa"):
            continue
        a = quien(f)
        tablero_familias.append({**_familia_ficha(f), "etapa": f["etapa"], "agente": a,
                                 "agenteNombre": NOMBRES.get(a) if a else None})

    e = embudo.embudo(fichas)
    pagadas = [l for l in leads if l.get("etapa") == "pagado" and l.get("factura")]
    e["facturadas"] = sum(1 for l in pagadas if (l["factura"] or {}).get("estado") == "timbrada") if pagadas else None
    contactadas = sum(1 for f in fichas if f.get("etapa"))

    return _limpiar({
        "escuela": t.get("escuela") or None,
        "colegio": colegio,
        "generadoEn": ahora_ms,
        "registradas": {"n": e["registradas"], "de": contactadas or None},
        "embudo": e,
        "columnas": list(COLUMNAS),
        "agentes": agentes,
        "familias": tablero_familias,
        "actividad": [{"en": h["en"], "agente": h["agente"], "agenteNombre": NOMBRES.get(h["agente"]) if h["agente"] else None,
                       "texto": h["texto"], "ok": h["ok"]} for h in todos[:MAX_ACTIVIDAD]],
    })
