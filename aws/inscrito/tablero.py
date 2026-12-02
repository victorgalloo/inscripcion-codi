"""Tablero de admisiones de un colegio (en la demo, uno por visitante). Port de `src/tablero.ts`.

En Cloudflare era un Durable Object: un solo hilo por escuela y una alarma. En AWS es esta clase sobre
el almacén de DynamoDB (almacen.py):

- Cada operación lee el tablero, aplica el cambio y lo escribe con condición de versión; si otra Lambda
  escribió en medio, se repite (ver `_transaccion`). Así la conciliación y la idempotencia siguen sin
  carreras, igual que con el Durable Object.
- La alarma (`setAlarm`) se sustituye por el atributo `alarmaEn` del item: lo revisa la Lambda programada
  cada minuto (EventBridge, `api.alarma`) y también cualquier lectura del tablero que encuentre la alarma
  vencida («revisión al leer»: el navegador consulta el tablero cada 1.5 s).
- La limpieza de la demo a las 24 h sin actividad la hace el TTL de DynamoDB; mientras el TTL no corre,
  un tablero vencido se lee como vacío.
- El embudo de adopción (`t["adopcion"]`, una ficha por familia; embudo.py) vive en el mismo item: la respuesta de
  la familia, el cobro de prueba y el siguiente paso del agente se escriben con la misma condición de versión.
  Registrarse activa CoDi en su plan de colegiatura y su sí lo acepta (funciones de agenda_cobranza.py); conciliar
  su primera colegiatura con el sí vigente la pasa a `primer_cobro`.
- Cuando la conciliación marca un lead como pagado (webhook, «aceptar» de la demo o consulta al vencer), el
  agente facturador (facturador.py) timbra la factura DESPUÉS de guardar el pago y la guarda junto al cobro
  (`lead["factura"]`). Un fallo de factura nunca revierte el cobro.
"""

from __future__ import annotations

import json
import logging
import math
import random
import time
from collections.abc import Mapping
from typing import Any, Callable

from .agenda_cobranza import (
    MOTIVO_SIN_COBRO,
    aceptar_cobro_codi,
    activar_codi,
    avanzar,
    concepto_colegiatura,
    ejecutar,
    marcar_pagada,
    nueva_colegiatura,
    pedir_qr,
    proxima_alarma_colegiaturas,
    publica,
    resumen,
    retirar_cobro_codi,
)
from .activacion import responder_consentimiento
from . import embudo
from .cobranza import acepta_push
from .almacen import ALARMA_PENDIENTE, SK_TABLERO, Tabla
from .conciliacion import conciliar, nueva_referencia, numero_texto
from .demo import ESCUELA_DEMO, VIGENCIA_SEGUNDOS, leads_de_ejemplo, planes_de_ejemplo
from .facturacion.fabrica import config_facturador, crear_facturacion
from .facturador import (
    ContextoFacturador,
    aplicar_evento_factura,
    buscar_factura,
    cancelar_factura,
    facturar_lead,
    sustituir_con_datos_fiscales,
)
from .mensajes import mensaje_antes_del_cobro, pesos
from .modo import beneficiario_segun_modo
from .pagos.fabrica import crear_pagos
from .pagos.tipos import validar_politica_cobro
from .vencimiento import poner_cobro_nuevo, proximo_vencimiento, revisar_vencimiento

log = logging.getLogger("inscrito.tablero")

DIA_MS = 24 * 3600 * 1000
REINTENTOS = 8
# Resultados de un pago tras los que su webhook-id queda «visto» (el reintento sale duplicado sin reevaluar).
WEBHOOK_VISTO = ("conciliado", "duplicado", "no_coincide")


def vacio() -> dict[str, Any]:
    return {"escuela": "", "leads": [], "contactos": [], "bitacora": [], "colegiaturas": [], "webhooks": [],
            "celulares": {}, "flowTokens": {}, "adopcion": []}


class ErrorConcurrencia(RuntimeError):
    """Demasiadas escrituras al mismo tiempo sobre el mismo tablero."""


def _redondear(x: float) -> int:
    return math.floor(x + 0.5)  # Math.round de JavaScript


