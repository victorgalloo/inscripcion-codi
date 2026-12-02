"""Puerta para agentes de IA («402 en pesos con CoDi»). Port de `src/agente.ts`.

  GET  /agente/oferta.json          catálogo legible por máquina (programas, colegiaturas, cupo y protocolo 402 CoDi)
  GET  /llms.txt                    guía en Markdown para agentes (ChatGPT, Claude, etc.)
  POST /api/agente/apartar          solicita apartar lugar (alias: POST /api/inscripcion)
                                    • sin pago conciliado → HTTP 402 Payment Required con cobro CoDi (QR o push)
                                    • con payment_token ya pagado → HTTP 200 OK («Inscrito · Pagado»)
  GET  /api/agente/apartar/{token}  poll_url para verificar si la familia ya autorizó el cobro en su banco

La factura (CFDI 4.0) llega sola al confirmarse el pago: la emite el agente facturador (facturador.py). El
agente de IA solo necesita POST /api/facturas/datos-fiscales si la familia la quiere a su nombre.

Las funciones que en el TS devuelven un `Response` aquí devuelven la respuesta de API Gateway (respuestas.py).
El almacén es el tablero (tablero.py) o `AlmacenMemoria` en las pruebas.
"""

from __future__ import annotations

import copy
import math
import re
import time
import unicodedata
import uuid
from collections.abc import Mapping
from typing import Any, Callable, Protocol
from urllib.parse import quote

from .conciliacion import Lead, conciliar, nueva_referencia, numero_texto
from .demo import CELULAR_DEMO, ESCUELA_DEMO, VIGENCIA_SEGUNDOS, leads_de_ejemplo
from .facturacion.tipos import texto_js
from .mensajes import AVISO_PRIVACIDAD, mensaje_antes_del_cobro, pesos
from .modo import beneficiario_segun_modo, celular_destino, cuota_segun_modo
from .pagos.tipos import validar_celular, validar_politica_cobro
from .qr import qr_svg
from .respuestas import JSON, respuesta
from .vencimiento import esta_vigente

ESCUELA_AGENTE_DEFAULT = "demo-agente01"
ESCUELA_RE = re.compile(r"demo-[a-z0-9]{8,24}")


def _programa(id_: str, grado: str, nivel: str, inscripcion: int, colegiatura: int, cupo: int, concepto: str) -> dict[str, Any]:
    return {"id": id_, "grado": grado, "nivel": nivel, "inscripcionCatalogoMXN": inscripcion,
            "colegiaturaMensualMXN": colegiatura, "colegiaturasPorCiclo": 10, "cupoTotal": cupo,
            # ≤ 40 caracteres, sin acentos ni datos personales (viaja en la orden SPEI/CoDi).
            "conceptoCodi": concepto}


PROGRAMAS_OFERTA = (
    _programa("kinder-2", "Kínder 2", "Preescolar", 4200, 5400, 8, "Inscripcion 2027-28 Kinder 2"),
    _programa("1-primaria", "1° primaria", "Primaria", 4850, 6200, 6, "Inscripcion 2027-28 1o primaria"),
    _programa("2-primaria", "2° primaria", "Primaria", 4850, 6200, 6, "Inscripcion 2027-28 2o primaria"),
    _programa("3-primaria", "3° primaria", "Primaria", 4850, 6200, 6, "Inscripcion 2027-28 3o primaria"),
    _programa("1-secundaria", "1° secundaria", "Secundaria", 5600, 7100, 8, "Inscripcion 2027-28 1o secundaria"),
)


class AlmacenAgente(Protocol):
    """Lo del tablero que usa el flujo de agentes."""

    def estado(self) -> dict[str, Any]: ...
    def lead(self, lead_id: str) -> dict[str, Any]: ...
    def crear_lead_demo(self, lead: Lead, celular: str, escuela: str | None = None) -> Lead: ...
    def guardar_cobro(self, lead_id: str, cobro: dict[str, Any]) -> None: ...
    def aplicar_pago(self, webhook_id: str, pago: dict[str, Any]) -> dict[str, Any]: ...


def _normalizar(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not "\u0300" <= c <= "\u036f").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _uri(s: str) -> str:
    """`encodeURIComponent`."""
    return quote(s, safe="!~*'()")


