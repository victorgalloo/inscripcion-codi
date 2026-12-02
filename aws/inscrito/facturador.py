"""Agente facturador. Port de `src/facturador.ts`.

Cadena: adopción (activacion.py) → cobranza (cobranza.py) → conciliación (conciliacion.py) → FACTURA. En
cuanto la conciliación marca un cobro como pagado, este agente arma y timbra solo el CFDI 4.0 de ingreso de
esa inscripción y se lo entrega a la familia por WhatsApp. Nadie la pide ni la captura.

  - Un pago = una factura: la llave es el id de la transacción CoDi. Si el webhook llega dos veces, o el
    colegio la pide a mano, no se timbra de nuevo.
  - Sin datos fiscales → público en general, y el mensaje ofrece cambiarla a nombre de la familia dentro del
    mes. Con los datos: se timbra la nueva relacionada (tipo 04) y se cancela la anterior con motivo 01 y el
    folio de la nueva (orden que pide el SAT).
  - Si el proveedor falla: reintento con espera creciente; al tercer fallo, aviso al colegio. El cobro NUNCA
    se revierte por un fallo de factura.

Agnóstico de proveedor: solo habla con la interfaz `Facturacion`. El almacenamiento entra por un repo
(`leads()`, `guardar_registro()`, `anotar()`): el tablero sobre DynamoDB en producción, memoria en las pruebas.
"""

from __future__ import annotations

import calendar
import copy
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from .cobranza import OFFSET_CDMX_SEG
from .conciliacion import Lead
from .facturacion.tipos import (
    CLAVE_PROD_SERV_SIN_CONFIGURAR,
    CLAVE_UNIDAD_SERVICIO,
    FORMA_PAGO_TRANSFERENCIA,
    NOMBRE_PUBLICO_EN_GENERAL,
    REGIMEN_PUBLICO_EN_GENERAL,
    RFC_PUBLICO_EN_GENERAL,
    USO_PUBLICO_EN_GENERAL,
    Factura,
    Facturacion,
    RegistroFactura,
    SolicitudFactura,
    centavos,
    validar_cancelacion,
    validar_datos_fiscales,
)
from .mensajes import aviso_factura_al_colegio, mensaje_factura_lista, mensaje_factura_sustituida

MAX_INTENTOS = 3
# Espera antes del 2.º y del 3.er intento: creciente.
ESPERAS_MS = (1000, 3000)


def _esperar(ms: int) -> None:
    time.sleep(ms / 1000)


def nivel_de_grado(grado: str) -> str | None:
    """Nivel educativo a partir del grado del lead («1° primaria», «Kínder 2», …)."""
    g = "".join(c for c in unicodedata.normalize("NFD", grado) if not "\u0300" <= c <= "\u036f").lower()
    if re.search(r"kinder|preescolar|maternal", g):
        return "Preescolar"
    if "primaria" in g:
        return "Primaria"
    if "secundaria" in g:
        return "Secundaria"
    if re.search(r"prepa|bachillerato", g):
        return "Bachillerato o su equivalente"
    return None


def pago_de_lead(lead: Lead, escuela_id: str) -> dict[str, Any] | None:
    """Lo que hace falta de un pago conciliado para facturarlo."""
    if lead.get("etapa") != "pagado" or not lead.get("pago"):
        return None
    cobro = lead.get("cobro") or {}
    return {
        "llave": lead["pago"]["transaccionId"],
        "leadId": lead["id"],
        "escuelaId": escuela_id,
        "montoMXN": lead["pago"]["montoMXN"],
        "descripcion": cobro["concepto"] if cobro.get("concepto") is not None else f"Servicios educativos {lead['grado']}",
        "nivel": nivel_de_grado(lead["grado"]),
        "pagadoEn": lead["pago"]["pagadoEn"],
    }


def fin_del_mes_cdmx(unix: int) -> int:
    """Último segundo del mes (hora del centro) en que se emitió: plazo para pedirla a su nombre."""
    local = datetime.fromtimestamp(unix + OFFSET_CDMX_SEG, timezone.utc)
    anio, mes = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
    return calendar.timegm((anio, mes, 1, 0, 0, 0)) - OFFSET_CDMX_SEG - 1


