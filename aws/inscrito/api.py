"""Lambda de Inscrito detrás de API Gateway (HTTP API, payload 2.0). Port de las rutas del núcleo de
`src/worker.ts`: mismas rutas y mismo JSON, para que `public/` funcione igual.

  GET  /api/config                    proveedor activo, escuela, cuota, aviso de privacidad
  POST /api/demo/iniciar              crea (o devuelve) el tablero de demo del visitante
  GET  /api/tablero?escuela=…         estado del CRM de admisiones (corre la alarma si ya tocaba)
  POST /api/leads                     la familia escribió por WhatsApp → lead «Informes enviados»
  POST /api/cobros                    el agente manda el Mensaje de Cobro CoDi (push o QR)
  POST /api/demo/aceptar              SOLO MOCK: la familia «Acepta» en su banco → webhook firmado a /webhooks/codi
  POST /api/demo/vencer               SOLO MOCK: adelanta el reloj del cobro y corre la revisión de vencimiento
  POST /api/demo/colegiaturas         SOLO MOCK: agente de cobranza con familias ficticias
  POST /api/demo/colegiatura/{avanzar|activar-codi|aceptar}
  POST /api/activacion                NUEVA (el Worker no la tenía): la familia dice su banco → guía para activar CoDi
  POST /api/activacion/resultado      NUEVA: mensaje tras el cobro de prueba
  POST /webhooks/codi                 webhook de pey: firma Standard Webhooks, webhook-id, monto y referencia
  POST /cobros · GET /cobros/{id} · POST /webhooks/pey/{sitioId}   plugin de WordPress (plugin.py)

Además, `alarma` es el handler de la regla de EventBridge (cada minuto): sustituye a la alarma del
Durable Object (ver tablero.py).
"""

from __future__ import annotations

import base64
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
from urllib.parse import parse_qs

from . import plugin
from .activacion import mensaje_tras_prueba, responder_banco
from .almacen import Tabla, TablaDynamo
from .conciliacion import nueva_referencia
from .demo import CELULAR_DEMO, CONTACTOS_DEMO, ESCUELA_DEMO, VIGENCIA_SEGUNDOS
from .mensajes import AVISO_PRIVACIDAD, mensaje_antes_del_cobro
from .modo import beneficiario_segun_modo, celular_destino, cuota_segun_modo, numero_js
from .pagos.fabrica import crear_pagos, secreto_webhook
from .pagos.mock import PagosCoDiMock
from .pagos.tipos import ErrorValidacion, enmascarar_celular, validar_politica_cobro
from .qr import qr_svg
from .tablero import Tablero
from .vencimiento import esta_vigente
from .webhooks import firmar_webhook, verificar_webhook

log = logging.getLogger("inscrito.api")

ESCUELA_RE = re.compile(r"^demo-[a-z0-9]{8,24}$")


class ErrorHttp(Exception):
    def __init__(self, status: int, mensaje: str):
        super().__init__(mensaje)
        self.status = status