def resolver_programa(entrada: str | None = None) -> dict[str, Any]:
    q = _normalizar(entrada or "")
    if not q:
        return PROGRAMAS_OFERTA[1]  # 1° primaria por defecto
    return (next((p for p in PROGRAMAS_OFERTA if _normalizar(p["id"]) == q or _normalizar(p["grado"]) == q), None)
            or next((p for p in PROGRAMAS_OFERTA if q in _normalizar(p["grado"]) or _normalizar(p["id"]) in q), None)
            or PROGRAMAS_OFERTA[1])


def cuota_programa_segun_modo(env: Mapping[str, Any], programa: dict[str, Any]) -> dict[str, Any]:
    if env.get("PAGOS_PROVEEDOR") == "pey" and env.get("PEY_MONTO_PRUEBA_MXN"):
        base = cuota_segun_modo(env)
        return {"grado": programa["grado"], "montoMXN": base["montoMXN"], "concepto": base["concepto"]}
    return {"grado": programa["grado"], "montoMXN": programa["inscripcionCatalogoMXN"], "concepto": programa["conceptoCodi"]}


def validar_escuela_agente(entrada: Any = None) -> str:
    if entrada is None or entrada == "":
        return ESCUELA_AGENTE_DEFAULT
    e = texto_js(entrada).strip()
    if not ESCUELA_RE.fullmatch(e):
        raise ValueError("escuela inválida (usa demo- seguido de 8 a 24 caracteres alfanuméricos)")
    return e


def desglosar_token_pago(token_crudo: str, escuela_fallback: str | None = ESCUELA_AGENTE_DEFAULT) -> dict[str, str]:
    """Extrae `{escuela, busqueda}` de un `payment_token` (`demo-agente01.lead-...` o id directo)."""
    limpio = token_crudo.strip()
    punto = limpio.find(".")
    if punto > 0:
        prefijo, resto = limpio[:punto], limpio[punto + 1:]
        if ESCUELA_RE.fullmatch(prefijo) and resto:
            return {"escuela": prefijo, "busqueda": resto}
    return {"escuela": validar_escuela_agente(escuela_fallback), "busqueda": limpio}


def extraer_token_de_solicitud(enc: Mapping[str, str], body: dict[str, Any], consulta: Mapping[str, str]) -> str | None:
    """Encabezado (X-Payment-Token, X-Payment o Bearer), campo del cuerpo o query. `enc` en minúsculas."""
    h = enc.get("x-payment-token")
    if h is None:
        h = enc.get("x-payment")
    if h is None and (enc.get("authorization") or "").startswith("Bearer "):
        h = enc["authorization"][7:].strip()
    if h and h.strip():
        return h.strip()
    for campo in ("payment_token", "transaction_token", "token", "transaccionId", "codi_qr_id", "lead_id", "leadId"):
        v = body.get(campo)
        if isinstance(v, str) and v.strip():
            return v.strip()
    q = consulta.get("payment_token")
    if q is None:
        q = consulta.get("token")
    return q.strip() if q and q.strip() else None