def armar_solicitud_factura(p: dict[str, Any], config: dict[str, Any], datos_fiscales: dict[str, str] | None = None,
                            iedu: dict[str, Any] | None = None, sustituye: str | None = None,
                            llave: str | None = None) -> SolicitudFactura:
    """Arma el CFDI 4.0 de ingreso: público en general si no hay datos fiscales; IVA exento."""
    emisor = config["emisor"]
    if datos_fiscales:
        validar_datos_fiscales(datos_fiscales)
    publico = not datos_fiscales
    receptor = datos_fiscales or {
        "rfc": RFC_PUBLICO_EN_GENERAL,
        "nombre": NOMBRE_PUBLICO_EN_GENERAL,
        # Con RFC genérico, el domicilio fiscal del receptor es el lugar de expedición.
        "codigoPostal": emisor["codigoPostal"],
        "regimenFiscal": REGIMEN_PUBLICO_EN_GENERAL,
        "usoCfdi": USO_PUBLICO_EN_GENERAL,
    }
    importe = centavos(p["montoMXN"])
    if not importe > 0:
        raise ValueError("El importe a facturar debe ser mayor que 0")
    clave = (p.get("nivel") and config["claves"].get(p["nivel"])) or CLAVE_PROD_SERV_SIN_CONFIGURAR
    local = datetime.fromtimestamp(p["pagadoEn"] + OFFSET_CDMX_SEG, timezone.utc)
    concepto: dict[str, Any] = {
        "claveProdServ": clave,
        "claveUnidad": CLAVE_UNIDAD_SERVICIO,
        "cantidad": 1,
        "descripcion": p["descripcion"],
        "valorUnitario": importe,
        "importe": importe,
        "objetoImp": "02",
        # Ley del IVA, art. 15, fracc. IV: enseñanza con validez oficial, exenta.
        "traslado": {"impuesto": "002", "tipoFactor": "Exento", "base": importe},
    }
    if iedu:
        concepto["iedu"] = iedu
    s: SolicitudFactura = {
        "llave": llave or p["llave"],
        "tipoComprobante": "I",
        "exportacion": "01",
        "moneda": "MXN",
        "formaPago": FORMA_PAGO_TRANSFERENCIA,
        "metodoPago": "PUE",
        "lugarExpedicion": emisor["codigoPostal"],
        "fechaPago": p["pagadoEn"],
        "emisor": emisor,
        "receptor": receptor,
        "publicoEnGeneral": publico,
    }
    if publico:
        s["informacionGlobal"] = {"periodicidad": "01", "meses": f"{local.month:02d}", "anio": local.year}
    s.update(conceptos=[concepto], subtotal=importe, total=importe)  # exento: no se suma IVA
    if sustituye:
        s["cfdiRelacionados"] = {"tipoRelacion": "04", "uuids": [sustituye]}
    s["metadatos"] = {"escuelaId": p["escuelaId"], "leadId": p["leadId"], "pago": p["llave"]}
    return s


def decidir_facturacion(lead: Lead | None) -> str:
    """¿Hay que timbrar? Un pago = una factura (llave = transacción). facturar | ya_facturada | no_pagado | en_error"""
    if not lead or lead.get("etapa") != "pagado" or not lead.get("pago"):
        return "no_pagado"
    r = lead.get("factura")
    if not r or r.get("llave") != lead["pago"]["transaccionId"]:
        return "facturar"
    return "en_error" if r["estado"] in ("error", "rechazada") else "ya_facturada"


def timbrar_con_reintentos(facturacion: Facturacion, s: SolicitudFactura,
                           esperar: Callable[[int], None] | None = None) -> dict[str, Any]:
    """Timbra con reintentos (solo si el error es reintentable)."""
    esperar = esperar or _esperar
    intentos = 0
    while True:
        intentos += 1
        try:
            return {"ok": True, "factura": facturacion.emitir(s), "intentos": intentos}
        except Exception as e:  # noqa: BLE001 — el error del proveedor se registra, no se propaga
            if getattr(e, "reintentable", False) is not True or intentos >= MAX_INTENTOS:
                return {"ok": False, "error": str(e), "intentos": intentos}
            esperar(ESPERAS_MS[intentos - 1] if intentos - 1 < len(ESPERAS_MS) else ESPERAS_MS[-1])


