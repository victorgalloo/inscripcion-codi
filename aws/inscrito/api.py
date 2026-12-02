"""Lambda de Inscrito detrás de API Gateway (HTTP API, payload 2.0). Port de las rutas de `src/worker.ts`:
mismas rutas y mismo JSON, para que `public/` funcione igual (servido por CloudFront desde S3, mismo origen).

  GET  /api/config                    proveedor, escuela, cuota, ntfy, WhatsApp Flow, facturación y puerta de agentes
  POST /api/demo/iniciar              crea (o devuelve) el tablero de demo del visitante
  GET  /api/tablero?escuela=…         estado del CRM de admisiones (corre la alarma si ya tocaba)
  GET  /api/equipo?escuela=…          qué hace cada agente ahora (equipo.py): solo lectura del mismo tablero
  POST /api/leads                     la familia escribió por WhatsApp → lead «Informes enviados»
  POST /api/cobros                    el agente manda el Mensaje de Cobro CoDi (push o QR)
  POST /api/demo/aceptar              SOLO MOCK: la familia «Acepta» en su banco → webhook firmado a /webhooks/codi
  POST /api/demo/vencer               SOLO MOCK: adelanta el reloj del cobro y corre la revisión de vencimiento
  POST /api/demo/colegiaturas         SOLO MOCK: agente de cobranza con familias ficticias
  POST /api/demo/colegiatura/{avanzar|activar-codi|consentimiento|qr|aceptar}
  POST /api/activacion                NUEVA (el Worker no la tenía): la familia dice su banco → guía para activar CoDi
  POST /api/activacion/resultado      NUEVA: mensaje tras el cobro de prueba (si pagó, termina con la pregunta del
                                      cobro por CoDi: `pregunta: "aceptoCobroCodi"`)
  POST /api/activacion/consentimiento NUEVA: la respuesta a esa pregunta (sí / no / «ya no quiero el cobro por CoDi»)
  POST /api/activacion/respuesta      NUEVA: lo que contesta la familia → interpretación + siguiente mensaje (Grok
                                      con tope de gasto, o la plantilla de siempre; ver ia/adopcion.py)
  POST /api/demo/adopcion/{iniciar|respuesta|prueba|avanzar}
                                      SOLO MOCK: embudo de adopción por familia (embudo.py): carga las familias de
                                      ejemplo, lo que contesta la familia, el cobro de prueba y el siguiente paso
  POST /webhooks/codi                 webhook de pey: firma, webhook-id, monto y referencia → concilia, factura y
                                      avisa por ntfy
Puerta para agentes (agente.py):
  GET  /agente/oferta.json · GET /llms.txt · GET /api/agente/oferta.json
  POST /api/agente/apartar · POST /api/inscripcion (402 → 200) · GET /api/agente/apartar/{token} · GET /api/inscripcion/{token}
Modo «Cobrar a un contacto» (whatsapp_flow.py):
  POST /api/contactos/flow            el bot manda el Flow «Cobrar con CoDi» (nuevo flow_token)
  POST /api/demo/flow                 SOLO MOCK: hace de cliente de WhatsApp (cifra, firma y entrega en proceso)
  POST /webhooks/whatsapp-flow        endpoint data_exchange del Flow (forma de Meta)
  GET  /api/whatsapp-flow/llave-publica
Agente facturador (facturas.py):
  POST /api/facturas · GET /api/facturas/{id} · GET /api/facturas/{id}/pdf|xml · POST /api/facturas/{id}/cancelar
  POST /api/facturas/datos-fiscales · POST /webhooks/facturacion

Además, `alarma` es el handler de la regla de EventBridge (cada minuto): sustituye a la alarma del
Durable Object (ver tablero.py).
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import math
import os
import re
import time
import uuid
from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, unquote

from .activacion import mensaje_tras_prueba, responder_banco, responder_consentimiento
from .agente import (
    ESCUELA_AGENTE_DEFAULT,
    construir_llms_txt,
    construir_oferta_agente,
    consultar_apartado_agente,
    desglosar_token_pago,
    procesar_apartado_agente,
    validar_escuela_agente,
)
from .almacen import Tabla, TablaDynamo
from .avisos import NTFY_BASE, config_ntfy, publicar_ntfy, transporte_urllib
from .conciliacion import nueva_referencia
from .demo import CELULAR_DEMO, CONTACTOS_DEMO, ESCUELA_DEMO, VIGENCIA_SEGUNDOS
from .equipo import equipo
from .facturacion.fabrica import crear_facturacion, secreto_webhook_facturacion
from .facturacion.tipos import texto_js
from .facturas import rutas_facturas, webhook_facturacion
from .ia import grok as ia_grok
from .ia.adopcion import Adopcion, atender
from .ia.gasto import Gasto, GastoDynamo, GastoMemoria
from .mensajes import AVISO_PRIVACIDAD, mensaje_antes_del_cobro, pesos
from .modo import beneficiario_segun_modo, celular_destino, cuota_segun_modo, numero_js
from .pagos.fabrica import crear_pagos, secreto_webhook
from .pagos.mock import PagosCoDiMock
from .pagos.tipos import ErrorValidacion, enmascarar_celular, validar_politica_cobro
from .qr import qr_svg
from .respuestas import limpio as _limpio  # noqa: F401 — se conserva el nombre del hito 1
from .respuestas import respuesta
from .tablero import Tablero
from .vencimiento import esta_vigente
from .webhooks import firmar_webhook, verificar_webhook
from . import whatsapp_flow as flow

log = logging.getLogger("inscrito.api")

ESCUELA_RE = re.compile(r"^demo-[a-z0-9]{8,24}$")
# Host público (lo pone la CloudFront Function en x-host-publico) o el de API Gateway.
# CloudFront agrega este encabezado de origen con ORIGEN_SECRETO; sin él, x-host-publico no se cree.
ENCABEZADO_ORIGEN = "x-inscrito-origen"
HOST_RE = re.compile(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?")
TEXTO = "text/plain; charset=utf-8"


class ErrorHttp(Exception):
    def __init__(self, status: int, mensaje: str):
        super().__init__(mensaje)
        self.status = status


def _numero(v: Any) -> float:
    """`Number(v)` de JavaScript para lo que manda el navegador (undefined → NaN)."""
    if v is None:
        return math.nan
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    return numero_js(v)


def de_cloudfront(enc: Mapping[str, str], secreto: str | None) -> bool:
    """True solo si la petición trae el encabezado de origen que pone CloudFront con el valor secreto."""
    recibido = enc.get(ENCABEZADO_ORIGEN)
    return bool(secreto and recibido) and hmac.compare_digest(recibido.encode(), secreto.encode())


def _origen(enc: Mapping[str, str], secreto: str | None = None) -> str:
    """`new URL(req.url).origin`. Detrás de CloudFront el Host que llega es el de API Gateway: el público
    viene en x-host-publico, que solo se cree si la petición trae el secreto de origen de CloudFront (quien
    llame directo a la HTTP API no puede cambiar las ligas). Si no hay un host válido, las ligas quedan
    relativas («/llms.txt»)."""
    publico = enc.get("x-host-publico") if de_cloudfront(enc, secreto) else None
    host = (publico or enc.get("host") or "").split(",")[0].strip()
    if not HOST_RE.fullmatch(host):
        return ""
    proto = (enc.get("x-forwarded-proto") or "https").split(",")[0].strip()
    return f"{'http' if proto == 'http' else 'https'}://{host}"


def _mins(seg: float) -> int:
    return math.floor(seg / 60 + 0.5)


class App:
    """Las rutas, sin AWS: la Lambda la arma con DynamoDB y Secrets Manager; las pruebas, en memoria y con
    transportes falsos (sin red)."""

    def __init__(self, tabla: Tabla, env: Mapping[str, Any],
                 ahora_ms: Callable[[], int] = lambda: int(time.time() * 1000),
                 pagos: Callable[[Mapping[str, Any]], Any] | None = None,
                 facturacion: Callable[[Mapping[str, Any]], Any] | None = None,
                 transporte_ntfy: Callable | None = None,
                 esperar: Callable[[int], None] | None = None,
                 gasto_ia: Gasto | None = None,
                 transporte_grok: ia_grok.Transporte | None = None):
        self.tabla = tabla
        self.env = env
        self.ahora_ms = ahora_ms
        # El proveedor usa el mismo reloj que el tablero (en el Worker los dos eran Date.now()).
        self.pagos = pagos or (lambda e: crear_pagos(e, ahora=lambda: self.ahora_ms() // 1000))
        self.facturacion = facturacion or (lambda e: crear_facturacion(e, ahora=lambda: self.ahora_ms() // 1000))
        self.transporte_ntfy = transporte_ntfy or transporte_urllib
        self.esperar = esperar
        self.gasto_ia = gasto_ia or GastoMemoria()
        self.transporte_grok = transporte_grok or ia_grok.transporte_urllib
        self._adopcion: Adopcion | None = None
        self._llaves: tuple[str, Any, Any] | None = None  # (pem, privada, pública) del WhatsApp Flow

    @property
    def adopcion(self) -> Adopcion:
        # Al primer uso: así la llave de Grok (en el secreto) se lee solo cuando hace falta.
        if self._adopcion is None:
            self._adopcion = Adopcion(self.env, self.gasto_ia, self.transporte_grok)
        return self._adopcion

    def tablero(self, escuela: str) -> Tablero:
        return Tablero(self.tabla, escuela, self.env, ahora_ms=self.ahora_ms, pagos=self.pagos,
                       facturacion=self.facturacion, esperar=self.esperar)

    # ───────── entrada ─────────

    def manejar(self, evento: dict[str, Any]) -> dict[str, Any]:
        metodo = evento.get("requestContext", {}).get("http", {}).get("method", "GET")
        ruta = evento.get("rawPath") or "/"
        consulta = {k: v[0] for k, v in parse_qs(evento.get("rawQueryString") or "").items()}
        enc = {k.lower(): v for k, v in (evento.get("headers") or {}).items()}
        cuerpo = evento.get("body") or ""
        if evento.get("isBase64Encoded"):
            cuerpo = base64.b64decode(cuerpo).decode()
        origen = _origen(enc, self.env.get("ORIGEN_SECRETO"))
        try:
            if ruta == "/webhooks/codi":
                return self.webhook_codi(enc, cuerpo, origen) if metodo == "POST" else respuesta({"error": "Usa POST"}, 405)
            if ruta == "/webhooks/facturacion":
                if metodo != "POST":
                    return respuesta({"error": "Usa POST"}, 405)
                return webhook_facturacion(enc, cuerpo, secreto_webhook_facturacion(self.env), self.tablero,
                                           lambda e: bool(ESCUELA_RE.match(e)), self.ahora_ms() // 1000)
            if ruta == "/webhooks/whatsapp-flow":
                if metodo != "POST":
                    return respuesta({"error": "Usa POST"}, 405)
                return self.webhook_flow(cuerpo, enc.get("x-hub-signature-256"))
            if ruta == "/agente/oferta.json":
                if metodo != "GET":
                    return respuesta({"error": "Usa GET"}, 405)
                return self._oferta(consulta, origen)
            if ruta == "/llms.txt":
                if metodo != "GET":
                    return respuesta({"error": "Usa GET"}, 405)
                escuela = _escuela_agente(consulta.get("escuela"))
                return respuesta(construir_llms_txt(self.env, origen, self.tablero(escuela).estado()["leads"]), tipo=TEXTO)
            if ruta.startswith("/api/"):
                return self.api(metodo, ruta, consulta, cuerpo, enc, origen)
            return respuesta({"error": "No encontrado"}, 404)
        except ErrorHttp as e:
            return respuesta({"error": str(e)}, e.status)
        except Exception as e:  # noqa: BLE001 — igual que el Worker: 500 con el mensaje
            log.exception("Error en %s %s", metodo, ruta)
            return respuesta({"error": str(e)}, 500)

    def _oferta(self, consulta: dict[str, str], origen: str) -> dict[str, Any]:
        escuela = _escuela_agente(consulta.get("escuela"))
        leads = self.tablero(escuela).estado()["leads"]
        return respuesta(construir_oferta_agente(self.env, origen, leads, escuela))

    # ───────── webhook de pey ─────────

    def webhook_codi(self, enc: dict[str, str], cuerpo: str, origen: str = "") -> dict[str, Any]:
        secreto = secreto_webhook(self.env)
        if not secreto:
            return respuesta({"error": "CODI_WEBHOOK_SECRET no configurado"}, 500)
        v = verificar_webhook(secreto, enc, cuerpo, self.ahora_ms() // 1000)
        if not v["ok"]:
            return respuesta({"error": v["motivo"]}, 401)
        try:
            pago = self.pagos(self.env).interpretar_webhook(json.loads(cuerpo))
        except ValueError as e:
            return respuesta({"error": str(e)}, 400)
        escuela = pago["metadatos"].get("escuelaId", "")
        if not ESCUELA_RE.match(escuela):
            return respuesta({"error": "metadatos.escuelaId ausente"}, 422)
        t = self.tablero(escuela)
        r = t.aplicar_pago(v["id"], pago)
        resultado, lead, factura = r["resultado"], r.get("lead"), r.get("factura")
        avisos = self._avisos_de_pago(t, escuela, pago, resultado, lead, origen)
        # Agente facturador: si el proveedor de timbrado falló 3 veces, se avisa al colegio (el cobro sigue pagado).
        ntfy = config_ntfy(self.env)
        if factura and factura["tipo"] == "escalada" and ntfy:
            avisos.append(self._publicar(ntfy, {
                "titulo": "Colegio · factura sin timbrar", "mensaje": factura["avisoColegio"],
                "etiquetas": ["warning", "receipt"], "liga": f"{origen}/?escuela={escuela}", "prioridad": 4}))
        salida: dict[str, Any] = {"ok": True, "webhookId": v["id"], "resultado": resultado}
        if factura:
            uuid_ = ((factura.get("registro") or {}).get("factura") or {}).get("uuid")
            salida["factura"] = {"tipo": factura["tipo"], **({"uuid": uuid_} if uuid_ else {})}
        salida["ntfy"] = [{k: a[k] for k in ("status", "id", "error") if a.get(k) is not None} for a in avisos]
        return respuesta(salida)

    def _publicar(self, ntfy: dict[str, Any], aviso: dict[str, Any]) -> dict[str, Any]:
        return publicar_ntfy(ntfy["tema"], aviso, base=ntfy["base"], token=ntfy["token"], transporte=self.transporte_ntfy)

    def _avisos_de_pago(self, t: Tablero, escuela: str, pago: dict[str, Any], resultado: dict[str, Any],
                        lead: dict[str, Any] | None, origen: str) -> list[dict[str, Any]]:
        """ntfy SOLO si: firma ✓, webhook-id nuevo, y monto + referencia iguales al cobro original."""
        ntfy = config_ntfy(self.env)
        if resultado["tipo"] != "conciliado" or not lead or not ntfy:
            return []
        folio = (lead.get("pago") or {}).get("folioCodi") or "—"
        rastreo = pago.get("claveRastreo") or "—"
        beneficiario = beneficiario_segun_modo(self.env)
        if pago["metadatos"].get("cobroContactoId"):
            # Cobro a un contacto: un solo push, a quien cobró (en producción también le llega por WhatsApp).
            a = self._publicar(ntfy, {
                "titulo": f"Cobro CoDi pagado · {lead['familia']}",
                "mensaje": f"{pesos(pago['montoMXN'])} · {pago['concepto']} · Folio CoDi {folio} · rastreo {rastreo} · "
                           f"comisión $0 · directo a la CLABE de {beneficiario}",
                "etiquetas": ["white_check_mark", "moneybag"], "liga": f"{origen}/?modo=contacto", "prioridad": 4})
            t.anotar("ntfy", f"ntfy → quien cobró · {_estado_aviso(a)}", a["status"] == 200)
            return [a]
        medio = "CoDi push" if pago["medio"] == "push" else "CoDi QR"
        avisos = [
            # 1) Al colegio: el lead ya está inscrito y pagado.
            self._publicar(ntfy, {
                "titulo": f"Colegio · {lead['familia']} inscrita y pagada",
                "mensaje": f"{pesos(pago['montoMXN'])} por {medio} · ref {pago['referencia']} · comisión $0 · conciliado en el CRM",
                "etiquetas": ["white_check_mark", "school"], "liga": f"{origen}/?escuela={escuela}", "prioridad": 4}),
            # 2) A la familia (simulado: en producción va por WhatsApp; aquí, al mismo tema de ntfy).
            self._publicar(ntfy, {
                "titulo": f"Familia · {beneficiario} recibió tu pago",
                "mensaje": f"Inscripción {ESCUELA_DEMO['ciclo']} · {lead['grado']} confirmada. {pesos(pago['montoMXN'])} sin "
                           f"comisión · Folio CoDi {folio} · rastreo {rastreo} · desde CLABE {pago.get('clabeOrdenante') or '—'}",
                "etiquetas": ["tada", "iphone"], "liga": f"{origen}/", "prioridad": 3}),
        ]
        for i, a in enumerate(avisos):
            t.anotar("ntfy", f"ntfy → {'colegio' if i == 0 else 'familia'} · {_estado_aviso(a)}", a["status"] == 200)
        return avisos

    def entregar_webhook(self, evento: dict[str, Any], origen: str = "") -> dict[str, Any]:
        """Entrega el webhook simulado firmado, por el mismo camino que uno real (verificación incluida)."""
        cuerpo = json.dumps(evento, ensure_ascii=False, separators=(",", ":"))
        id_ = f"msg_demo_{uuid.uuid4()}"
        ts = self.ahora_ms() // 1000
        firma = firmar_webhook(self.env["CODI_WEBHOOK_SECRET"], id_, ts, cuerpo)
        enc = {"content-type": "application/json", "webhook-id": id_, "webhook-timestamp": str(ts),
               "webhook-signature": firma}
        r = self.webhook_codi(enc, cuerpo, origen)
        return {"status": r["statusCode"], "cuerpo": json.loads(r["body"]), "via": "en-proceso"}

    # ───────── WhatsApp Flow ─────────

    def _llaves_flow(self) -> tuple[Any, Any, str]:
        pem, secreto = self.env.get("WA_FLOW_PRIVATE_KEY"), self.env.get("WA_APP_SECRET")
        if not pem or not secreto:
            raise ErrorHttp(500, "WA_FLOW_PRIVATE_KEY / WA_APP_SECRET no configurados")
        if not self._llaves or self._llaves[0] != pem:
            privada = flow.importar_llave_privada(pem)
            self._llaves = (pem, privada, flow.llave_publica_de(privada))
        return self._llaves[1], self._llaves[2], secreto

    def webhook_flow(self, cuerpo: str, firma: str | None) -> dict[str, Any]:
        privada, _, secreto = self._llaves_flow()
        r = flow.procesar_flow(cuerpo, firma, secreto, privada, self._manejar_flow)
        return respuesta(r["cuerpo"], r["status"], f"{r['tipo']}; charset=utf-8")

    def _manejar_flow(self, s: dict[str, Any]) -> dict[str, Any]:
        """Lógica de negocio del Flow «Cobrar con CoDi» (ya con la firma verificada y el cuerpo descifrado)."""
        token = texto_js(s.get("flow_token"))
        escuela = flow.escuela_de_flow_token(token)
        if not escuela:
            return {"tokenInvalido": "Este formulario no es válido. Pide uno nuevo en el chat."}
        t = self.tablero(escuela)
        estado = t.estado_flow_token(token)
        if not estado:
            return {"tokenInvalido": "Este formulario ya no es válido. Pide uno nuevo en el chat."}
        if estado != "emitido":
            return {"tokenInvalido": "Este cobro ya se envió."}

        def pantalla(**extra: Any) -> dict[str, Any]:
            return {"respuesta": {"screen": flow.PANTALLA_COBRO, "data": {**flow.datos_pantalla_cobro(), **extra}}}

        if s.get("action") in ("INIT", "BACK"):
            return pantalla()
        if s.get("action") != "data_exchange" or s.get("screen") != flow.PANTALLA_COBRO:
            return pantalla(error_message="Pantalla desconocida")
        datos = s.get("data") if isinstance(s.get("data"), dict) else {}
        if self.env.get("PAGOS_PROVEEDOR") == "pey":
            # Con pey, el Flow solo cobra al celular de prueba (secreto celularPrueba) y hasta el monto de prueba.
            celular, monto = celular_destino(self.env, ""), numero_js(self.env.get("PEY_MONTO_PRUEBA_MXN") or "")
            if not celular or not (math.isfinite(monto) and monto > 0):
                return pantalla(error_message="Con pey, el Flow necesita el celular y el monto de prueba configurados")
            f = flow.validar_formulario_cobro(datos, solo_celular=celular, monto_max=monto)
        else:
            f = flow.validar_formulario_cobro(datos, solo_ficticios=self.env.get("PAGOS_PROVEEDOR") == "mock")
        if not f["ok"]:
            return pantalla(error_message=f["error"], campo_error=f["campo"])

        if t.reservar_flow_token(token) != "ok":
            return {"tokenInvalido": "Este cobro ya se envió."}
        id_ = "cc-" + str(uuid.uuid4())[:8]
        solicitud = {"montoMXN": f["montoMXN"], "concepto": f["concepto"], "referencia": nueva_referencia(t.todos_los_cobros()),
                     "vigenciaSegundos": f["vigenciaSegundos"], "metadatos": {"escuelaId": escuela, "cobroContactoId": id_}}
        try:
            # El monto confirmado es el que el negocio escribió y envió en el formulario.
            validar_politica_cobro(solicitud, f["montoMXN"])
            c = self.pagos(self.env).crear_cobro_push(f["contacto"]["celular"], solicitud)
            cobro = {**c, "medio": "push", "id": c["transaccionId"], "creadoEn": self.ahora_ms(), "estado": "vigente"}
        except Exception as e:  # noqa: BLE001 — el formulario muestra el error y el token se libera
            t.liberar_flow_token(token)
            log.warning("No se pudo crear el cobro push del Flow: %s", e)
            return pantalla(error_message="No se pudo mandar el cobro CoDi a ese celular (¿tiene CoDi activado en su "
                                          "banco?). Puedes mandarle un QR o liga de pago en el chat.")
        cc = {"id": id_, "tipo": "contacto", "flowToken": token, "familia": f["contacto"]["nombre"], "grado": f["concepto"],
              "canal": "WhatsApp", "etapa": "cobro_enviado", "cobro": cobro}
        t.guardar_cobro_contacto(cc, f"Flow data_exchange · X-Hub-Signature-256 ✓ · descifrado ✓ → push CoDi a "
                                     f"{cobro['celular']} · {pesos(f['montoMXN'])} · ref {cobro['referencia']} · "
                                     f"vence en {_mins(f['vigenciaSegundos'])} min")
        return {"respuesta": {"screen": "SUCCESS", "data": {"extension_message_response": {"params": {
            "flow_token": token, "cobro_id": id_, "contacto": f["contacto"]["nombre"], "celular": cobro["celular"],
            "monto": f["montoMXN"], "concepto": f["concepto"], "referencia": cobro["referencia"],
            "folio_codi": cobro.get("folioCodi"), "expira_en": cobro["expiraEn"]}}}}}

    def simular_cliente_whatsapp(self, payload: dict[str, Any]) -> dict[str, Any]:
        """SOLO DEMO: lo que haría el cliente de WhatsApp al abrir/enviar el Flow: cifra con la llave pública del
        negocio, firma como Meta y lo entrega al mismo endpoint (en proceso; el Worker lo hacía por HTTP)."""
        _, publica, secreto = self._llaves_flow()
        c = flow.cifrar_como_whatsapp(publica, payload)
        texto = json.dumps(c["cuerpo"], separators=(",", ":"))
        firma = flow.firmar_meta(secreto, texto)
        r = self.webhook_flow(texto, firma)
        status, respuesta_texto = r["statusCode"], r["body"]
        if status == 200:
            contenido = flow.descifrar_respuesta_como_whatsapp(respuesta_texto, c["llave"], c["iv"])
        else:
            try:
                contenido = json.loads(respuesta_texto)
            except ValueError:
                contenido = respuesta_texto
        transporte = {
            # Lo que viajó, recortado: para mostrar que iba cifrado y firmado.
            "X-Hub-Signature-256": firma[:19] + "…",
            "encrypted_aes_key": c["cuerpo"]["encrypted_aes_key"][:16] + "…",
            "encrypted_flow_data": c["cuerpo"]["encrypted_flow_data"][:16] + "…",
            "initial_vector": flow.b64(c["iv"])[:8] + "…",
        }
        if status == 200:
            transporte["respuesta_cifrada"] = respuesta_texto[:16] + "…"
        return {"status": status, "via": "en-proceso", "respuesta": contenido, "transporte": transporte}

    # ───────── API ─────────

    def config(self) -> dict[str, Any]:
        env = self.env
        base = env.get("NTFY_BASE") or NTFY_BASE
        ntfy_url = f"{base}/{env['NTFY_TEMA']}" if env.get("NTFY_TEMA") else None
        return {
            "proveedor": env.get("PAGOS_PROVEEDOR"),
            "escuela": {**ESCUELA_DEMO, "razonSocial": beneficiario_segun_modo(env)},
            "cuota": cuota_segun_modo(env),
            "pushReal": bool(celular_destino(env, "")) if env.get("PAGOS_PROVEEDOR") == "pey" else True,
            "avisoPrivacidad": AVISO_PRIVACIDAD,
            "ntfy": {"tema": env["NTFY_TEMA"], "servidor": base, "url": ntfy_url, "qr": qr_svg(ntfy_url)} if ntfy_url else None,
            "webhookConfigurado": bool(env.get("CODI_WEBHOOK_SECRET") or env.get("PEY_WEBHOOK_SECRET_TEST")),
            "flowConfigurado": bool(env.get("WA_FLOW_PRIVATE_KEY") and env.get("WA_APP_SECRET")),
            "contactos": [{"id": c["id"], "nombre": c["nombre"], "celular": enmascarar_celular(c["celular"])}
                          for c in CONTACTOS_DEMO],
            "facturacion": {"proveedor": env.get("FACTURACION_PROVEEDOR") or "mock",
                            "webhookConfigurado": bool(env.get("FACTURACION_WEBHOOK_SECRET"))},
            "agente": {"protocolo": "x402-codi-mxn", "ofertaUrl": "/agente/oferta.json", "llmsTxtUrl": "/llms.txt",
                       "apartarUrl": "/api/agente/apartar", "inscripcionUrl": "/api/inscripcion"},
            "ia": self._config_ia(),
        }

    def _config_ia(self) -> dict[str, Any]:
        """Si hay Grok, qué modelo, cuánto se lleva gastado y el tope. Nunca la llave."""
        ia = self.adopcion
        cfg = ia.cfg or {}
        try:
            gasto = round(self.gasto_ia.actual() / 1_000_000, 4)
        except Exception:  # noqa: BLE001 — si no se puede leer el contador, /api/config sigue
            log.exception("No se pudo leer el gasto de Grok")
            gasto = None
        return {"configurada": ia.configurada, "modelo": cfg.get("modelo"), "gastoUSD": gasto,
                "topeUSD": cfg.get("topeUSD")}

    def api(self, metodo: str, ruta: str, consulta: dict[str, str], cuerpo: str, enc: dict[str, str] | None = None,
            origen: str = "") -> dict[str, Any]:
        enc = enc or {}
        if ruta == "/api/config" and metodo == "GET":
            return respuesta(self.config())
        if ruta == "/api/agente/oferta.json" and metodo == "GET":
            return self._oferta(consulta, origen)
        if metodo == "GET" and (ruta in ("/api/agente/apartar", "/api/inscripcion")
                                or ruta.startswith(("/api/agente/apartar/", "/api/inscripcion/"))):
            prefijo = next((p for p in ("/api/agente/apartar/", "/api/inscripcion/") if ruta.startswith(p)), "")
            token = (unquote(ruta[len(prefijo):]) if prefijo else "") or consulta.get("payment_token") or consulta.get("token") or ""
            if not token:
                raise ErrorHttp(400, "falta payment_token")
            return consultar_apartado_agente(token, self.env, origen, self.tablero, self.pagos(self.env),
                                             escuela_fallback=consulta.get("escuela", ESCUELA_AGENTE_DEFAULT),
                                             ahora_ms=self.ahora_ms)
        if ruta == "/api/whatsapp-flow/llave-publica" and metodo == "GET":
            return respuesta(flow.publica_pem(self._llaves_flow()[1]), tipo=TEXTO)
        if ruta == "/api/tablero" and metodo == "GET":
            return respuesta(self.tablero(_escuela(consulta.get("escuela"))).estado())
        if ruta == "/api/equipo" and metodo == "GET":
            datos = self.tablero(_escuela(consulta.get("escuela"))).datos()
            return respuesta(equipo(datos, self.ahora_ms(), ESCUELA_DEMO["nombre"]))
        if metodo == "GET" and ruta.startswith("/api/facturas/"):
            escuela = _escuela(consulta.get("escuela"))
            r = rutas_facturas("GET", ruta, {}, escuela, origen, self.tablero(escuela), self.facturacion(self.env))
            if r is not None:
                return r
        if metodo != "POST":
            return respuesta({"error": "Método no permitido"}, 405)
        try:
            body = json.loads(cuerpo) if cuerpo else {}
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}

        if ruta in ("/api/agente/apartar", "/api/inscripcion"):
            return procesar_apartado_agente(enc, body, consulta, origen, self.env, self.tablero, self.pagos(self.env),
                                            self.ahora_ms)

        if ruta == "/api/activacion":
            return respuesta(responder_banco(str(body.get("texto") or ""), self._monto_prueba()))
        if ruta == "/api/activacion/resultado":
            resultado = body.get("resultado")
            if resultado not in ("pagado", "rechazado", "vencido"):
                raise ErrorHttp(400, "resultado debe ser pagado, rechazado o vencido")
            r = {"mensaje": mensaje_tras_prueba(resultado)}
            # El cobro de prueba pagado no es un sí: el flujo termina preguntando si quiere el cobro por CoDi.
            return respuesta({**r, "pregunta": "aceptoCobroCodi"} if resultado == "pagado" else r)
        if ruta == "/api/activacion/consentimiento":
            texto = body.get("texto")
            if not isinstance(texto, str):
                raise ErrorHttp(400, "texto debe ser texto")
            return respuesta(responder_consentimiento(texto))
        if ruta == "/api/activacion/respuesta":
            texto, banco = body.get("texto"), body.get("banco")
            if texto is not None and not isinstance(texto, str):
                raise ErrorHttp(400, "texto debe ser texto")
            return respuesta(atender(texto or "", self.adopcion, self._monto_prueba(), ESCUELA_DEMO["nombre"],
                                     banco if isinstance(banco, str) else None))

        if ruta == "/api/demo/aceptar" and not body.get("escuela") and (body.get("payment_token") or body.get("token")):
            d = desglosar_token_pago(texto_js(body["payment_token"] if body.get("payment_token") is not None else body["token"]))
            body["escuela"] = d["escuela"]
            body["leadId"] = body.get("leadId") or d["busqueda"]

        escuela = _escuela(body.get("escuela"))
        t = self.tablero(escuela)

        if ruta.startswith("/api/facturas"):
            r = rutas_facturas("POST", ruta, body, escuela, origen, t, self.facturacion(self.env))
            if r is not None:
                return r

        if ruta == "/api/demo/iniciar":
            actual = t.estado()
            return respuesta(actual if actual["leads"] and not body.get("reiniciar") else t.iniciar(escuela))

        if ruta == "/api/leads":
            lead = {"id": "lead-" + str(uuid.uuid4())[:8], "familia": "Familia Demo (tú)",
                    "grado": cuota_segun_modo(self.env)["grado"], "canal": "WhatsApp", "etapa": "informes", "demo": True}
            # El celular es el mismo del chat de WhatsApp; aquí, uno ficticio.
            return respuesta(t.crear_lead_demo(lead, CELULAR_DEMO))

        if ruta == "/api/cobros":
            return respuesta(self._crear_cobro(t, escuela, body, origen))

        if ruta == "/api/contactos/flow":
            # En producción: Cloud API POST /{phone-number-id}/messages con type "interactive", interactive.type
            # "flow", flow_id y este flow_token (dentro de la ventana de 24 h del chat).
            self._llaves_flow()
            token = flow.nuevo_flow_token(escuela)
            t.emitir_flow_token(token, escuela)
            return respuesta({"flowToken": token})

        if ruta == "/api/demo/flow":
            if self.env.get("PAGOS_PROVEEDOR") != "mock":
                raise ErrorHttp(403, "solo en modo mock")
            token = texto_js(body.get("flowToken"))
            if flow.escuela_de_flow_token(token) != escuela:
                raise ErrorHttp(400, "flow_token de otra sesión")
            action = "INIT" if body.get("action") == "INIT" else "data_exchange"
            data = body["data"] if isinstance(body.get("data"), dict) and body["data"] else {}
            payload = {"version": "3.0", "action": action,
                       **({"screen": flow.PANTALLA_COBRO, "data": data} if action == "data_exchange" else {}),
                       "flow_token": token}
            return respuesta(self.simular_cliente_whatsapp(payload))

        if ruta == "/api/demo/aceptar" and body.get("cobroContactoId"):
            self._solo_mock()
            cc = t.cobro_contacto(str(body["cobroContactoId"]))
            if not cc or not cc.get("cobro"):
                raise ErrorHttp(404, "cobro no encontrado")
            if cc["etapa"] == "pagado":
                raise ErrorHttp(409, "ya está pagado")
            if not esta_vigente(cc["cobro"]):
                raise ErrorHttp(409, "el cobro ya no está vigente")
            evento = PagosCoDiMock().simular_aceptacion(cc["cobro"], {"escuelaId": escuela, "cobroContactoId": cc["id"]})
            return respuesta({"webhook": self.entregar_webhook(evento, origen)})

        if ruta == "/api/demo/aceptar":
            self._solo_mock()
            lead = t.lead(str(body.get("leadId") or ""))["lead"]
            if not lead or not lead.get("cobro"):
                raise ErrorHttp(404, "no hay cobro vigente")
            if not esta_vigente(lead["cobro"]):
                raise ErrorHttp(409, "el cobro ya no está vigente")
            evento = PagosCoDiMock().simular_aceptacion(lead["cobro"], {"escuelaId": escuela, "leadId": lead["id"]})
            return respuesta({"webhook": self.entregar_webhook(evento, origen)})

        if ruta.startswith("/api/demo/adopcion/"):
            return self._adopcion_demo(t, ruta, body)

        if ruta.startswith("/api/demo/colegiatura"):
            r = self._colegiaturas(t, escuela, ruta, str(body.get("colegiaturaId") or ""), origen, body)
            if r is not None:
                return r

        if ruta == "/api/demo/vencer":
            if self.env.get("PAGOS_PROVEEDOR") != "mock":
                raise ErrorHttp(403, "solo en modo mock")
            lead = t.lead(str(body.get("leadId") or ""))["lead"]
            if not esta_vigente((lead or {}).get("cobro")):
                raise ErrorHttp(404, "no hay cobro vigente")
            return respuesta(t.vencer_ahora(lead["id"]))

        return respuesta({"error": "No encontrado"}, 404)

    def _solo_mock(self) -> None:
        if self.env.get("PAGOS_PROVEEDOR") != "mock":
            raise ErrorHttp(403, "solo en modo mock")
        if not self.env.get("CODI_WEBHOOK_SECRET"):
            raise ErrorHttp(500, "CODI_WEBHOOK_SECRET no configurado")

    def _monto_prueba(self) -> float:
        """$1 en la demo; con pey, el monto de prueba ($0.01 con la cuenta de pruebas)."""
        if self.env.get("PAGOS_PROVEEDOR") == "pey" and self.env.get("PEY_MONTO_PRUEBA_MXN"):
            return cuota_segun_modo(self.env)["montoMXN"]
        return 1

    def _crear_cobro(self, t: Tablero, escuela: str, body: dict[str, Any], origen: str = "") -> dict[str, Any]:
        lead_id = str(body.get("leadId") or "")
        medio = "qr" if body.get("medio") == "qr" else "push"
        datos = t.lead(lead_id)
        lead, celular = datos["lead"], datos["celular"]
        if not lead or not celular:
            raise ErrorHttp(404, "lead no encontrado")
        if lead["etapa"] == "pagado":
            raise ErrorHttp(409, "ya está pagado")
        p = self.pagos(self.env)
        # Antes de mandar otro cobro, confirma que el anterior no se haya pagado ya.
        if esta_vigente(lead.get("cobro")) and p.estado_cobro(lead["cobro"])["estado"] == "PAGADO":
            raise ErrorHttp(409, "el cobro anterior ya se pagó; espera la confirmación")
        cuota = cuota_segun_modo(self.env)
        solicitud = {
            "montoMXN": cuota["montoMXN"], "concepto": cuota["concepto"],
            # Cada Mensaje de Cobro es NUEVO: referencia nueva (y folio nuevo del proveedor).
            "referencia": nueva_referencia(datos["leads"]),
            "vigenciaSegundos": VIGENCIA_SEGUNDOS,
            "metadatos": {"escuelaId": escuela, "leadId": lead_id},
        }
        try:
            # El monto que el agente le dijo a la familia y ella confirmó en el chat.
            validar_politica_cobro(solicitud, _numero(body.get("montoConfirmadoMXN")), [lead["familia"]])
        except ErrorValidacion as e:
            raise ErrorHttp(422, str(e)) from e
        ahora = self.ahora_ms()
        if medio == "push":
            # Modo pey: el push real solo va al celular de prueba (nunca al ficticio de la demo).
            destino = celular_destino(self.env, celular)
            if not destino:
                raise ErrorHttp(403, "en modo pey el push solo va al celular de prueba; usa QR")
            c = p.crear_cobro_push(destino, solicitud)
            cobro = {**c, "medio": "push", "id": c["transaccionId"], "creadoEn": ahora}
        else:
            c = p.crear_cobro_qr(solicitud)
            cobro = {**c, "medio": "qr", "creadoEn": ahora}
        t.guardar_cobro(lead_id, cobro)
        beneficiario = beneficiario_segun_modo(self.env)
        r = {"cobro": cobro, "beneficiario": beneficiario, "mensaje": mensaje_antes_del_cobro(cobro, beneficiario, origen=origen),
             "avisoPrivacidad": AVISO_PRIVACIDAD}
        if cobro.get("qrString"):
            r["qrSvg"] = qr_svg(cobro["qrString"])
        return r

    def _mes_siguiente(self) -> tuple[int, int]:
        """(año, mes) de la colegiatura del mes siguiente (hora CDMX), para que todo el calendario quede por delante."""
        hoy = datetime.fromtimestamp(self.ahora_ms() / 1000 - 6 * 3600, timezone.utc)
        mes = hoy.month % 12 + 1
        return hoy.year + (1 if mes == 1 else 0), mes

    def _atender_familia(self, texto: str, banco: str | None) -> dict[str, Any]:
        """El agente de adopción para una familia del embudo: reglas, Grok con tope o plantilla (ia/adopcion.py)."""
        return atender(texto, self.adopcion, self._monto_prueba(), ESCUELA_DEMO["nombre"], banco)

    def _adopcion_demo(self, t: Tablero, ruta: str, body: dict[str, Any]) -> dict[str, Any]:
        """SOLO MOCK: el embudo de adopción con familias ficticias (embudo.py)."""
        if self.env.get("PAGOS_PROVEEDOR") != "mock":
            raise ErrorHttp(403, "solo en modo mock")
        if ruta == "/api/demo/adopcion/iniciar":
            # Las familias de ejemplo se arman con las plantillas: cargarlas no gasta en el modelo.
            plantilla = lambda texto, banco: atender(texto, None, self._monto_prueba(), ESCUELA_DEMO["nombre"], banco)  # noqa: E731
            return respuesta({"adopcion": t.iniciar_adopcion(*self._mes_siguiente(), plantilla)})
        familia_id = body.get("familiaId")
        if not isinstance(familia_id, str) or not familia_id:
            raise ErrorHttp(400, "familiaId es obligatorio")
        try:
            if ruta == "/api/demo/adopcion/respuesta":
                texto = body.get("texto")
                if not isinstance(texto, str) or not texto.strip():
                    raise ErrorHttp(400, "texto es obligatorio")
                if len(texto) > 1000:
                    raise ErrorHttp(400, "texto demasiado largo")
                r = t.respuesta_adopcion(familia_id, texto, self._atender_familia)
            elif ruta == "/api/demo/adopcion/prueba":
                resultado = body.get("resultado")
                if resultado not in ("pagado", "rechazado", "vencido"):
                    raise ErrorHttp(400, "resultado debe ser pagado, rechazado o vencido")
                r = t.prueba_adopcion(familia_id, resultado)
            elif ruta == "/api/demo/adopcion/avanzar":
                r = t.avanzar_adopcion(familia_id)
            else:
                return respuesta({"error": "No encontrado"}, 404)
        except ValueError as e:
            raise ErrorHttp(409, str(e)) from e
        if r is None:
            raise ErrorHttp(404, "familia no encontrada")
        return respuesta(r)

    def _colegiaturas(self, t: Tablero, escuela: str, ruta: str, id_: str, origen: str = "",
                      body: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if self.env.get("PAGOS_PROVEEDOR") != "mock":
            raise ErrorHttp(403, "solo en modo mock")
        if ruta == "/api/demo/colegiaturas":
            return respuesta(t.iniciar_colegiaturas(*self._mes_siguiente()))
        if ruta == "/api/demo/colegiatura/avanzar":
            r = t.avanzar_colegiatura(id_)
            if not r.get("colegiatura"):
                raise ErrorHttp(404, "colegiatura no encontrada")
            return respuesta(r)
        if ruta == "/api/demo/colegiatura/activar-codi":
            c = t.activar_codi_colegiatura(id_)
            if not c:
                raise ErrorHttp(404, "colegiatura no encontrada")
            return respuesta({"colegiatura": c})
        if ruta == "/api/demo/colegiatura/consentimiento":
            # Lo que contesta la familia: «sí» / «no» a la pregunta del final de la activación, o «ya no quiero
            # el cobro por CoDi» en cualquier momento.
            texto = (body or {}).get("texto")
            if not isinstance(texto, str) or not texto.strip():
                raise ErrorHttp(400, "texto es obligatorio")
            try:
                r = t.consentimiento_colegiatura(id_, texto)
            except ValueError as e:
                raise ErrorHttp(409, str(e)) from e
            if r is None:
                raise ErrorHttp(404, "colegiatura no encontrada")
            return respuesta(r)
        if ruta == "/api/demo/colegiatura/qr":
            # La familia contestó «QR»: se genera ahora (nunca push).
            try:
                r = t.qr_colegiatura(id_)
            except ValueError as e:
                raise ErrorHttp(409, str(e)) from e
            if r is None:
                raise ErrorHttp(404, "colegiatura no encontrada")
            return respuesta({**r, "qrSvg": qr_svg(r["cobro"]["qrString"])})
        if ruta == "/api/demo/colegiatura/aceptar":
            if not self.env.get("CODI_WEBHOOK_SECRET"):
                raise ErrorHttp(500, "CODI_WEBHOOK_SECRET no configurado")
            u = t.ultimo_cobro_colegiatura(id_)
            if not u:
                raise ErrorHttp(404, "colegiatura no encontrada")
            if u["pagada"]:
                raise ErrorHttp(409, "ya está pagada")
            if not (u["cobro"] or {}).get("id"):
                raise ErrorHttp(409, "todavía no hay cobro CoDi de esta colegiatura")
            k = u["cobro"]
            evento = PagosCoDiMock().simular_aceptacion(
                {"medio": k.get("medio") or "push", "id": k["id"], "montoMXN": k["montoMXN"], "concepto": k.get("concepto") or "",
                 "referencia": k["referencia"]},
                {"escuelaId": escuela, "colegiaturaId": id_})
            return respuesta({"webhook": self.entregar_webhook(evento, origen)})
        return None


def _estado_aviso(a: dict[str, Any]) -> str:
    return f"HTTP {a['status']}" if a["status"] else f"error: {a.get('error') or ''}"


def _escuela_agente(v: Any) -> str:
    """Escuela de /llms.txt y /agente/oferta.json: inválida → 400 con el mensaje (el Worker responde 500)."""
    try:
        return validar_escuela_agente(v)
    except ValueError as e:
        raise ErrorHttp(400, str(e)) from e


def _escuela(v: Any) -> str:
    e = str(v if v is not None else "")
    if not ESCUELA_RE.match(e):
        raise ErrorHttp(400, "escuela inválida")
    return e


# ───────────────────────── Lambda ─────────────────────────

class EnvLambda(Mapping):
    """Variables de entorno + el secreto de Inscrito en Secrets Manager (`SECRETO_PEY_ARN`, JSON), leído al
    primer uso y guardado mientras viva el contenedor. Mismos nombres que el Worker. Una llave vacía en el
    secreto cuenta como no configurada."""

    SECRETOS = {"CODI_WEBHOOK_SECRET": "webhookSecret", "PEY_API_KEY": "peyApiKey",
                "PEY_BANK_ACCOUNT_ID": "bankAccountId", "PEY_CELULAR_PRUEBA": "celularPrueba",
                "NTFY_TOKEN": "ntfyToken", "WA_FLOW_PRIVATE_KEY": "waFlowPrivateKey", "WA_APP_SECRET": "waAppSecret",
                "FACTURACION_API_KEY": "facturacionApiKey", "FACTURACION_WEBHOOK_SECRET": "facturacionWebhookSecret",
                "GROK_API_KEY": "grokApiKey"}

    def __init__(self, base: Mapping[str, str], leer_secreto: Callable[[], dict[str, str]]):
        self._base = {k: v for k, v in base.items() if k not in self.SECRETOS}
        self._leer = leer_secreto
        self._secreto: dict[str, str] | None = None

    def __getitem__(self, k: str) -> Any:
        if k in self.SECRETOS:
            if self._secreto is None:
                self._secreto = self._leer()
            v = self._secreto.get(self.SECRETOS[k])
            if not v:
                raise KeyError(k)
            return v
        return self._base[k]

    def __iter__(self) -> Iterator[str]:
        return iter([*self._base, *self.SECRETOS])

    def __len__(self) -> int:
        return len(self._base) + len(self.SECRETOS)


def _secrets_manager() -> Any:
    import boto3  # noqa: PLC0415

    return boto3.client("secretsmanager")


def _leer_secreto_pey() -> dict[str, str]:
    arn = os.environ.get("SECRETO_PEY_ARN")
    if not arn:
        return {}
    return json.loads(_secrets_manager().get_secret_value(SecretId=arn)["SecretString"])


# Lo único que la Lambda toma del entorno (lo demás, como las credenciales de AWS, nunca entra a `env`).
VARIABLES = ("PAGOS_PROVEEDOR", "PEY_MONTO_PRUEBA_MXN", "PEY_BENEFICIARIO", "NTFY_TEMA", "NTFY_BASE",
             "FACTURACION_PROVEEDOR", "FACTURACION_URL", "FACTURACION_AUTH_CABECERA", "FACTURACION_AUTH_PREFIJO",
             "FACTURACION_RUTA_EMITIR", "FACTURACION_RUTA_CONSULTAR", "FACTURACION_RUTA_CANCELAR",
             "FACTURACION_RUTA_ARCHIVO", "FACTURACION_EMISOR_RFC", "FACTURACION_EMISOR_NOMBRE",
             "FACTURACION_EMISOR_REGIMEN", "FACTURACION_EMISOR_CP", "FACTURACION_CLAVES_PRODSERV",
             "GROK_BASE", "GROK_MODELO", "GROK_USD_M_ENTRADA", "GROK_USD_M_SALIDA", "GROK_TOPE_USD",
             "ORIGEN_SECRETO")

_app: App | None = None


def _armar() -> App:  # pragma: no cover — solo en Lambda
    global _app
    if _app is None:
        tabla = TablaDynamo(os.environ["TABLA"])
        base = {k: os.environ[k] for k in VARIABLES if os.environ.get(k)}
        env = EnvLambda({"PAGOS_PROVEEDOR": "mock", **base}, _leer_secreto_pey)
        _app = App(tabla, env, gasto_ia=GastoDynamo(os.environ["TABLA"]))
    return _app


def handler(evento: dict[str, Any], _contexto: Any) -> dict[str, Any]:  # pragma: no cover
    return _armar().manejar(evento)


def correr_alarmas(app: App) -> int:
    """Corre la alarma de cada tablero cuya `alarmaEn` ya llegó. Devuelve cuántos revisó."""
    pks = app.tabla.con_alarma_vencida(app.ahora_ms() // 1000)
    for pk in pks:
        try:
            app.tablero(pk.split("#", 1)[1]).alarma()
        except Exception:  # noqa: BLE001 — un tablero con error no frena a los demás
            log.exception("Falló la alarma de %s", pk)
    return len(pks)


def alarma(_evento: dict[str, Any], _contexto: Any) -> dict[str, Any]:  # pragma: no cover
    """Handler de la regla de EventBridge (cada minuto)."""
    return {"revisados": correr_alarmas(_armar())}