def construir_oferta_agente(env: Mapping[str, Any], origen: str, leads: list[Lead] | None = None,
                            escuela: str = ESCUELA_AGENTE_DEFAULT) -> dict[str, Any]:
    base_leads = leads or leads_de_ejemplo()
    beneficiario = beneficiario_segun_modo(env)
    programas = []
    for p in PROGRAMAS_OFERTA:
        cuota = cuota_programa_segun_modo(env, p)
        inscritos = sum(1 for l in base_leads if l.get("etapa") == "pagado" and _normalizar(l["grado"]) == _normalizar(p["grado"]))
        programas.append({
            "id": p["id"], "grado": p["grado"], "nivel": p["nivel"],
            "inscripcion_mxn": cuota["montoMXN"],
            "inscripcion_catalogo_mxn": p["inscripcionCatalogoMXN"],
            "colegiatura_mensual_mxn": p["colegiaturaMensualMXN"],
            "colegiaturas_por_ciclo": p["colegiaturasPorCiclo"],
            "currency": "MXN", "rail": "CoDi", "commission_pct": 0,
            "cupo_total": p["cupoTotal"],
            "inscritos_pagados": inscritos,
            "lugares_disponibles": max(0, p["cupoTotal"] - inscritos),
            "concepto_codi": cuota["concepto"],
        })

    return {
        "schema": "inscrito.agent-offer.v1",
        "proyecto": "Inscrito",
        "descripcion": "Oferta pública legible por agentes de IA para consultar programas, colegiaturas y lugares "
                       "disponibles, y apartar la inscripción en pesos mexicanos (MXN) vía CoDi sin comisión mediante "
                       "HTTP 402 Payment Required.",
        "escuela": {"id": escuela, "nombre": ESCUELA_DEMO["nombre"], "razon_social_beneficiario": beneficiario,
                    "ciclo": ESCUELA_DEMO["ciclo"], "pais": "MX", "moneda": "MXN"},
        "pago": {
            "protocol": "x402-codi-mxn",
            "http_status_sin_pago": 402,
            "rail": "CoDi",
            "red": "SPEI · Banco de México",
            "provider": env.get("PAGOS_PROVEEDOR"),
            "currency": "MXN",
            "commission_pct": 0,
            "commission_mxn": 0,
            "requiere_aprobacion_humana": True,
            "aprobacion_humana": "El padre, madre o tutor autoriza el Mensaje de Cobro con Face ID / huella en la app "
                                 "de su banco (Aceptar, Rechazar o Posponer). El dinero va directo a la CLABE del colegio.",
        },
        "programas": programas,
        "lugares_disponibles_total": sum(p["lugares_disponibles"] for p in programas),
        "endpoints": {
            "oferta_json": f"{origen}/agente/oferta.json",
            "llms_txt": f"{origen}/llms.txt",
            "apartar": f"{origen}/api/agente/apartar",
            "inscripcion_alias": f"{origen}/api/inscripcion",
            "poll_apartado": f"{origen}/api/agente/apartar/{{payment_token}}",
            "datos_fiscales": f"{origen}/api/facturas/datos-fiscales",
            "factura": f"{origen}/api/facturas/{{factura_id}}?escuela={{escuela}}",
        },
        "facturacion": {
            "automatica": True,
            "cfdi": "4.0",
            "tipo_comprobante": "I (ingreso)",
            "cuando": "En cuanto la conciliación confirma el pago CoDi; nadie la pide ni la captura. Llega a la "
                      "familia por WhatsApp con PDF y XML.",
            "forma_pago": "03 (transferencia electrónica; CoDi viaja por SPEI)",
            "metodo_pago": "PUE",
            "moneda": "MXN",
            "iva": "exento (servicios de enseñanza con validez oficial, Ley del IVA art. 15 fracc. IV)",
            "sin_datos_fiscales": "público en general: RFC XAXX010101000, uso S01, régimen 616",
            "a_nombre_de_la_familia": {
                "endpoint": f"{origen}/api/facturas/datos-fiscales",
                "metodo": "POST",
                "campos": ["escuela", "leadId", "rfc", "nombre", "codigoPostal", "regimenFiscal", "usoCfdi"],
                "plazo": "dentro del mes de emisión; se sustituye la de público en general (relación 04, cancelación motivo 01)",
            },
            "complemento_iedu": "opcional (nombre del alumno, CURP, nivel y clave de validez oficial); no se guarda",
            "proveedor": env.get("FACTURACION_PROVEEDOR") or "mock",
        },
        "flujo_402_codi": [
            {
                "paso": 1,
                "accion": "POST /api/agente/apartar (o POST /api/inscripcion) con { familia, grado, celular }",
                "respuesta": "HTTP 402 Payment Required con amount_mxn, currency: 'MXN', rail: 'CoDi', commission_pct: 0, "
                             "codi_qr_id, approval_url, push_status, poll_url y payment_token.",
            },
            {
                "paso": 2,
                "accion": "La familia aprueba el cobro CoDi con Face ID / huella en la app de su banco (sin comisión).",
                "respuesta": "Pey notifica a POST /webhooks/codi (Standard Webhooks HMAC-SHA256) y el tablero concilia "
                             "monto + referencia.",
            },
            {
                "paso": 3,
                "accion": "El agente consulta poll_url (GET /api/agente/apartar/{payment_token}) o repite POST "
                          "/api/agente/apartar con X-Payment-Token: <payment_token>.",
                "respuesta": "HTTP 200 OK con status: 'inscrito' y etapa: 'Inscrito · Pagado'.",
            },
        ],
    }