# ───────────────────────── el agente sobre un almacén ─────────────────────────

class RepoFacturas(Protocol):
    def leads(self) -> list[Lead]: ...
    def guardar_registro(self, lead_id: str, registro: RegistroFactura) -> None: ...
    def anotar(self, texto: str, ok: bool) -> None: ...


@dataclass
class ContextoFacturador:
    repo: RepoFacturas
    facturacion: Facturacion
    config: dict[str, Any]
    escuela_id: str
    esperar: Callable[[int], None] | None = None
    ahora: Callable[[], int] | None = None  # unix s


def _datos_mensaje(f: Factura) -> dict[str, Any]:
    conceptos = f.get("conceptos") or []
    return {"descripcion": conceptos[0]["descripcion"] if conceptos else "servicios educativos", "total": f["total"],
            "uuid": f.get("uuid"), "publicoEnGeneral": f["publicoEnGeneral"], "receptor": f["receptor"]["nombre"]}


def _buscar(ctx: ContextoFacturador, lead_id: str) -> Lead | None:
    return next((l for l in ctx.repo.leads() if l["id"] == lead_id), None)


def facturar_lead(ctx: ContextoFacturador, lead_id: str, datos_fiscales: dict[str, str] | None = None,
                  iedu: dict[str, Any] | None = None, reintentar: bool = False) -> dict[str, Any]:
    """Factura el pago conciliado de un lead. Lo llama el tablero al conciliar (webhook CoDi, «aceptar» de la
    demo, consulta al vencer) y la ruta POST /api/facturas."""
    lead = _buscar(ctx, lead_id)
    decision = decidir_facturacion(lead)
    if decision == "no_pagado" or not lead:
        return {"tipo": "no_pagado", "leadId": lead_id}
    if decision == "ya_facturada" or (decision == "en_error" and not reintentar):
        return {"tipo": "ya_facturada", "leadId": lead_id, "registro": lead["factura"]}

    pago = pago_de_lead(lead, ctx.escuela_id)
    solicitud = armar_solicitud_factura(pago, ctx.config, datos_fiscales=datos_fiscales, iedu=iedu)
    # Marca ANTES de llamar al proveedor: un webhook repetido mientras tanto ya no timbra otra.
    ctx.repo.guardar_registro(lead_id, {"llave": pago["llave"], "estado": "timbrando", "intentos": 0})

    r = timbrar_con_reintentos(ctx.facturacion, solicitud, ctx.esperar)
    if not r["ok"]:
        registro = {"llave": pago["llave"], "estado": "error", "intentos": r["intentos"], "error": r["error"]}
        ctx.repo.guardar_registro(lead_id, registro)
        aviso = aviso_factura_al_colegio(lead["familia"], pago["montoMXN"], r["intentos"], r["error"])
        ctx.repo.anotar(f"Factura · {aviso}", False)
        return {"tipo": "escalada", "leadId": lead_id, "registro": registro, "avisoColegio": aviso}
    f = r["factura"]
    hasta = fin_del_mes_cdmx(f["emitidaEn"]) if f["publicoEnGeneral"] else None
    registro = {"llave": pago["llave"], "estado": f["estado"], "factura": f, "intentos": r["intentos"]}
    if hasta:
        registro["datosFiscalesHasta"] = hasta
    if f["estado"] == "timbrada":
        # Si quedó pendiente, el mensaje se manda cuando el proveedor avise que se timbró.
        registro["mensajeFamilia"] = mensaje_factura_lista(_datos_mensaje(f), hasta)
    ctx.repo.guardar_registro(lead_id, registro)
    quien = "público en general" if f["publicoEnGeneral"] else f["receptor"]["rfc"]
    intentos = f" · {r['intentos']} intentos" if r["intentos"] > 1 else ""
    ctx.repo.anotar(f"Factura CFDI 4.0 {f['estado']} · {quien} · {f['total']:.2f} MXN IVA exento · "
                    f"UUID {f.get('uuid') or 'pendiente'}{intentos}", f["estado"] != "rechazada")
    if f["estado"] == "rechazada":
        aviso = aviso_factura_al_colegio(lead["familia"], pago["montoMXN"], r["intentos"], f.get("motivoRechazo") or "rechazada")
        reg = {**registro, **({"error": f["motivoRechazo"]} if f.get("motivoRechazo") is not None else {})}
        return {"tipo": "escalada", "leadId": lead_id, "registro": reg, "avisoColegio": aviso}
    return {"tipo": "timbrada" if f["estado"] == "timbrada" else "pendiente", "leadId": lead_id, "registro": registro}