def _limpio(v: Any) -> Any:
    """Como JSON.stringify: NaN → null y 4700.0 → 4700."""
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
        return int(v) if v.is_integer() else v
    if isinstance(v, dict):
        return {k: _limpio(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_limpio(x) for x in v]
    return v


def respuesta(datos: Any, status: int = 200, tipo: str = "application/json; charset=utf-8") -> dict[str, Any]:
    cuerpo = datos if isinstance(datos, str) else json.dumps(_limpio(datos), ensure_ascii=False, allow_nan=False)
    return {"statusCode": status, "headers": {"Content-Type": tipo, "Cache-Control": "no-store"}, "body": cuerpo}


def _numero(v: Any) -> float:
    """`Number(v)` de JavaScript para lo que manda el navegador (undefined → NaN)."""
    if v is None:
        return math.nan
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    return numero_js(v)


class App:
    """Las rutas, sin AWS: la Lambda la arma con DynamoDB y Secrets Manager; las pruebas, en memoria."""

    def __init__(self, tabla: Tabla, env: Mapping[str, Any], servicio_plugin: plugin.Servicio | None = None,
                 ahora_ms: Callable[[], int] = lambda: int(time.time() * 1000),
                 pagos: Callable[[Mapping[str, Any]], Any] | None = None):
        self.tabla = tabla
        self.env = env
        self.plugin = servicio_plugin
        self.ahora_ms = ahora_ms
        # El proveedor usa el mismo reloj que el tablero (en el Worker los dos eran Date.now()).
        self.pagos = pagos or (lambda e: crear_pagos(e, ahora=lambda: self.ahora_ms() // 1000))

    def tablero(self, escuela: str) -> Tablero:
        return Tablero(self.tabla, escuela, self.env, ahora_ms=self.ahora_ms, pagos=self.pagos)

    # ───────── entrada ─────────

    def manejar(self, evento: dict[str, Any]) -> dict[str, Any]:
        metodo = evento.get("requestContext", {}).get("http", {}).get("method", "GET")
        ruta = evento.get("rawPath") or "/"
        consulta = {k: v[0] for k, v in parse_qs(evento.get("rawQueryString") or "").items()}
        enc = {k.lower(): v for k, v in (evento.get("headers") or {}).items()}
        cuerpo = evento.get("body") or ""
        if evento.get("isBase64Encoded"):
            cuerpo = base64.b64decode(cuerpo).decode()
        try:
            if ruta == "/webhooks/codi":
                return self.webhook_codi(enc, cuerpo) if metodo == "POST" else respuesta({"error": "Usa POST"}, 405)
            partes = [p for p in ruta.split("/") if p]
            if self.plugin is not None:
                r = plugin.manejar(self.plugin, metodo, partes, enc, cuerpo)
                if r is not None:
                    return respuesta(r[1], r[0])
            if ruta.startswith("/api/"):
                return self.api(metodo, ruta, consulta, cuerpo)
            return respuesta({"error": "No encontrado"}, 404)
        except ErrorHttp as e:
            return respuesta({"error": str(e)}, e.status)
        except Exception as e:  # noqa: BLE001 — igual que el Worker: 500 con el mensaje
            log.exception("Error en %s %s", metodo, ruta)
            return respuesta({"error": str(e)}, 500)

    # ───────── webhook de pey ─────────

    def webhook_codi(self, enc: dict[str, str], cuerpo: str) -> dict[str, Any]:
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
        r = self.tablero(escuela).aplicar_pago(v["id"], pago)
        # Avisos por ntfy y factura automática: hito 2 (en el Worker salen aquí, solo si quedó conciliado).
        return respuesta({"ok": True, "webhookId": v["id"], "resultado": r["resultado"], "ntfy": []})

    def entregar_webhook(self, evento: dict[str, Any]) -> dict[str, Any]:
        """Entrega el webhook simulado firmado, por el mismo camino que uno real (verificación incluida)."""
        cuerpo = json.dumps(evento, ensure_ascii=False, separators=(",", ":"))
        id_ = f"msg_demo_{uuid.uuid4()}"
        ts = self.ahora_ms() // 1000
        firma = firmar_webhook(self.env["CODI_WEBHOOK_SECRET"], id_, ts, cuerpo)
        enc = {"content-type": "application/json", "webhook-id": id_, "webhook-timestamp": str(ts),
               "webhook-signature": firma}
        r = self.webhook_codi(enc, cuerpo)
        return {"status": r["statusCode"], "cuerpo": json.loads(r["body"]), "via": "en-proceso"}

    # ───────── API ─────────

    def config(self) -> dict[str, Any]:
        env = self.env
        return {
            "proveedor": env.get("PAGOS_PROVEEDOR"),
            "escuela": {**ESCUELA_DEMO, "razonSocial": beneficiario_segun_modo(env)},
            "cuota": cuota_segun_modo(env),
            "pushReal": bool(celular_destino(env, "")) if env.get("PAGOS_PROVEEDOR") == "pey" else True,
            "avisoPrivacidad": AVISO_PRIVACIDAD,
            "ntfy": None,  # hito 2
            "webhookConfigurado": bool(env.get("CODI_WEBHOOK_SECRET") or env.get("PEY_WEBHOOK_SECRET_TEST")),
            "flowConfigurado": False,  # hito 2
            "contactos": [{"id": c["id"], "nombre": c["nombre"], "celular": enmascarar_celular(c["celular"])}
                          for c in CONTACTOS_DEMO],
            "facturacion": {"proveedor": env.get("FACTURACION_PROVEEDOR") or "mock", "webhookConfigurado": False},
            "agente": None,  # puerta 402 para agentes: hito 2
        }

    def api(self, metodo: str, ruta: str, consulta: dict[str, str], cuerpo: str) -> dict[str, Any]:
        if ruta == "/api/config" and metodo == "GET":
            return respuesta(self.config())
        if ruta == "/api/tablero" and metodo == "GET":
            return respuesta(self.tablero(_escuela(consulta.get("escuela"))).estado())
        if metodo != "POST":
            return respuesta({"error": "Método no permitido"}, 405)
        try:
            body = json.loads(cuerpo) if cuerpo else {}
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}

        if ruta == "/api/activacion":
            return respuesta(responder_banco(str(body.get("texto") or ""), self._monto_prueba()))
        if ruta == "/api/activacion/resultado":
            resultado = body.get("resultado")
            if resultado not in ("pagado", "rechazado", "vencido"):
                raise ErrorHttp(400, "resultado debe ser pagado, rechazado o vencido")
            return respuesta({"mensaje": mensaje_tras_prueba(resultado)})

        escuela = _escuela(body.get("escuela"))
        t = self.tablero(escuela)

        if ruta == "/api/demo/iniciar":
            actual = t.estado()
            return respuesta(actual if actual["leads"] and not body.get("reiniciar") else t.iniciar(escuela))

        if ruta == "/api/leads":
            lead = {"id": "lead-" + str(uuid.uuid4())[:8], "familia": "Familia Demo (tú)",
                    "grado": cuota_segun_modo(self.env)["grado"], "canal": "WhatsApp", "etapa": "informes", "demo": True}
            # El celular es el mismo del chat de WhatsApp; aquí, uno ficticio.
            return respuesta(t.crear_lead_demo(lead, CELULAR_DEMO))

        if ruta == "/api/cobros":
            return respuesta(self._crear_cobro(t, escuela, body))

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
            return respuesta({"webhook": self.entregar_webhook(evento)})

        if ruta == "/api/demo/aceptar":
            self._solo_mock()
            lead = t.lead(str(body.get("leadId") or ""))["lead"]
            if not lead or not lead.get("cobro"):
                raise ErrorHttp(404, "no hay cobro vigente")
            if not esta_vigente(lead["cobro"]):
                raise ErrorHttp(409, "el cobro ya no está vigente")
            evento = PagosCoDiMock().simular_aceptacion(lead["cobro"], {"escuelaId": escuela, "leadId": lead["id"]})
            return respuesta({"webhook": self.entregar_webhook(evento)})

        if ruta.startswith("/api/demo/colegiatura"):
            r = self._colegiaturas(t, escuela, ruta, str(body.get("colegiaturaId") or ""))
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

    def _crear_cobro(self, t: Tablero, escuela: str, body: dict[str, Any]) -> dict[str, Any]:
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
        r = {"cobro": cobro, "beneficiario": beneficiario, "mensaje": mensaje_antes_del_cobro(cobro, beneficiario),
             "avisoPrivacidad": AVISO_PRIVACIDAD}
        if cobro.get("qrString"):
            r["qrSvg"] = qr_svg(cobro["qrString"])
        return r

    def _colegiaturas(self, t: Tablero, escuela: str, ruta: str, id_: str) -> dict[str, Any] | None:
        if self.env.get("PAGOS_PROVEEDOR") != "mock":
            raise ErrorHttp(403, "solo en modo mock")
        if ruta == "/api/demo/colegiaturas":
            # La colegiatura del mes siguiente (hora CDMX), para que todo el calendario quede por delante.
            hoy = datetime.fromtimestamp(self.ahora_ms() / 1000 - 6 * 3600, timezone.utc)
            mes = hoy.month % 12 + 1
            anio = hoy.year + (1 if mes == 1 else 0)
            return respuesta(t.iniciar_colegiaturas(anio, mes))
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
                {"medio": "push", "id": k["id"], "montoMXN": k["montoMXN"], "concepto": k.get("concepto") or "",
                 "referencia": k["referencia"]},
                {"escuelaId": escuela, "colegiaturaId": id_})
            return respuesta({"webhook": self.entregar_webhook(evento)})
        return None


def _escuela(v: Any) -> str:
    e = str(v if v is not None else "")
    if not ESCUELA_RE.match(e):
        raise ErrorHttp(400, "escuela inválida")
    return e


# ───────────────────────── Lambda ─────────────────────────

class EnvLambda(Mapping):
    """Variables de entorno + el secreto de pey en Secrets Manager (`SECRETO_PEY_ARN`, JSON), leído al primer
    uso y guardado mientras viva el contenedor. Mismos nombres que el Worker."""

    SECRETOS = {"CODI_WEBHOOK_SECRET": "webhookSecret", "PEY_API_KEY": "peyApiKey",
                "PEY_BANK_ACCOUNT_ID": "bankAccountId", "PEY_CELULAR_PRUEBA": "celularPrueba"}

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


def _credenciales_plugin() -> Callable[[str], dict[str, str]]:
    sm, cache = None, {}

    def leer(arn: str) -> dict[str, str]:
        nonlocal sm
        if arn not in cache:
            sm = sm or _secrets_manager()
            cache[arn] = json.loads(sm.get_secret_value(SecretId=arn)["SecretString"])
        return cache[arn]

    return leer


# Lo único que la Lambda toma del entorno (lo demás, como las credenciales de AWS, nunca entra a `env`).
VARIABLES = ("PAGOS_PROVEEDOR", "PEY_MONTO_PRUEBA_MXN", "PEY_BENEFICIARIO", "FACTURACION_PROVEEDOR")

_app: App | None = None


def _armar() -> App:  # pragma: no cover — solo en Lambda
    global _app
    if _app is None:
        tabla = TablaDynamo(os.environ["TABLA"])
        base = {k: os.environ[k] for k in VARIABLES if os.environ.get(k)}
        env = EnvLambda({"PAGOS_PROVEEDOR": "mock", **base}, _leer_secreto_pey)
        _app = App(tabla, env, plugin.Servicio(tabla, _credenciales_plugin()))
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