def construir_llms_txt(env: Mapping[str, Any], origen: str, leads: list[Lead] | None = None) -> str:
    oferta = construir_oferta_agente(env, origen, leads)
    filas = "\n".join(
        f"- **{p['grado']}** (`{p['id']}`, {p['nivel']}): inscripción **{pesos(p['inscripcion_mxn'])} MXN** "
        f"(catálogo {pesos(p['inscripcion_catalogo_mxn'])} MXN) · colegiatura mensual **{pesos(p['colegiatura_mensual_mxn'])} MXN** "
        f"({p['colegiaturas_por_ciclo']} meses) · **{p['lugares_disponibles']} lugares disponibles** (de {p['cupo_total']}) · "
        "comisión **0%**."
        for p in oferta["programas"]
    )
    e = oferta["escuela"]
    return "\n".join([
        f"# Inscrito — {ESCUELA_DEMO['nombre']} (Ciclo {ESCUELA_DEMO['ciclo']})",
        "",
        "> Admisiones escolares e inscripción inmediata pagada en pesos mexicanos (MXN) sobre **CoDi® (SPEI · Banco "
        "de México)** con **0% de comisión**, lista para agentes de IA (ChatGPT, Claude, etc.) mediante el flujo "
        "**HTTP 402 Payment Required**.",
        "",
        "## Recursos legibles por agentes",
        f"- Oferta estructurada (JSON): {origen}/agente/oferta.json",
        f"- Guía para LLMs (este archivo): {origen}/llms.txt",
        f"- Endpoint para apartar e inscribir (POST): {origen}/api/agente/apartar",
        f"- Alias de inscripción (POST): {origen}/api/inscripcion",
        f"- Verificación de pago / polling (GET): {origen}/api/agente/apartar/{{payment_token}}",
        "",
        "## Escuela y beneficiario CoDi",
        f"- **Escuela:** {e['nombre']}",
        f"- **Beneficiario en la app bancaria:** {e['razon_social_beneficiario']}",
        f"- **Ciclo escolar:** {e['ciclo']}",
        f"- **Riel de pago:** CoDi (SPEI 24x7, Banco de México) vía {oferta['pago']['provider']}",
        "- **Moneda y comisión:** MXN · 0% de comisión ($0.00 MXN)",
        f"- **Lugares disponibles totales:** {oferta['lugares_disponibles_total']}",
        "",
        "## Programas, colegiaturas y lugares disponibles",
        filas,
        "",
        "## Cómo apartar y pagar un lugar desde un agente de IA (Flujo HTTP 402 CoDi)",
        "",
        "### Paso 1: Solicitar el apartado sin transacción pagada (`HTTP 402 Payment Required`)",
        f"Envía `POST {origen}/api/agente/apartar` (o `POST {origen}/api/inscripcion`) con JSON:",
        "```json",
        "{",
        '  "familia": "Familia Gómez",',
        '  "grado": "1-primaria",',
        '  "celular": "0000000042",',
        '  "medio": "qr"',
        "}",
        "```",
        "El servidor crea el lead en el tablero de admisiones, genera un Mensaje de Cobro CoDi y responde "
        "**`HTTP 402 Payment Required`** con:",
        '- `amount_mxn`, `currency: "MXN"`, `rail: "CoDi"`, `commission_pct: 0`',
        "- `codi_qr_id`, `qr_string`, `push_status`, `referencia`, `beneficiario`",
        "- `payment_token` (token de la solicitud)",
        "- `approval_url` (pantalla donde el padre/tutor ve el cobro) y `poll_url` (`GET /api/agente/apartar/{payment_token}`)",
        "",
        "### Paso 2: Autorización humana con Face ID / huella en la app bancaria",
        "El agente muestra a la familia el monto, beneficiario, referencia y QR (o avisa que llegó la notificación push "
        "CoDi a su banco). El padre o tutor autoriza con Face ID o huella en su app bancaria. El pago viaja por SPEI sin "
        "comisión directo a la CLABE del colegio.",
        "",
        "### Paso 3: Confirmar la inscripción (`HTTP 200 OK`)",
        f"Una vez autorizado el cobro, el agente consulta `GET {origen}/api/agente/apartar/{{payment_token}}` o repite "
        f"`POST {origen}/api/agente/apartar` enviando el encabezado `X-Payment-Token: {{payment_token}}` (o "
        '`"payment_token"` en el cuerpo JSON).',
        'El servidor responde **`HTTP 200 OK`** con `status: "inscrito"` y `etapa: "Inscrito · Pagado"`.',
        "",
        "## Factura (CFDI 4.0): llega sola",
        "En cuanto se concilia el pago, el agente facturador timbra la factura de ingreso (forma de pago 03, método PUE, "
        "MXN, IVA exento por ser servicios educativos) y se la manda a la familia por WhatsApp con PDF y XML. No hay que "
        "pedirla.",
        "- Sin datos fiscales sale a **público en general** (RFC `XAXX010101000`, uso `S01`, régimen `616`).",
        f"- Para tenerla a nombre de la familia dentro del mes: `POST {origen}/api/facturas/datos-fiscales` con "
        "`{ escuela, leadId, rfc, nombre, codigoPostal, regimenFiscal, usoCfdi }`. Se timbra la nueva y se cancela la "
        "anterior (sustitución).",
        f"- Consultar: `GET {origen}/api/facturas/{{factura_id}}?escuela={{escuela}}` (también `/pdf` y `/xml`).",
        "",
    ])