def sustituir_con_datos_fiscales(ctx: ContextoFacturador, lead_id: str, datos: dict[str, str],
                                 iedu: dict[str, Any] | None = None) -> dict[str, Any]:
    """La familia mandó sus datos fiscales: se timbra la nueva (relacionada, tipo 04) y se cancela la de
    público en general con motivo 01 y el folio de la nueva. Si aún no había factura, se emite a su nombre."""
    validar_datos_fiscales(datos)
    lead = _buscar(ctx, lead_id)
    decision = decidir_facturacion(lead)
    if decision == "no_pagado" or not lead:
        return {"tipo": "no_pagado", "leadId": lead_id}
    if decision in ("facturar", "en_error"):
        return facturar_lead(ctx, lead_id, datos_fiscales=datos, iedu=iedu, reintentar=True)
    previo = lead["factura"]
    anterior = previo.get("factura")
    if not anterior or previo["estado"] != "timbrada":
        return {"tipo": "sin_factura", "leadId": lead_id}
    if not anterior.get("uuid"):
        return {"tipo": "pendiente_de_timbre", "leadId": lead_id}
    ahora = ctx.ahora() if ctx.ahora else int(time.time())
    plazo = previo["datosFiscalesHasta"] if previo.get("datosFiscalesHasta") is not None else fin_del_mes_cdmx(anterior["emitidaEn"])
    if ahora > plazo:
        return {"tipo": "fuera_de_plazo", "leadId": lead_id}

    n = len(previo.get("anteriores") or []) + 1
    solicitud = armar_solicitud_factura(pago_de_lead(lead, ctx.escuela_id), ctx.config, datos_fiscales=datos, iedu=iedu,
                                        sustituye=anterior["uuid"], llave=f"{previo['llave']}-sust{n}")
    r = timbrar_con_reintentos(ctx.facturacion, solicitud, ctx.esperar)
    if not r["ok"]:
        ctx.repo.anotar(f"Factura · no se pudo timbrar la sustitución: {r['error']}", False)
        return {"tipo": "error", "leadId": lead_id, "error": r["error"]}
    nueva = r["factura"]
    if not nueva.get("uuid"):
        return {"tipo": "pendiente_de_timbre", "leadId": lead_id}

    cancelada, error = anterior, None
    try:
        cancelada = {**anterior, **ctx.facturacion.cancelar(anterior["id"], {"motivo": "01", "folioSustitucion": nueva["uuid"]})}
    except Exception as e:  # noqa: BLE001 — la nueva ya está timbrada: queda anotado que falta cancelar
        error = f"Falta cancelar {anterior['uuid']} con motivo 01: {e}"
    mensaje = mensaje_factura_sustituida(_datos_mensaje(nueva))
    registro = {"llave": previo["llave"], "estado": nueva["estado"], "factura": nueva,
                "anteriores": [*(previo.get("anteriores") or []), cancelada], "intentos": r["intentos"],
                "mensajeFamilia": mensaje}
    if error:
        registro["error"] = error
    ctx.repo.guardar_registro(lead_id, registro)
    ctx.repo.anotar(f"Factura sustituida · {nueva['receptor']['rfc']} · UUID {nueva['uuid']} (relación 04) · "
                    f"anterior {anterior['uuid']} " + ("· cancelación pendiente" if error else "cancelada con motivo 01"),
                    not error)
    return {"tipo": "sustituida", "leadId": lead_id, "registro": registro, "mensajeFamilia": mensaje}