class Tablero:
    def __init__(self, tabla: Tabla, escuela: str, env: Mapping[str, Any],
                 ahora_ms: Callable[[], int] = lambda: int(time.time() * 1000),
                 pagos: Callable[[Mapping[str, Any]], Any] = crear_pagos,
                 azar: Callable[[], float] = random.random,
                 facturacion: Callable[[Mapping[str, Any]], Any] | None = None,
                 esperar: Callable[[int], None] | None = None):
        self.tabla = tabla
        self.escuela = escuela
        self.pk = f"escuela#{escuela}"
        self.env = env
        self.ahora_ms = ahora_ms
        self.crear_pagos = pagos
        self.azar = azar
        # El proveedor de facturación usa el mismo reloj que el tablero; `esperar`, entre reintentos.
        self.crear_facturacion = facturacion or (lambda e: crear_facturacion(e, ahora=lambda: self.ahora_ms() // 1000))
        self.esperar = esperar

    # ───────── storage ─────────

    def _leer(self) -> tuple[dict[str, Any], int | None, int | None]:
        """(tablero, versión leída, alarmaEn)."""
        item = self.tabla.obtener(self.pk, SK_TABLERO)
        if not item:
            return vacio(), None, None
        t = {**vacio(), **json.loads(item["datos"])}
        if self.ahora_ms() >= (t.get("limpiarEn") or 0):
            # El Durable Object se borraba solo a las 24 h sin actividad; aquí lo borra el TTL de
            # DynamoDB, que puede tardar: mientras tanto se lee vacío.
            return vacio(), item["version"], None
        return t, item["version"], item.get("alarmaEn")

    def _guardar(self, t: dict[str, Any], version: int | None, actividad: bool = True) -> bool:
        """Guarda con condición de versión y calcula la alarma: el próximo vencimiento de cobro o paso de
        cobranza. La limpieza (24 h sin actividad) va en el TTL."""
        ahora = self.ahora_ms()
        t["bitacora"] = t["bitacora"][-30:]
        t["webhooks"] = t["webhooks"][-200:]
        t["contactos"] = t["contactos"][-20:]
        if len(t["flowTokens"]) > 50:
            t["flowTokens"] = dict(list(t["flowTokens"].items())[-50:])
        if actividad or not t.get("limpiarEn"):
            t["limpiarEn"] = ahora + DIA_MS
        vence = proximo_vencimiento([*t["leads"], *t["contactos"]])
        paso = proxima_alarma_colegiaturas(t["colegiaturas"], ahora // 1000)
        candidatos = [x for x in (vence, paso) if x is not None]
        item: dict[str, Any] = {
            "pk": self.pk, "sk": SK_TABLERO, "datos": json.dumps(t, ensure_ascii=False, allow_nan=False, default=str),
            "version": (version or 0) + 1, "ttl": t["limpiarEn"] // 1000 + 3600,
        }
        if candidatos:
            siguiente = min(candidatos)
            if siguiente * 1000 <= ahora:
                siguiente = ahora // 1000 + 60  # ya venció y la consulta falló: reintenta en 1 min
            item.update(alarma=ALARMA_PENDIENTE, alarmaEn=siguiente)
        return self.tabla.poner_si_version(item, version)

    def _transaccion(self, fn: Callable[[dict[str, Any]], tuple[Any, bool]], actividad: bool = True) -> Any:
        """Lee, aplica `fn(t) → (resultado, ¿guardar?)` y escribe si la versión no cambió; si cambió, repite.
        `fn` debe poder repetirse: los cobros CoDi que manda se memorizan (ver `_ejecutor_cobranza`)."""
        for _ in range(REINTENTOS):
            t, version, _alarma = self._leer()
            resultado, guardar = fn(t)
            if not guardar or self._guardar(t, version, actividad):
                return resultado
            time.sleep(0.02 * random.random())
        raise ErrorConcurrencia("El tablero cambió demasiadas veces seguidas; intenta de nuevo")

    def _anotar(self, t: dict[str, Any], tipo: str, texto: str, ok: bool) -> None:
        t["bitacora"].append({"en": self.ahora_ms(), "tipo": tipo, "texto": texto, "ok": ok})

    # ───────── alarma ─────────

    def alarma(self) -> None:
        """Lo que hacía `alarm()` del Durable Object: revisa cobros vencidos sin webhook y corre los pasos
        de las colegiaturas reales. Un tablero sin escuela o vencido se borra."""
        t, _, _ = self._leer()
        if not t["escuela"]:
            self.tabla.borrar(self.pk, SK_TABLERO)
            return
        cache: dict[Any, Any] = {}
        por_facturar: list[str] = []

        def fn(t: dict[str, Any]):
            por_facturar.clear()
            if not t["escuela"]:
                return None, False
            self._revisar_vencidos(t, por_facturar=por_facturar)
            self._correr_colegiaturas(t, cache)
            return None, True

        self._transaccion(fn, actividad=False)
        self._facturar_varios(por_facturar)

    def alarma_si_toca(self) -> None:
        """Revisión al leer: si la alarma ya llegó, se corre antes de responder."""
        item = self.tabla.obtener(self.pk, SK_TABLERO)
        if item and item.get("alarmaEn") is not None and item["alarmaEn"] * 1000 <= self.ahora_ms():
            self.alarma()

    def _revisar_vencidos(self, t: dict[str, Any], solo_lead: str | None = None,
                          por_facturar: list[str] | None = None) -> list[dict[str, Any]]:
        """Revisa los cobros vencidos (o solo el de un lead). Los leads que encuentra pagados van a
        `por_facturar`: se facturan después de guardar."""
        resultados = []
        for lista in ("leads", "contactos"):
            resultados += self._revisar_lista(t, lista, solo_lead, por_facturar if por_facturar is not None else [])
        return resultados

    def _revisar_lista(self, t: dict[str, Any], lista: str, solo_lead: str | None,
                       por_facturar: list[str]) -> list[dict[str, Any]]:
        pagos = self.crear_pagos(self.env)
        ahora = self.ahora_ms() // 1000
        resultados = []
        for lead in list(t[lista]):
            if solo_lead and lead["id"] != solo_lead:
                continue
            r = revisar_vencimiento(lead, pagos, ahora)
            resultados.append(r)
            if r["tipo"] == "sin_cambio":
                continue
            c = lead["cobro"]
            consulta = "GET /transaction/{id}" if c["medio"] == "push" else "GET /transaction/codi/qr/{id}"
            if r["tipo"] == "vencido":
                t[lista] = [r["lead"] if l["id"] == lead["id"] else l for l in t[lista]]
                self._anotar(t, "vencimiento",
                             f"Cobro ref {c['referencia']} venció sin webhook · {consulta} → PENDING · vencido o rechazado", False)
            elif r["tipo"] == "pagado_sin_webhook":
                res = conciliar(t[lista], r["pago"], self.ahora_ms())
                t[lista] = res["leads"]
                tipo = res["resultado"]["tipo"]
                if tipo == "conciliado" and lista == "leads":
                    por_facturar.append(res["resultado"]["leadId"])
                self._anotar(t, "vencimiento", f"Cobro ref {c['referencia']} · {consulta} → PAID sin webhook · {tipo}",
                             tipo == "conciliado")
            else:
                log.warning("No se pudo consultar el cobro vencido %s: %s", lead["id"], r["error"])
                self._anotar(t, "vencimiento", f"No se pudo consultar el cobro ref {c['referencia']}: {r['error']}", False)
        return resultados

    # ───────── lectura ─────────

    def _publico(self, t: dict[str, Any]) -> dict[str, Any]:
        return {"escuela": t["escuela"], "leads": t["leads"], "contactos": t["contactos"], "bitacora": t["bitacora"],
                "colegiaturas": [publica(c) for c in t["colegiaturas"]], "cobranza": resumen(t["colegiaturas"]),
                "adopcion": self._adopcion_publica(t)}

    @staticmethod
    def _adopcion_publica(t: dict[str, Any]) -> dict[str, Any]:
        return {"embudo": embudo.embudo(t["adopcion"]), "familias": [embudo.publica(f) for f in t["adopcion"]]}

    def estado(self) -> dict[str, Any]:
        self.alarma_si_toca()
        return self._publico(self._leer()[0])

    def datos(self) -> dict[str, Any]:
        """El tablero tal como se guarda (corre la alarma si ya tocaba, igual que `estado`). Lo usa equipo.py, que
        decide qué sale al navegador: aquí no se filtra nada."""
        self.alarma_si_toca()
        return self._leer()[0]

    def lead(self, lead_id: str) -> dict[str, Any]:
        t = self._leer()[0]
        return {"lead": next((l for l in t["leads"] if l["id"] == lead_id), None),
                "celular": t["celulares"].get(lead_id), "leads": t["leads"]}

    def cobro_contacto(self, id_: str) -> dict[str, Any] | None:
        return next((c for c in self._leer()[0]["contactos"] if c["id"] == id_), None)

    def todos_los_cobros(self) -> list[dict[str, Any]]:
        """Todas las referencias usadas (leads y contactos): una referencia nunca se repite."""
        t = self._leer()[0]
        return [*t["leads"], *t["contactos"]]

    # ───────── tablero de admisiones ─────────

    def iniciar(self, escuela: str) -> dict[str, Any]:
        """Reinicia el tablero, pero conserva lo del modo «Cobrar a un contacto» y el embudo de adopción: el Flow
        (o las familias de la pestaña «Adopción») pueden haberse pedido antes de que la página termine de iniciar."""
        def fn(previo: dict[str, Any]):
            t = {**vacio(), "escuela": escuela, "leads": leads_de_ejemplo(), "contactos": previo["contactos"],
                 "flowTokens": previo["flowTokens"], "webhooks": previo["webhooks"], "adopcion": previo["adopcion"],
                 "bitacora": [e for e in previo["bitacora"] if e["tipo"] in ("whatsapp", "cobro")]}
            previo.clear()
            previo.update(t)
            return self._publico(previo), True

        return self._transaccion(fn)

    def crear_lead_demo(self, lead: dict[str, Any], celular: str, escuela: str | None = None) -> dict[str, Any]:
        def fn(t: dict[str, Any]):
            if escuela and not t["escuela"]:
                t["escuela"] = escuela
                if not t["leads"]:
                    t["leads"] = leads_de_ejemplo()
            t["leads"] = [lead, *(l for l in t["leads"] if l["id"] != lead["id"])]
            t["celulares"][lead["id"]] = celular
            self._anotar(t, "crm", f"Nuevo lead por WhatsApp: {lead['familia']}", True)
            return lead, True

        return self._transaccion(fn)

    def mover_a(self, lead_id: str, etapa: str) -> None:
        def fn(t: dict[str, Any]):
            t["leads"] = [{**l, "etapa": etapa} if l["id"] == lead_id else l for l in t["leads"]]
            return None, True

        self._transaccion(fn)

    def guardar_cobro(self, lead_id: str, cobro: dict[str, Any]) -> None:
        """Guarda un cobro NUEVO. El anterior (si había) pasa al historial; nunca se reutiliza."""
        def fn(t: dict[str, Any]):
            t["leads"] = [poner_cobro_nuevo(l, cobro) if l["id"] == lead_id else l for l in t["leads"]]
            como = f"push CoDi a {cobro.get('celular')}" if cobro["medio"] == "push" else "QR CoDi en el chat"
            mins = _redondear((cobro["expiraEn"] * 1000 - self.ahora_ms()) / 60000)
            self._anotar(t, "cobro", f"Mensaje de Cobro nuevo ({como}) · ref {cobro['referencia']} · vence en {mins} min", True)
            return None, True

        self._transaccion(fn)

    def vencer_ahora(self, lead_id: str) -> dict[str, Any]:
        """SOLO DEMO: simula que ya pasó la vigencia (adelanta el reloj del cobro) y corre la MISMA revisión
        que la alarma: consulta al proveedor y marca «vencido o rechazado»."""
        por_facturar: list[str] = []

        def fn(t: dict[str, Any]):
            por_facturar.clear()
            ahora = self.ahora_ms() // 1000
            t["leads"] = [{**l, "cobro": {**l["cobro"], "expiraEn": min(l["cobro"]["expiraEn"], ahora)}}
                          if l["id"] == lead_id and l.get("cobro") else l for l in t["leads"]]
            rs = self._revisar_vencidos(t, lead_id, por_facturar)
            tipo = rs[0]["tipo"] if rs else "sin_cambio"
            return {"resultado": tipo, "lead": next((l for l in t["leads"] if l["id"] == lead_id), None)}, True

        r = self._transaccion(fn)
        if self._facturar_varios(por_facturar):
            r["lead"] = self.lead(lead_id)["lead"]
        return r if r["lead"] is not None else {"resultado": r["resultado"]}

    def aplicar_pago(self, webhook_id: str, pago: dict[str, Any]) -> dict[str, Any]:
        """Aplica un pago verificado. Idempotente por webhook-id y por transacción (y, en DynamoDB, por la
        escritura condicional: dos webhooks simultáneos no concilian dos veces)."""
        if (pago.get("metadatos") or {}).get("colegiaturaId"):
            return self._aplicar_pago_colegiatura(webhook_id, pago)
        # Los cobros del WhatsApp Flow traen cobroContactoId en los metadatos; los de inscripción, leadId.
        lista = "contactos" if pago["metadatos"].get("cobroContactoId") else "leads"

        def fn(t: dict[str, Any]):
            if webhook_id in t["webhooks"]:
                lead = next((l for l in t[lista] if (l.get("pago") or {}).get("transaccionId") == pago["transaccionId"]), None)
                return {"resultado": {"tipo": "duplicado", "leadId": lead["id"] if lead else ""}, "lead": lead}, False
            res = conciliar(t[lista], pago, self.ahora_ms())
            t[lista] = res["leads"]
            resultado = res["resultado"]
            # Sin cobro que coincida NO se guarda el webhook-id: pudo llegar antes de que el cobro quedara
            # guardado, y el reintento de pey (mismo webhook-id) tiene que volver a conciliar.
            if resultado["tipo"] in WEBHOOK_VISTO:
                t["webhooks"].append(webhook_id)
            evento = "codi.pn.payment_received" if pago["medio"] == "push" else "codi.qr.payment_received"
            tipo = resultado["tipo"]
            if tipo == "conciliado":
                destino = "Inscrito · Pagado" if lista == "leads" else "cobro a contacto pagado"
                texto = f"Webhook {evento} · firma ✓ · monto y ref ✓ · conciliado → {destino}"
            elif tipo == "duplicado":
                texto = f"Webhook {evento} repetido · ignorado"
            elif tipo == "no_coincide":
                r, e = resultado["recibido"], resultado["esperado"]
                texto = (f"Webhook {evento} · firma ✓ · RECHAZADO ({resultado['motivo']}): {numero_texto(r['montoMXN'])} "
                         f"ref {r['referencia']} ≠ {numero_texto(e['montoMXN'])} ref {e['referencia']} → revisión")
                log.warning("Pago CoDi no coincide con el cobro %s", json.dumps({"webhookId": webhook_id, **resultado}, default=str))
            else:
                texto = f"Webhook {evento} · sin cobro que coincida"
                log.warning("Pago CoDi sin cobro %s", json.dumps({"webhookId": webhook_id, "referencia": pago["referencia"],
                                                                   "montoMXN": pago["montoMXN"]}, default=str))
            self._anotar(t, "webhook", texto, tipo == "conciliado")
            lead_id = resultado.get("leadId")
            return {"resultado": resultado, "lead": next((l for l in t[lista] if l["id"] == lead_id), None)}, True

        r = self._transaccion(fn)
        # El pago ya quedó guardado: la factura va después y nunca lo revierte (un pago = una factura).
        if r["resultado"]["tipo"] == "conciliado" and lista == "leads":
            factura = self._facturar_sin_romper(r["resultado"]["leadId"])
            r["lead"] = self.lead(r["resultado"]["leadId"])["lead"]
            if factura:
                r["factura"] = factura
        return r if r["lead"] is not None else {k: v for k, v in r.items() if k != "lead"}

    def anotar(self, tipo: str, texto: str, ok: bool) -> None:
        def fn(t: dict[str, Any]):
            self._anotar(t, tipo, texto, ok)
            return None, True

        self._transaccion(fn)

    # ───────── agente de cobranza (colegiatura del mes) ─────────

    def _ejecutor_cobranza(self, t: dict[str, Any], cache: dict[Any, Any]):
        """Un paso que cobra manda un push CoDi NUEVO (solo si la familia lo aceptó: lo decide agenda_cobranza),
        o un QR cuando la familia lo pide. `cache` guarda el cobro ya mandado por (colegiatura, paso, medio): si la
        escritura condicional obliga a repetir, no se manda otro. El `aviso` (quién cobra, cuánto, concepto,
        referencia y vigencia) va en el WhatsApp del paso."""
        tablero = self
        beneficiario = beneficiario_segun_modo(self.env)

        def emitir(c: dict[str, Any], paso: dict[str, Any], monto_mxn: float, medio: str) -> tuple[str, dict[str, Any], str]:
            # Con pey real el monto y el celular salen de la configuración de prueba: eso se conecta
            # cuando haya un colegio real. Hoy el agente de cobranza corre en mock.
            if tablero.env.get("PAGOS_PROVEEDOR") != "mock":
                raise RuntimeError("el agente de cobranza corre solo en modo mock por ahora")
            llave = (c["id"], paso["tipo"], medio)
            if llave not in cache:
                referencia = nueva_referencia([*t["leads"], *t["contactos"]], tablero.azar,
                                              [k["referencia"] for x in t["colegiaturas"] for k in x["cobros"]])
                concepto = concepto_colegiatura(c)
                solicitud = {"montoMXN": monto_mxn, "concepto": concepto, "referencia": referencia,
                             "vigenciaSegundos": VIGENCIA_SEGUNDOS,
                             "metadatos": {"escuelaId": t["escuela"], "colegiaturaId": c["id"]}}
                validar_politica_cobro(solicitud, monto_mxn, [c["plan"]["alumno"]])
                pagos = tablero.crear_pagos(tablero.env)
                cobro = (pagos.crear_cobro_push(c["plan"]["celular"], solicitud) if medio == "push"
                         else pagos.crear_cobro_qr(solicitud))
                cache[llave] = (referencia, {**cobro, "medio": medio}, concepto)
            return cache[llave]

        def aviso(c: dict[str, Any], paso: dict[str, Any], cobro: dict[str, Any]) -> str:
            # En la demo el reloj de la colegiatura es simulado: la vigencia se cuenta desde ese reloj.
            if c.get("demo"):
                cobro = {**cobro, "expiraEn": max(paso["en"], c["reloj"]) + VIGENCIA_SEGUNDOS}
            return mensaje_antes_del_cobro(cobro, beneficiario)

        class Ejecutor:
            def cobrar(self, c: dict[str, Any], paso: dict[str, Any], monto_mxn: float) -> dict[str, Any]:
                referencia, cobro, concepto = emitir(c, paso, monto_mxn, "push")
                tablero._anotar(t, "cobro", f"Agente de cobranza · {paso['tipo']} · push CoDi nuevo a {cobro['celular']} · "
                                            f"{pesos(monto_mxn)} · ref {referencia}", True)
                return {"referencia": referencia, "id": cobro["transaccionId"], "concepto": concepto,
                        "aviso": aviso(c, paso, cobro)}

            def cobrar_qr(self, c: dict[str, Any], paso: dict[str, Any], monto_mxn: float) -> dict[str, Any]:
                referencia, cobro, concepto = emitir(c, paso, monto_mxn, "qr")
                tablero._anotar(t, "cobro", f"Agente de cobranza · {paso['tipo']} · la familia pidió el QR CoDi · "
                                            f"{pesos(monto_mxn)} · ref {referencia} (sin push)", True)
                return {"referencia": referencia, "id": cobro["id"], "concepto": concepto, "qrString": cobro["qrString"],
                        "expiraEn": cobro["expiraEn"], "aviso": aviso(c, paso, cobro)}

        return Ejecutor()

    def _correr_colegiaturas(self, t: dict[str, Any], cache: dict[Any, Any]) -> None:
        """Alarma: corre el paso que toque de cada colegiatura real (las de demo no se mueven solas)."""
        ahora = self.ahora_ms() // 1000
        for i, c in enumerate(list(t["colegiaturas"])):
            if c.get("demo") or c["pagada"]:
                continue
            try:
                r = ejecutar(c, ahora, self._ejecutor_cobranza(t, cache))
                t["colegiaturas"][i] = r["colegiatura"]
                if r.get("paso"):
                    self._anotar_paso(t, r["colegiatura"], r["paso"]["tipo"])
            except Exception as e:  # noqa: BLE001 — un error de una familia no frena a las demás
                self._anotar(t, "cobro", f"Agente de cobranza · error: {e}", False)

    def _anotar_paso(self, t: dict[str, Any], c: dict[str, Any], tipo: str) -> None:
        m = c["mensajes"][-1] if c["mensajes"] else None
        quien = c["plan"]["alumno"]
        escalar = tipo == "escalar_colegio"
        texto = (f"Agente de cobranza · {quien}: sin pago tras {len(c['cobros'])} cobros CoDi y los recordatorios → "
                 "pasa al colegio" if escalar
                 else f"WhatsApp a la familia de {quien} ({tipo}): {m['texto'] if m else ''}")
        self._anotar(t, "crm" if escalar else "whatsapp", texto, not escalar)

    def iniciar_colegiaturas(self, anio: int, mes: int) -> dict[str, Any]:
        """Demo: carga las familias ficticias con la colegiatura del mes."""
        def fn(t: dict[str, Any]):
            t["colegiaturas"] = [{**nueva_colegiatura(p, anio, mes), "demo": True} for p in planes_de_ejemplo()]
            self._alinear_planes(t)
            self._anotar(t, "crm", f"Agente de cobranza · {len(t['colegiaturas'])} colegiaturas de {mes}/{anio} en agenda", True)
            return self._publico(t), True

        return self._transaccion(fn)

    def avanzar_colegiatura(self, id_: str) -> dict[str, Any]:
        """Demo: adelanta el reloj de una colegiatura a su siguiente paso y lo ejecuta."""
        cache: dict[Any, Any] = {}

        def fn(t: dict[str, Any]):
            i = next((k for k, c in enumerate(t["colegiaturas"]) if c["id"] == id_), -1)
            if i < 0:
                return {}, False
            r = avanzar(t["colegiaturas"][i], self._ejecutor_cobranza(t, cache))
            t["colegiaturas"][i] = r["colegiatura"]
            if r.get("paso"):
                self._anotar_paso(t, r["colegiatura"], r["paso"]["tipo"])
            salida = {"colegiatura": publica(r["colegiatura"])}
            if r.get("paso"):
                salida["paso"] = r["paso"]["tipo"]
            return salida, True

        return self._transaccion(fn)

    def activar_codi_colegiatura(self, id_: str) -> dict[str, Any] | None:
        """La familia activó CoDi con la guía del agente de adopción."""
        def fn(t: dict[str, Any]):
            i = next((k for k, c in enumerate(t["colegiaturas"]) if c["id"] == id_), -1)
            if i < 0:
                return None, False
            t["colegiaturas"][i] = activar_codi(t["colegiaturas"][i])
            self._anotar(t, "crm", f"Agente de adopción · la familia de {t['colegiaturas'][i]['plan']['alumno']} ya tiene CoDi", True)
            return publica(t["colegiaturas"][i]), True

        return self._transaccion(fn)

    def _en_colegiatura(self, id_: str, cambio: Callable[[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], Any]]) -> Any:
        """Aplica `cambio(t, colegiatura) → (colegiatura nueva, salida)` con escritura condicional. None si no existe."""
        def fn(t: dict[str, Any]):
            i = next((k for k, c in enumerate(t["colegiaturas"]) if c["id"] == id_), -1)
            if i < 0:
                return None, False
            nueva, salida = cambio(t, t["colegiaturas"][i])
            t["colegiaturas"][i] = nueva
            return salida, True

        return self._transaccion(fn)

    def consentimiento_colegiatura(self, id_: str, texto: str) -> dict[str, Any] | None:
        """Lo que contesta la familia a la pregunta del cobro por CoDi (o «ya no quiero el cobro por CoDi» en
        cualquier momento). Solo un «sí» claro con CoDi activo deja `aceptoCobroCodi`; el retiro aplica desde ya."""
        r = responder_consentimiento(texto)
        ahora = self.ahora_ms() // 1000

        def cambio(t: dict[str, Any], c: dict[str, Any]):
            quien = c["plan"]["alumno"]
            if r["consentimiento"] == "si":
                if not c["plan"].get("codiActivo"):
                    raise ValueError("primero hay que activar CoDi")
                c = aceptar_cobro_codi(c, ahora)
                self._anotar(t, "crm", f"Consentimiento · la familia de {quien} aceptó recibir la colegiatura por CoDi", True)
            elif r["consentimiento"] in ("no", "retira"):
                c = retirar_cobro_codi(c, ahora) if c["plan"].get("aceptoCobroCodi") else c
                self._anotar(t, "crm", f"Consentimiento · la familia de {quien} no quiere el cobro por CoDi: "
                                       "sin push, solo mensajes", True)
            c = {**c, "mensajes": [*c["mensajes"], {"tipo": "consentimiento", "en": c["reloj"], "texto": r["mensaje"],
                                                    "medios": ["whatsapp"]}]}
            self._reflejar_consentimiento(t, c, ahora)
            return c, {"colegiatura": publica(c), **r}

        return self._en_colegiatura(id_, cambio)

    def qr_colegiatura(self, id_: str) -> dict[str, Any] | None:
        """La familia pidió el QR (contestó «QR»): un QR CoDi nuevo para el último paso que cobra. Nunca push."""
        cache: dict[Any, Any] = {}

        def cambio(t: dict[str, Any], c: dict[str, Any]):
            r = pedir_qr(c, self._ejecutor_cobranza(t, cache))
            return r["colegiatura"], {"colegiatura": publica(r["colegiatura"]), "cobro": r["cobro"]}

        return self._en_colegiatura(id_, cambio)

    def ultimo_cobro_colegiatura(self, id_: str) -> dict[str, Any] | None:
        """Demo: el último cobro de la colegiatura (para simular que la familia lo acepta)."""
        c = next((x for x in self._leer()[0]["colegiaturas"] if x["id"] == id_), None)
        return {"pagada": c["pagada"], "cobro": c["cobros"][-1] if c["cobros"] else None} if c else None

    def _aplicar_pago_colegiatura(self, webhook_id: str, pago: dict[str, Any]) -> dict[str, Any]:
        id_ = pago["metadatos"]["colegiaturaId"]
        evento = "codi.pn.payment_received" if pago["medio"] == "push" else "codi.qr.payment_received"

        def fn(t: dict[str, Any]):
            if webhook_id in t["webhooks"]:
                return {"resultado": {"tipo": "duplicado", "leadId": id_}}, False
            i = next((k for k, c in enumerate(t["colegiaturas"]) if c["id"] == id_), -1)
            if i < 0:
                self._anotar(t, "webhook", f"Webhook {evento} · colegiatura desconocida", False)
                return {"resultado": {"tipo": "sin_cobro"}}, True
            r = marcar_pagada(t["colegiaturas"][i], pago["referencia"], pago["montoMXN"], pago["pagadoEn"])
            # Una referencia que aún no está entre los cobros de la colegiatura es «sin cobro»: el push pudo
            # pagarse antes de que su cobro quedara guardado. Ese webhook-id no se guarda (el reintento concilia).
            if r.get("motivo") != MOTIVO_SIN_COBRO:
                t["webhooks"].append(webhook_id)
            if r["tipo"] == "no_coincide":
                self._anotar(t, "webhook", f"Webhook {evento} · firma ✓ · colegiatura RECHAZADO ({r['motivo']}) → revisión", False)
                cobros = t["colegiaturas"][i]["cobros"]
                esperado = cobros[-1] if cobros else {}
                return {"resultado": {
                    "tipo": "no_coincide", "leadId": id_, "motivo": r["motivo"],
                    "esperado": {"montoMXN": esperado.get("montoMXN", 0), "referencia": esperado.get("referencia", "")},
                    "recibido": {"montoMXN": pago["montoMXN"], "referencia": pago["referencia"]},
                }}, True
            t["colegiaturas"][i] = r["colegiatura"]
            if r["tipo"] == "conciliado":
                col = r["colegiatura"]
                self._anotar(t, "webhook",
                             f"Webhook {evento} · firma ✓ · colegiatura de {col['plan']['alumno']} pagada "
                             f"({pesos(pago['montoMXN'])}, {col['pagadaCon']}) · el agente deja de cobrar", True)
                self._primer_cobro(t, col)
            return {"resultado": {"tipo": r["tipo"], "leadId": id_}}, True

        return self._transaccion(fn)

    # ───────── embudo de adopción (embudo.py) ─────────

    @staticmethod
    def _i_ficha(t: dict[str, Any], familia_id: str) -> int:
        return next((k for k, f in enumerate(t["adopcion"]) if f["familiaId"] == familia_id), -1)

    @staticmethod
    def _i_colegiatura(t: dict[str, Any], familia_id: str) -> int:
        return next((k for k, c in enumerate(t["colegiaturas"]) if c["plan"]["familiaId"] == familia_id), -1)

    def _alinear_planes(self, t: dict[str, Any]) -> None:
        """Planes de colegiatura de las familias que ya se registraron en el embudo: CoDi activo y, si ya contestó, su
        sí o su no (activar_codi / aceptar_cobro_codi / retirar_cobro_codi del hito «reglas»)."""
        ahora = self.ahora_ms() // 1000
        for f in t["adopcion"]:
            k = self._i_colegiatura(t, f["familiaId"])
            if k < 0 or f.get("etapa") not in ("registrada", "primer_cobro"):
                continue
            c = t["colegiaturas"][k]
            if not c["plan"].get("codiActivo"):
                c = activar_codi(c)
            if f.get("consentimientoEn") is not None or f.get("aceptoCobroCodi") is not None:
                if f.get("aceptoCobroCodi") and not c["plan"].get("aceptoCobroCodi"):
                    c = aceptar_cobro_codi(c, f.get("consentimientoEn") or ahora)
                elif not f.get("aceptoCobroCodi") and c["plan"].get("aceptoCobroCodi"):
                    c = retirar_cobro_codi(c, f.get("consentimientoEn") or ahora)
            t["colegiaturas"][k] = c

    def _reflejar_consentimiento(self, t: dict[str, Any], c: dict[str, Any], ahora: int) -> None:
        """El sí (o su retiro) dado en Colegiaturas se ve también en la ficha de adopción."""
        k = self._i_ficha(t, c["plan"]["familiaId"])
        if k >= 0 and t["adopcion"][k].get("etapa") in ("registrada", "primer_cobro"):
            t["adopcion"][k] = {**t["adopcion"][k], "aceptoCobroCodi": c["plan"].get("aceptoCobroCodi") is True,
                                "pregunta": None, "consentimientoEn": ahora}

    def _primer_cobro(self, t: dict[str, Any], col: dict[str, Any]) -> None:
        """Se concilió una colegiatura: si es la primera de una familia registrada que aceptó el cobro por CoDi."""
        k = self._i_ficha(t, col["plan"]["familiaId"])
        if k < 0:
            return
        f = embudo.primer_cobro(t["adopcion"][k], acepta_push(col["plan"]), self.ahora_ms() // 1000)
        if f["etapa"] != t["adopcion"][k]["etapa"]:
            self._anotar(t, "crm", f"Agente de adopción · {f['familia']}: primera colegiatura pagada con CoDi", True)
        t["adopcion"][k] = f

    def _con_ficha(self, familia_id: str, cambio: Callable[[dict[str, Any], dict[str, Any], int], tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any] | None:
        """Aplica `cambio(t, ficha, ahora) → (ficha nueva, salida)` con escritura condicional. None si no existe."""
        def fn(t: dict[str, Any]):
            k = self._i_ficha(t, familia_id)
            if k < 0:
                return None, False
            ahora = self.ahora_ms() // 1000
            f, salida = cambio(t, t["adopcion"][k], ahora)
            t["adopcion"][k] = f
            return {**salida, "ficha": embudo.publica(f), "embudo": embudo.embudo(t["adopcion"])}, True

        return self._transaccion(fn)

    def iniciar_adopcion(self, anio: int, mes: int, atender: embudo.Atender) -> dict[str, Any]:
        """Demo: carga las 6 familias ficticias del embudo y, con ellas, las colegiaturas del mes (Navarro, Ibarra y
        Salas usan la misma ficha y su plan)."""
        def fn(t: dict[str, Any]):
            t["escuela"] = t["escuela"] or self.escuela
            t["adopcion"] = embudo.fichas_de_ejemplo(self.ahora_ms() // 1000, ESCUELA_DEMO["nombre"], atender)
            t["colegiaturas"] = [{**nueva_colegiatura(p, anio, mes), "demo": True} for p in planes_de_ejemplo()]
            self._alinear_planes(t)
            self._anotar(t, "crm", f"Agente de adopción · {len(t['adopcion'])} familias de ejemplo en el embudo", True)
            return self._adopcion_publica(t), True

        return self._transaccion(fn)

    def respuesta_adopcion(self, familia_id: str, texto: str, atender: embudo.Atender) -> dict[str, Any] | None:
        """Lo que contesta la familia por WhatsApp. `atender` (reglas, Grok o plantilla) se llama una sola vez aunque
        la escritura condicional obligue a repetir: así no se gasta dos veces en el modelo."""
        memo: dict[str, Any] = {}

        def una_vez(tx: str, banco: str | None) -> dict[str, Any]:
            if "r" not in memo:
                memo["r"] = atender(tx, banco)
            return memo["r"]

        def cambio(t: dict[str, Any], f: dict[str, Any], ahora: int):
            f, salida = embudo.responder(f, texto, ahora, una_vez)
            k = self._i_colegiatura(t, f["familiaId"])
            c = salida.get("consentimiento")
            if c and k >= 0:
                col = t["colegiaturas"][k]
                if c == "si" and col["plan"].get("codiActivo"):
                    t["colegiaturas"][k] = aceptar_cobro_codi(col, ahora)
                elif c in ("no", "retira") and col["plan"].get("aceptoCobroCodi"):
                    t["colegiaturas"][k] = retirar_cobro_codi(col, ahora)
            if c:
                self._anotar(t, "crm", f"Agente de adopción · {f['familia']} "
                                       f"{'aceptó' if c == 'si' else 'no quiere'} el cobro por CoDi", True)
            elif f["etapa"] == "no_quiere" and salida["paso"] == "no_quiere":
                self._anotar(t, "crm", f"Agente de adopción · {f['familia']} no quiere CoDi: sale del seguimiento", True)
            return f, salida

        return self._con_ficha(familia_id, cambio)

    def prueba_adopcion(self, familia_id: str, resultado: str) -> dict[str, Any] | None:
        """Resultado del cobro de prueba. Pagado: registrada y su plan de colegiatura con CoDi activo (sin el sí: ese
        llega con su respuesta a la pregunta). ValueError si no tiene cobro de prueba pendiente."""
        def cambio(t: dict[str, Any], f: dict[str, Any], ahora: int):
            f, salida = embudo.resultado_prueba(f, resultado, ahora)
            if resultado == "pagado":
                k = self._i_colegiatura(t, f["familiaId"])
                if k >= 0 and not t["colegiaturas"][k]["plan"].get("codiActivo"):
                    t["colegiaturas"][k] = activar_codi(t["colegiaturas"][k])
                self._anotar(t, "crm", f"Agente de adopción · {f['familia']} pagó el cobro de prueba: registrada en CoDi", True)
            return f, salida

        return self._con_ficha(familia_id, cambio)

    def avanzar_adopcion(self, familia_id: str) -> dict[str, Any] | None:
        """Demo: el siguiente paso del agente con esa familia (como el reloj a mano de Colegiaturas)."""
        def cambio(t: dict[str, Any], f: dict[str, Any], ahora: int):
            return embudo.avanzar(f, ahora)

        return self._con_ficha(familia_id, cambio)

    # ───────── agente facturador ─────────

    def _contexto_facturador(self) -> ContextoFacturador:
        return ContextoFacturador(repo=_RepoTablero(self), facturacion=self.crear_facturacion(self.env),
                                  config=config_facturador(self.env), escuela_id=self._leer()[0]["escuela"] or self.escuela,
                                  esperar=self.esperar, ahora=lambda: self.ahora_ms() // 1000)

    def _facturar_sin_romper(self, lead_id: str) -> dict[str, Any] | None:
        """Factura tras conciliar. Un error de configuración o del proveedor NUNCA revierte el cobro."""
        try:
            return facturar_lead(self._contexto_facturador(), lead_id)
        except Exception as e:  # noqa: BLE001
            log.warning("No se pudo facturar el pago %s: %s", lead_id, e)
            self.anotar("factura", f"No se pudo facturar: {e}", False)
            return None

    def _facturar_varios(self, ids: list[str]) -> bool:
        for id_ in ids:
            self._facturar_sin_romper(id_)
        return bool(ids)

    def facturar(self, lead_id: str, datos_fiscales: dict[str, str] | None = None, iedu: dict[str, Any] | None = None,
                 reintentar: bool = False) -> dict[str, Any]:
        return facturar_lead(self._contexto_facturador(), lead_id, datos_fiscales=datos_fiscales, iedu=iedu,
                             reintentar=reintentar)

    def sustituir_factura(self, lead_id: str, datos: dict[str, str], iedu: dict[str, Any] | None = None) -> dict[str, Any]:
        return sustituir_con_datos_fiscales(self._contexto_facturador(), lead_id, datos, iedu)

    def cancelar_factura(self, id_: str, c: dict[str, Any]) -> dict[str, Any] | None:
        return cancelar_factura(self._contexto_facturador(), id_, c)

    def factura(self, id_: str) -> dict[str, Any] | None:
        h = buscar_factura(self._leer()[0]["leads"], id_)
        return {"leadId": h["lead"]["id"], "factura": h["factura"], "registro": h["lead"]["factura"]} if h else None

    def evento_factura(self, webhook_id: str, evento: dict[str, Any]) -> dict[str, Any]:
        """Webhook del proveedor de facturación. Idempotente por webhook-id."""
        def fn(t: dict[str, Any]):
            if webhook_id in t["webhooks"]:
                return True, False
            t["webhooks"].append(webhook_id)
            return False, True

        if self._transaccion(fn):
            return {"tipo": "duplicado"}
        return aplicar_evento_factura(_RepoTablero(self), evento)

    # ───────── modo «Cobrar a un contacto» (WhatsApp Flow) ─────────

    def emitir_flow_token(self, token: str, escuela: str) -> None:
        """El bot mandó el mensaje de Flow con este flow_token (en producción: Cloud API, type interactive/flow)."""
        def fn(t: dict[str, Any]):
            # Por si el Flow se pidió antes de iniciar la demo (la alarma borra tableros sin escuela).
            t["escuela"] = t["escuela"] or escuela
            t["flowTokens"][token] = "emitido"
            self._anotar(t, "whatsapp", f"WhatsApp · el bot mandó el Flow «Cobrar con CoDi» (flow_token …{token[-6:]})", True)
            return None, True

        self._transaccion(fn)

    def reservar_flow_token(self, token: str) -> str:
        """Aparta el flow_token antes de mandar el push: un doble envío del formulario no cobra dos veces.
        En DynamoDB la escritura condicional hace que solo una de dos Lambdas simultáneas lo aparte."""
        def fn(t: dict[str, Any]):
            e = t["flowTokens"].get(token)
            if not e:
                return "invalido", False
            if e != "emitido":
                return "usado", False
            t["flowTokens"][token] = "reservado"
            return "ok", True

        return self._transaccion(fn)

    def liberar_flow_token(self, token: str) -> None:
        def fn(t: dict[str, Any]):
            if t["flowTokens"].get(token) == "reservado":
                t["flowTokens"][token] = "emitido"
            return None, True

        self._transaccion(fn)

    def estado_flow_token(self, token: str) -> str | None:
        return self._leer()[0]["flowTokens"].get(token)

    def guardar_cobro_contacto(self, cc: dict[str, Any], texto: str) -> None:
        def fn(t: dict[str, Any]):
            t["contactos"] = [cc, *(c for c in t["contactos"] if c["id"] != cc["id"])]
            t["flowTokens"][cc["flowToken"]] = "usado"
            self._anotar(t, "cobro", texto, True)
            return None, True

        self._transaccion(fn)


class _RepoTablero:
    """El repo del agente facturador sobre el tablero (cada escritura, condicional a la versión)."""

    def __init__(self, tablero: Tablero):
        self._t = tablero

    def leads(self) -> list[dict[str, Any]]:
        return self._t._leer()[0]["leads"]

    def guardar_registro(self, lead_id: str, registro: dict[str, Any]) -> None:
        def fn(t: dict[str, Any]):
            t["leads"] = [{**l, "factura": registro} if l["id"] == lead_id else l for l in t["leads"]]
            return None, True

        self._t._transaccion(fn)

    def anotar(self, texto: str, ok: bool) -> None:
        self._t.anotar("factura", texto, ok)