def _error(status: int, mensaje: str) -> dict[str, Any]:
    return respuesta({"error": mensaje}, status)


def armar_respuesta_402(env: Mapping[str, Any], origen: str, escuela: str, lead: Lead, cobro: dict[str, Any],
                        push_status: str) -> dict[str, Any]:
    beneficiario = beneficiario_segun_modo(env)
    token = f"{escuela}.{lead['id']}"
    payload: dict[str, Any] = {
        "status": "payment_required",
        "http_status": 402,
        "protocol": "x402-codi-mxn",
        "amount_mxn": cobro["montoMXN"],
        "currency": "MXN",
        "rail": "CoDi",
        "commission_pct": 0,
        "commission_mxn": 0,
        "provider": env.get("PAGOS_PROVEEDOR"),
        "beneficiario": beneficiario,
        "concepto": cobro["concepto"],
        "referencia": cobro["referencia"],
        "expira_en": cobro["expiraEn"],
        "payment_token": token,
        "transaction_token": token,
        "lead_id": lead["id"],
        "escuela": escuela,
        "familia": lead["familia"],
        "grado": lead["grado"],
        "medio": cobro["medio"],
        "codi_qr_id": cobro["id"],
        "codi_transaction_id": cobro["id"] if cobro["medio"] == "push" else None,
        "folio_codi": cobro["folioCodi"] if cobro.get("folioCodi") is not None else cobro["id"],
        "qr_string": cobro.get("qrString"),
    }
    if cobro.get("qrString"):
        payload["qr_svg"] = qr_svg(cobro["qrString"])
    payload.update({
        "push_status": push_status,
        "approval_url": f"{origen}/?escuela={_uri(escuela)}&lead={_uri(lead['id'])}",
        "poll_url": f"{origen}/api/agente/apartar/{_uri(token)}",
        "retry_url": f"{origen}/api/agente/apartar",
    })
    if env.get("PAGOS_PROVEEDOR") == "mock":
        payload["demo_accept_url"] = f"{origen}/api/demo/aceptar"
    payload.update({
        "mensaje_familia": mensaje_antes_del_cobro(cobro, beneficiario, origen=origen),
        "aviso_privacidad": AVISO_PRIVACIDAD,
        "instrucciones_agente": "Pago requerido en MXN por CoDi (0% comisión). Muestra a la familia el beneficiario, "
                                "monto y referencia (o el QR / approval_url) para que apruebe con Face ID / huella en la "
                                "app de su banco. Luego consulta poll_url o repite este POST con X-Payment-Token para "
                                "recibir 200 OK «Inscrito».",
    })
    autenticar = (f'x402-codi realm="Inscrito", rail="CoDi", currency="MXN", '
                  f'amount="{numero_texto(cobro["montoMXN"])}", token="{token}"')
    return respuesta(payload, 402, JSON, {"WWW-Authenticate": autenticar})