def buscar_factura(leads: list[Lead], id_: str) -> dict[str, Any] | None:
    """Busca una factura (vigente o anterior) por id del proveedor: `{"lead", "factura"}`."""
    for lead in leads:
        r = lead.get("factura") or {}
        if (r.get("factura") or {}).get("id") == id_:
            return {"lead": lead, "factura": r["factura"]}
        f = next((a for a in (r.get("anteriores") or []) if a.get("id") == id_), None)
        if f:
            return {"lead": lead, "factura": f}
    return None


def cancelar_factura(ctx: ContextoFacturador, factura_id: str, c: dict[str, Any]) -> dict[str, Any] | None:
    """Cancelación a mano (motivo 02, 03 o 04; o 01 con el folio que la sustituye)."""
    validar_cancelacion(c)
    hallada = buscar_factura(ctx.repo.leads(), factura_id)
    if not hallada:
        return None
    r = hallada["lead"]["factura"]
    if hallada["factura"]["estado"] == "cancelada":
        return {"leadId": hallada["lead"]["id"], "factura": hallada["factura"]}
    cancelada = {**hallada["factura"], **ctx.facturacion.cancelar(factura_id, c)}
    vigente = (r.get("factura") or {}).get("id") == factura_id
    nuevo = {**r}
    if vigente:
        nuevo.update(factura=cancelada, estado=cancelada["estado"])
    elif r.get("anteriores") is not None:
        nuevo["anteriores"] = [cancelada if a.get("id") == factura_id else a for a in r["anteriores"]]
    ctx.repo.guardar_registro(hallada["lead"]["id"], nuevo)
    ctx.repo.anotar(f"Factura {cancelada.get('uuid') or factura_id} cancelada · motivo {c['motivo']}", True)
    return {"leadId": hallada["lead"]["id"], "factura": cancelada}


def aplicar_evento_factura(repo: RepoFacturas, evento: dict[str, Any]) -> dict[str, Any]:
    """Webhook del proveedor (timbrada / cancelada / rechazada) sobre la factura guardada."""
    hallada = buscar_factura(repo.leads(), evento["factura"]["id"])
    if not hallada:
        return {"tipo": "sin_factura"}
    r = hallada["lead"]["factura"]
    f = {**hallada["factura"], **evento["factura"]}
    if (r.get("factura") or {}).get("id") == f["id"]:
        recien = f["estado"] == "timbrada" and r["estado"] != "timbrada"
        hasta = fin_del_mes_cdmx(f["emitidaEn"]) if f.get("publicoEnGeneral") else None
        registro = {**r, "factura": f, "estado": f["estado"]}
        if recien and hasta:
            registro["datosFiscalesHasta"] = hasta
        if recien:
            registro["mensajeFamilia"] = mensaje_factura_lista(_datos_mensaje(f), hasta)
        if f["estado"] == "rechazada":
            registro["error"] = f.get("motivoRechazo") or "rechazada por el proveedor"
    else:
        registro = {**r}
        if r.get("anteriores") is not None:
            registro["anteriores"] = [f if a.get("id") == f["id"] else a for a in r["anteriores"]]
    repo.guardar_registro(hallada["lead"]["id"], registro)
    repo.anotar(f"Webhook {evento['tipo']} · UUID {f.get('uuid') or '—'}", evento["tipo"] != "factura.rechazada")
    return {"tipo": "actualizada", "leadId": hallada["lead"]["id"], "registro": registro}


class RepoMemoria:
    """Repo en memoria (pruebas)."""

    def __init__(self, leads: list[Lead]):
        self._leads = copy.deepcopy(leads)
        self.bitacora: list[dict[str, Any]] = []

    def actuales(self) -> list[Lead]:
        return self._leads

    def leads(self) -> list[Lead]:
        return copy.deepcopy(self._leads)

    def guardar_registro(self, lead_id: str, registro: RegistroFactura) -> None:
        self._leads = [{**l, "factura": copy.deepcopy(registro)} if l["id"] == lead_id else l for l in self._leads]

    def anotar(self, texto: str, ok: bool) -> None:
        self.bitacora.append({"texto": texto, "ok": ok})
