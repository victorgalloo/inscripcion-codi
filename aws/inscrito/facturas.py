"""Rutas propias de facturación (estables y agnósticas de proveedor). Port de `src/facturas.ts`.

  POST /api/facturas                     emitir a mano (o reintentar) la factura del pago de un lead;
                                         con datosFiscales: re-facturar a nombre de la familia
  GET  /api/facturas/{id}                la factura guardada (y su estado)
  GET  /api/facturas/{id}/pdf | /xml     archivos (el mock arma una muestra «SIMULADO»)
  POST /api/facturas/{id}/cancelar       cancelar con motivo SAT (01 exige folioSustitucion)
  POST /api/facturas/datos-fiscales      la familia entrega RFC, nombre, CP, régimen y uso → sustitución
  POST /webhooks/facturacion             el proveedor avisa timbrada / cancelada / rechazada
                                         (Standard Webhooks, HMAC-SHA256 con FACTURACION_WEBHOOK_SECRET)

Toda la lógica vive en el agente facturador (facturador.py); aquí solo se traduce HTTP. El almacén es el
tablero sobre DynamoDB (tablero.py) o uno en memoria en las pruebas (`AlmacenFacturasMemoria`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Callable, Protocol
from urllib.parse import quote, unquote

from .facturacion.tipos import NIVELES, Facturacion, datos_fiscales_de, interpretar_evento_factura, texto_js
from .facturador import (
    ContextoFacturador,
    RepoMemoria,
    aplicar_evento_factura,
    buscar_factura,
    cancelar_factura,
    facturar_lead,
    sustituir_con_datos_fiscales,
)
from .respuestas import respuesta, respuesta_binaria
from .webhooks import verificar_webhook


class AlmacenFacturas(Protocol):
    """Lo que el tablero expone para facturación."""

    def facturar(self, lead_id: str, datos_fiscales: dict[str, str] | None = None, iedu: dict[str, Any] | None = None,
                 reintentar: bool = False) -> dict[str, Any]: ...
    def sustituir_factura(self, lead_id: str, datos: dict[str, str], iedu: dict[str, Any] | None = None) -> dict[str, Any]: ...
    def cancelar_factura(self, id_: str, c: dict[str, Any]) -> dict[str, Any] | None: ...
    def factura(self, id_: str) -> dict[str, Any] | None: ...
    def evento_factura(self, webhook_id: str, evento: dict[str, Any]) -> dict[str, Any]: ...


CURP_RE = re.compile(r"[A-Z]{4}[0-9]{6}[HMX][A-Z]{5}[A-Z0-9][0-9]")


def iedu_de(v: Any) -> dict[str, Any] | None:
    """Complemento IEDU opcional. Viaja al proveedor y no se guarda."""
    if not isinstance(v, dict):
        return None
    curp = texto_js(v["CURP"] if v.get("CURP") is not None else v.get("curp")).strip().upper()
    nivel = texto_js(v.get("nivelEducativo"))
    nombre = texto_js(v.get("nombreAlumno")).strip()
    rvoe = texto_js(v["autRVOE"] if v.get("autRVOE") is not None else v.get("rvoe")).strip()
    if not nombre:
        raise ValueError("IEDU: falta el nombre del alumno")
    if not CURP_RE.fullmatch(curp):
        raise ValueError("IEDU: CURP inválida")
    if nivel not in NIVELES:
        raise ValueError("IEDU: nivel educativo inválido")
    if not rvoe:
        raise ValueError("IEDU: falta la clave de validez oficial (autRVOE)")
    r = {"version": "1.0", "nombreAlumno": nombre, "CURP": curp, "nivelEducativo": nivel, "autRVOE": rvoe}
    if v.get("rfcPago"):
        r["rfcPago"] = texto_js(v["rfcPago"]).upper()
    return r


def _uri(s: str) -> str:
    return quote(s, safe="!~*'()")


def ligas_factura(origen: str, escuela: str, id_: str) -> dict[str, str]:
    """Nuestras ligas estables (nunca las del proveedor): la Lambda sirve o reenvía el archivo."""
    q = f"?escuela={_uri(escuela)}"
    base = f"{origen}/api/facturas/{_uri(id_)}"
    return {"factura": base + q, "pdf": f"{base}/pdf{q}", "xml": f"{base}/xml{q}"}


def _respuesta_resultado(r: dict[str, Any], origen: str, escuela: str) -> dict[str, Any]:
    f = (r.get("registro") or {}).get("factura")
    cuerpo = {"resultado": r, **({"ligas": ligas_factura(origen, escuela, f["id"])} if f else {})}
    tipo = r["tipo"]
    if tipo in ("timbrada", "sustituida"):
        return respuesta(cuerpo, 201)
    if tipo == "pendiente":
        return respuesta(cuerpo, 202)
    if tipo == "ya_facturada":
        return respuesta(cuerpo, 200)
    if tipo in ("escalada", "error"):
        return respuesta(cuerpo, 502)  # el cobro sigue pagado; el colegio ya fue avisado
    if tipo == "no_pagado":
        return respuesta({"error": "el lead no tiene un pago conciliado", "resultado": r}, 409)
    if tipo == "fuera_de_plazo":
        return respuesta({"error": "el plazo para cambiar la factura (fin del mes de emisión) ya pasó", "resultado": r}, 409)
    if tipo == "pendiente_de_timbre":
        return respuesta({"error": "la factura aún no tiene folio fiscal; intenta en unos minutos", "resultado": r}, 409)
    return respuesta({"error": "sin factura que sustituir", "resultado": r}, 409)


RUTA_FACTURA = re.compile(r"/api/facturas/([^/]+)(?:/(pdf|xml|cancelar))?")


def rutas_facturas(metodo: str, ruta: str, body: dict[str, Any], escuela: str, origen: str,
                   almacen: AlmacenFacturas, facturacion: Facturacion) -> dict[str, Any] | None:
    """Atiende /api/facturas*. None = la ruta no es de facturación."""
    if ruta != "/api/facturas" and not ruta.startswith("/api/facturas/"):
        return None
    try:
        if ruta == "/api/facturas" and metodo == "POST":
            lead_id = texto_js(body.get("leadId"))
            if not lead_id:
                return respuesta({"error": "falta leadId"}, 400)
            iedu = iedu_de(body.get("iedu"))
            fiscales = datos_fiscales_de(body["datosFiscales"]) if body.get("datosFiscales") else None
            r = (almacen.sustituir_factura(lead_id, fiscales, iedu) if fiscales
                 else almacen.facturar(lead_id, iedu=iedu, reintentar=True))
            return _respuesta_resultado(r, origen, escuela)

        if ruta == "/api/facturas/datos-fiscales" and metodo == "POST":
            lead_id = texto_js(body.get("leadId"))
            if not lead_id:
                return respuesta({"error": "falta leadId"}, 400)
            r = almacen.sustituir_factura(lead_id, datos_fiscales_de(body), iedu_de(body.get("iedu")))
            return _respuesta_resultado(r, origen, escuela)

        m = RUTA_FACTURA.fullmatch(ruta)
        if not m:
            return respuesta({"error": "No encontrado"}, 404)
        id_, accion = unquote(m.group(1)), m.group(2)

        if accion == "cancelar":
            if metodo != "POST":
                return respuesta({"error": "Usa POST"}, 405)
            c = {"motivo": texto_js(body.get("motivo"))}
            if body.get("folioSustitucion"):
                c["folioSustitucion"] = texto_js(body["folioSustitucion"])
            r = almacen.cancelar_factura(id_, c)
            return respuesta(r) if r else respuesta({"error": "factura no encontrada"}, 404)

        if metodo != "GET":
            return respuesta({"error": "Usa GET"}, 405)
        hallada = almacen.factura(id_)
        if not hallada:
            return respuesta({"error": "factura no encontrada"}, 404)
        if not accion:
            return respuesta({**hallada, "ligas": ligas_factura(origen, escuela, id_)})

        a = facturacion.archivo(hallada["factura"], accion)
        nombre = f"factura-{hallada['factura'].get('uuid') or id_}.{accion}"
        enc = {"Content-Disposition": f'inline; filename="{nombre}"'}
        if isinstance(a["cuerpo"], str):
            return respuesta(a["cuerpo"], tipo=a["tipo"], encabezados=enc)
        return respuesta_binaria(a["cuerpo"], a["tipo"], enc)
    except Exception as e:  # noqa: BLE001 — igual que el TS
        # Errores del proveedor (traen status) → 502; validaciones (RFC, CP, motivo, IEDU…) → 422.
        return respuesta({"error": str(e)}, 502 if isinstance(getattr(e, "status", None), int) else 422)


def webhook_facturacion(enc: Mapping[str, str], cuerpo: str, secreto: str | None,
                        obtener_almacen: Callable[[str], AlmacenFacturas], escuela_valida: Callable[[str], bool],
                        ahora: int | None = None) -> dict[str, Any]:
    """POST /webhooks/facturacion: firma → evento canónico → tablero de la escuela."""
    if not secreto:
        return respuesta({"error": "FACTURACION_WEBHOOK_SECRET no configurado"}, 500)
    v = verificar_webhook(secreto, enc, cuerpo, ahora)
    if not v["ok"]:
        return respuesta({"error": v["motivo"]}, 401)
    try:
        evento = interpretar_evento_factura(json.loads(cuerpo))
    except ValueError as e:
        return respuesta({"error": str(e)}, 400)
    escuela = texto_js(evento["factura"]["metadatos"].get("escuelaId"))
    if not escuela_valida(escuela):
        return respuesta({"error": "metadatos.escuelaId ausente"}, 422)
    resultado = obtener_almacen(escuela).evento_factura(v["id"], evento)
    return respuesta({"ok": True, "webhookId": v["id"], "resultado": resultado})


class AlmacenFacturasMemoria:
    """Almacén en memoria con la misma lógica que el tablero (pruebas)."""

    def __init__(self, leads: list[dict[str, Any]], facturacion: Facturacion, config: dict[str, Any], escuela_id: str,
                 esperar: Callable[[int], None] | None = None, ahora: Callable[[], int] | None = None):
        self.repo = RepoMemoria(leads)
        self._ctx = ContextoFacturador(self.repo, facturacion, config, escuela_id, esperar, ahora)
        self._webhooks: set[str] = set()

    def facturar(self, lead_id, datos_fiscales=None, iedu=None, reintentar=False):
        return facturar_lead(self._ctx, lead_id, datos_fiscales=datos_fiscales, iedu=iedu, reintentar=reintentar)

    def sustituir_factura(self, lead_id, datos, iedu=None):
        return sustituir_con_datos_fiscales(self._ctx, lead_id, datos, iedu)

    def cancelar_factura(self, id_, c):
        return cancelar_factura(self._ctx, id_, c)

    def factura(self, id_):
        h = buscar_factura(self.repo.leads(), id_)
        return {"leadId": h["lead"]["id"], "factura": h["factura"], "registro": h["lead"]["factura"]} if h else None

    def evento_factura(self, webhook_id, evento):
        if webhook_id in self._webhooks:
            return {"tipo": "duplicado"}
        self._webhooks.add(webhook_id)
        return aplicar_evento_factura(self.repo, evento)