def armar_respuesta_200_inscrito(env: Mapping[str, Any], escuela: str, lead: Lead) -> dict[str, Any]:
    beneficiario = beneficiario_segun_modo(env)
    token = f"{escuela}.{lead['id']}"
    pago, cobro = lead.get("pago") or {}, lead.get("cobro") or {}

    def de(*valores: Any) -> Any:
        return next((v for v in valores if v is not None), None)

    return respuesta({
        "status": "inscrito",
        "http_status": 200,
        "etapa": "Inscrito · Pagado",
        "mensaje": f"Inscripción confirmada y conciliada por CoDi sin comisión para {lead['familia']} ({lead['grado']}, "
                   f"ciclo {ESCUELA_DEMO['ciclo']}).",
        "payment_token": token,
        "transaction_token": de(pago.get("transaccionId"), token),
        "escuela": {"id": escuela, "nombre": ESCUELA_DEMO["nombre"], "razon_social_beneficiario": beneficiario,
                    "ciclo": ESCUELA_DEMO["ciclo"]},
        "inscripcion": {"lead_id": lead["id"], "familia": lead["familia"], "grado": lead["grado"],
                        "ciclo": ESCUELA_DEMO["ciclo"], "etapa": lead["etapa"], "etapa_nombre": "Inscrito · Pagado"},
        "pago": {
            "rail": "CoDi",
            "currency": "MXN",
            "amount_mxn": de(pago.get("montoMXN"), cobro.get("montoMXN"), 0),
            "commission_pct": 0,
            "commission_mxn": 0,
            "provider": env.get("PAGOS_PROVEEDOR"),
            "medio": de(pago.get("medio"), cobro.get("medio"), "qr"),
            "transaction_id": de(pago.get("transaccionId"), cobro.get("id"), ""),
            "folio_codi": de(pago.get("folioCodi"), cobro.get("folioCodi"), cobro.get("id"), ""),
            "referencia": de(cobro.get("referencia"), ""),
            "clave_rastreo": pago.get("claveRastreo"),
            "clabe_ordenante": pago.get("clabeOrdenante"),
            "pagado_en": de(pago.get("pagadoEn"), 0),
            "conciliado_en": de(pago.get("conciliadoEn"), 0),
        },
    })


def _buscar_y_verificar(busqueda: str, escuela: str, almacen: AlmacenAgente, pagos: Any,
                        ahora_ms: Callable[[], int]) -> Lead | None:
    datos = almacen.lead(busqueda)
    encontrado = datos.get("lead") or next(
        (l for l in datos["leads"]
         if l["id"] == busqueda or (l.get("cobro") or {}).get("id") == busqueda
         or (l.get("cobro") or {}).get("folioCodi") == busqueda
         or (l.get("pago") or {}).get("transaccionId") == busqueda or (l.get("pago") or {}).get("folioCodi") == busqueda),
        None)
    if not encontrado:
        return None
    # Si aún no figura como pagado pero tiene un cobro activo, se consulta al proveedor (útil si el webhook tardó).
    c = encontrado.get("cobro")
    if encontrado["etapa"] != "pagado" and c:
        try:
            est = pagos.estado_cobro({"medio": c["medio"], "id": c["id"]})
            if est["estado"] == "PAGADO":
                tx = est.get("transaccionId") or c["id"]
                pago = {
                    "medio": c["medio"], "transaccionId": tx,
                    **({"cobroId": c["id"]} if c["medio"] == "qr" else {}),
                    # Monto y referencia salen del proveedor. Sin monto, NaN manda el pago a revisión (igual que
                    # vencimiento.py): nunca se copia el monto del cobro local.
                    "montoMXN": est["montoMXN"] if est.get("montoMXN") is not None else math.nan,
                    "referencia": est.get("referencia") or c["referencia"], "concepto": c["concepto"],
                    "pagadoEn": est["pagadoEn"] if est.get("pagadoEn") is not None else ahora_ms() // 1000,
                    **({"claveRastreo": est["claveRastreo"]} if est.get("claveRastreo") is not None else {}),
                    "metadatos": {"escuelaId": escuela, "leadId": encontrado["id"]},
                }
                actualizado = almacen.aplicar_pago(f"poll_{tx}", pago).get("lead")
                if actualizado:
                    encontrado = actualizado
        except Exception:  # noqa: BLE001, S110 — si falla la consulta en línea, vale el estado del tablero
            pass
    return encontrado


def _emitir_cobro(env: Mapping[str, Any], pagos: Any, almacen: AlmacenAgente, escuela: str, lead: Lead, celular: str,
                  medio: str, monto_mxn: float, concepto: str, leads_existentes: list[Lead],
                  ahora_ms: Callable[[], int], datos_privados: list[str] | None = None) -> tuple[dict[str, Any], str]:
    solicitud = {"montoMXN": monto_mxn, "concepto": concepto, "referencia": nueva_referencia(leads_existentes),
                 "vigenciaSegundos": VIGENCIA_SEGUNDOS,
                 "metadatos": {"escuelaId": escuela, "leadId": lead["id"], "origen": "agente_402"}}
    validar_politica_cobro(solicitud, monto_mxn, datos_privados)
    ahora = ahora_ms()
    if medio == "push":
        destino = celular_destino(env, celular)
        if destino:
            c = pagos.crear_cobro_push(destino, solicitud)
            cobro, estado = {**c, "medio": "push", "id": c["transaccionId"], "creadoEn": ahora, "estado": "vigente"}, "sent"
        else:
            # En modo pey sin PEY_CELULAR_PRUEBA, se respalda con un QR real para no bloquear al agente.
            c = pagos.crear_cobro_qr(solicitud)
            cobro, estado = {**c, "medio": "qr", "creadoEn": ahora, "estado": "vigente"}, "fallback_qr"
    else:
        c = pagos.crear_cobro_qr(solicitud)
        cobro = {**c, "medio": "qr", "creadoEn": ahora, "estado": "vigente"}
        estado = "qr_only_test_mode" if env.get("PAGOS_PROVEEDOR") == "pey" and not celular_destino(env, celular) else "qr_ready"
    almacen.guardar_cobro(lead["id"], cobro)
    return cobro, estado


def _ms() -> int:
    return int(time.time() * 1000)


def consultar_apartado_agente(token_crudo: str, env: Mapping[str, Any], origen: str,
                              obtener_almacen: Callable[[str], AlmacenAgente], pagos: Any,
                              escuela_fallback: str | None = None, ahora_ms: Callable[[], int] = _ms) -> dict[str, Any]:
    """`GET /api/agente/apartar/{token}` (o `?payment_token=…`)."""
    try:
        d = desglosar_token_pago(token_crudo, escuela_fallback)
    except ValueError as e:
        return _error(400, str(e))
    lead = _buscar_y_verificar(d["busqueda"], d["escuela"], obtener_almacen(d["escuela"]), pagos, ahora_ms)
    if not lead:
        return _error(404, "apartado o payment_token no encontrado")
    if lead["etapa"] == "pagado":
        return armar_respuesta_200_inscrito(env, d["escuela"], lead)
    if lead.get("cobro"):
        return armar_respuesta_402(env, origen, d["escuela"], lead, lead["cobro"],
                                   "sent" if lead["cobro"]["medio"] == "push" else "qr_ready")
    return _error(409, "el apartado no tiene un cobro activo")


def procesar_apartado_agente(enc: Mapping[str, str], body: dict[str, Any], consulta: Mapping[str, str], origen: str,
                             env: Mapping[str, Any], obtener_almacen: Callable[[str], AlmacenAgente], pagos: Any,
                             ahora_ms: Callable[[], int] = _ms) -> dict[str, Any]:
    """`POST /api/agente/apartar` y `POST /api/inscripcion`.
    Sin token pagado → crea lead + cobro CoDi y devuelve 402. Con token ya pagado → 200 «Inscrito · Pagado»."""
    medio = "push" if body.get("medio") == "push" else "qr"
    token_crudo = extraer_token_de_solicitud(enc, body, consulta)

    if token_crudo:
        try:
            d = desglosar_token_pago(token_crudo, body["escuela"] if isinstance(body.get("escuela"), str) else ESCUELA_AGENTE_DEFAULT)
        except ValueError as e:
            return _error(400, str(e))
        escuela = d["escuela"]
        almacen = obtener_almacen(escuela)
        lead = _buscar_y_verificar(d["busqueda"], escuela, almacen, pagos, ahora_ms)
        if not lead:
            return _error(404, "apartado o payment_token no encontrado")
        if lead["etapa"] == "pagado":
            return armar_respuesta_200_inscrito(env, escuela, lead)
        if lead.get("cobro") and esta_vigente(lead["cobro"]):
            return armar_respuesta_402(env, origen, escuela, lead, lead["cobro"],
                                       "sent" if lead["cobro"]["medio"] == "push" else "qr_ready")
        # Si el cobro anterior ya venció, se emite uno nuevo con referencia nueva (nunca se reutiliza).
        cuota = cuota_programa_segun_modo(env, resolver_programa(lead["grado"]))
        datos = almacen.lead(lead["id"])
        cobro, estado = _emitir_cobro(env, pagos, almacen, escuela, lead, datos.get("celular") or CELULAR_DEMO, medio,
                                      cuota["montoMXN"], cuota["concepto"], datos["leads"], ahora_ms)
        return armar_respuesta_402(env, origen, escuela, {**lead, "cobro": cobro}, cobro, estado)

    try:
        escuela = validar_escuela_agente(body.get("escuela"))
    except ValueError as e:
        return _error(400, str(e))

    defecto = "Familia Agente IA (demo)"
    familia = texto_js(body.get("familia") if body.get("familia") is not None else defecto).strip()[:80] or defecto
    cel = body.get("celular")
    celular = CELULAR_DEMO if cel is None or cel == "" else re.sub(r"\D", "", texto_js(cel))
    try:
        validar_celular(celular)
    except ValueError as e:
        return _error(422, str(e))

    grado = body.get("grado") if body.get("grado") is not None else body.get("programa")
    cuota = cuota_programa_segun_modo(env, resolver_programa(texto_js(grado)))
    almacen = obtener_almacen(escuela)
    nuevo = {"id": "lead-ag-" + str(uuid.uuid4())[:8], "familia": familia, "grado": cuota["grado"],
             "canal": "WhatsApp", "etapa": "informes", "demo": True}
    almacen.crear_lead_demo(nuevo, celular, escuela)
    leads = almacen.lead(nuevo["id"])["leads"]
    try:
        privados = [body["nombreAlumno"]] if isinstance(body.get("nombreAlumno"), str) else []
        cobro, estado = _emitir_cobro(env, pagos, almacen, escuela, nuevo, celular, medio, cuota["montoMXN"],
                                      cuota["concepto"], leads, ahora_ms, privados)
        return armar_respuesta_402(env, origen, escuela, {**nuevo, "etapa": "cobro_enviado", "cobro": cobro}, cobro, estado)
    except Exception as e:  # noqa: BLE001 — igual que el TS: cualquier error al cobrar → 422
        return _error(422, str(e))


class AlmacenMemoria:
    """Almacén en memoria compatible con el tablero, para las pruebas del flujo de agentes."""

    def __init__(self, leads: list[Lead] | None = None, ahora_ms: Callable[[], int] = _ms):
        self._leads = copy.deepcopy(leads if leads is not None else leads_de_ejemplo())
        self._celulares: dict[str, str] = {}
        self._webhooks: set[str] = set()
        self._ahora_ms = ahora_ms

    def estado(self) -> dict[str, Any]:
        return {"leads": copy.deepcopy(self._leads)}

    def lead(self, lead_id: str) -> dict[str, Any]:
        return {"lead": copy.deepcopy(next((l for l in self._leads if l["id"] == lead_id), None)),
                "celular": self._celulares.get(lead_id), "leads": copy.deepcopy(self._leads)}

    def crear_lead_demo(self, lead: Lead, celular: str, escuela: str | None = None) -> Lead:
        self._leads = [copy.deepcopy(lead), *(l for l in self._leads if l["id"] != lead["id"])]
        self._celulares[lead["id"]] = celular
        return copy.deepcopy(lead)

    def guardar_cobro(self, lead_id: str, cobro: dict[str, Any]) -> None:
        def poner(l: Lead) -> Lead:
            if l["id"] != lead_id:
                return l
            n = {**l, "etapa": "cobro_enviado", "cobro": {**copy.deepcopy(cobro), "estado": "vigente"}}
            if l.get("cobro"):
                n["cobrosAnteriores"] = [*(l.get("cobrosAnteriores") or []), {**l["cobro"], "estado": "sustituido"}]
            return n

        self._leads = [poner(l) for l in self._leads]

    def aplicar_pago(self, webhook_id: str, pago: dict[str, Any]) -> dict[str, Any]:
        if webhook_id in self._webhooks:
            dup = next((l for l in self._leads if (l.get("pago") or {}).get("transaccionId") == pago["transaccionId"]), None)
            return {"resultado": {"tipo": "duplicado", "leadId": dup["id"] if dup else ""}, "lead": dup}
        r = conciliar(self._leads, pago, self._ahora_ms())
        self._leads = r["leads"]
        if r["resultado"]["tipo"] != "sin_cobro":  # como el tablero: sin cobro, el reintento vuelve a conciliar
            self._webhooks.add(webhook_id)
        lead_id = r["resultado"].get("leadId")
        return {"resultado": r["resultado"], "lead": copy.deepcopy(next((l for l in self._leads if l["id"] == lead_id), None))}
