"""El tablero sobre DynamoDB (almacen.py + tablero.py): lo que el Durable Object daba por ser de un solo hilo
(idempotencia y conciliación sin carreras) y lo que hacía su alarma (vencimientos y limpieza)."""

import json
import sys
import types
import unittest

from _base import PeyFalso  # noqa: F401 — agrega aws/ al path
from inscrito.almacen import SK_TABLERO, TablaDynamo, TablaMemoria
from inscrito.pagos.mock import PagosCoDiMock
from inscrito.tablero import Tablero

ESCUELA = "demo-abcdefgh"
AHORA_MS = 1_800_000_000_000
LEAD = {"id": "lead-1", "familia": "Familia Demo (tú)", "grado": "1° primaria", "canal": "WhatsApp", "etapa": "informes"}
ENV = {"PAGOS_PROVEEDOR": "mock"}


class Reloj:
    def __init__(self, ms=AHORA_MS):
        self.ms = ms

    def __call__(self):
        return self.ms


class TablaConIntruso(TablaMemoria):
    """Antes de la primera escritura condicional corre `intruso()`: otra Lambda que escribe en medio."""

    def __init__(self):
        super().__init__()
        self.intruso = None
        self.fallidas = 0

    def poner_si_version(self, item, version_leida):
        if self.intruso:
            intruso, self.intruso = self.intruso, None
            intruso()
        ok = super().poner_si_version(item, version_leida)
        self.fallidas += not ok
        return ok


def cobro_push(reloj, referencia="1234567", vigencia=1800):
    return {"proveedor": "mock", "celular": "•• •••• ••42", "transaccionId": "01TX", "folioCodi": "1" * 20,
            "montoMXN": 4850, "concepto": "Inscripcion", "referencia": referencia,
            "expiraEn": reloj() // 1000 + vigencia, "medio": "push", "id": "01TX", "creadoEn": reloj()}


def pago(referencia="1234567", monto=4850):
    return {"medio": "push", "transaccionId": "01TX", "montoMXN": monto, "referencia": referencia,
            "concepto": "Inscripcion", "pagadoEn": 1, "metadatos": {"escuelaId": ESCUELA, "leadId": "lead-1"}}


def armar(tabla=None, reloj=None, pagos=None):
    tabla, reloj = tabla or TablaMemoria(), reloj or Reloj()
    t = Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj, **({"pagos": pagos} if pagos else {}))
    t.iniciar(ESCUELA)
    t.crear_lead_demo(dict(LEAD), "0000000042")
    t.guardar_cobro("lead-1", cobro_push(reloj))
    return t, tabla, reloj


class PruebasTablero(unittest.TestCase):
    def test_el_celular_completo_nunca_sale_al_navegador(self):
        t, _, _ = armar()
        self.assertNotIn("0000000042", json.dumps(t.estado(), ensure_ascii=False))
        self.assertEqual(t.lead("lead-1")["celular"], "0000000042")  # pero el servidor sí lo tiene para cobrar

    def test_dos_webhooks_del_mismo_pago_a_la_vez_concilian_una_sola_vez(self):
        tabla = TablaConIntruso()
        t, _, reloj = armar(tabla)
        otra_lambda = Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj)
        segundo = {}
        tabla.intruso = lambda: segundo.update(otra_lambda.aplicar_pago("msg_2", pago()))
        primero = t.aplicar_pago("msg_1", pago())
        self.assertEqual(segundo["resultado"]["tipo"], "conciliado")
        self.assertEqual(primero["resultado"]["tipo"], "duplicado")  # repitió tras perder la escritura condicional
        self.assertEqual(tabla.fallidas, 1)
        bitacora = [e["texto"] for e in t.estado()["bitacora"] if e["tipo"] == "webhook"]
        self.assertEqual(sum("conciliado" in x for x in bitacora), 1)

    def test_el_mismo_webhook_id_a_la_vez_tampoco_duplica(self):
        tabla = TablaConIntruso()
        t, _, reloj = armar(tabla)
        tabla.intruso = lambda: Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj).aplicar_pago("msg_1", pago())
        self.assertEqual(t.aplicar_pago("msg_1", pago())["resultado"]["tipo"], "duplicado")
        self.assertEqual(t.estado()["leads"][0]["etapa"], "pagado")

    def test_un_cobro_de_colegiatura_no_se_manda_dos_veces_si_hay_que_repetir_la_escritura(self):
        tabla, reloj, mock = TablaConIntruso(), Reloj(), PagosCoDiMock()
        llamadas = []
        original = mock.crear_cobro_push
        mock.crear_cobro_push = lambda cel, s: llamadas.append(s["referencia"]) or original(cel, s)
        t = Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj, pagos=lambda env: mock)
        t.iniciar(ESCUELA)
        t.iniciar_colegiaturas(2027, 1)
        for _ in range(2):  # aviso previo y víspera: no cobran
            t.avanzar_colegiatura("fam-navarro-2027-01")
        tabla.intruso = lambda: Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj).anotar("crm", "otra Lambda", True)
        r = t.avanzar_colegiatura("fam-navarro-2027-01")
        self.assertEqual(r["paso"], "cobro_dia")
        self.assertEqual(tabla.fallidas, 1)
        self.assertEqual(len(llamadas), 1)
        self.assertEqual(r["colegiatura"]["cobros"][0]["referencia"], llamadas[0])

    def test_la_alarma_queda_en_el_item_y_al_vencer_el_cobro_lo_marca_vencido(self):
        t, tabla, reloj = armar()
        item = tabla.obtener(f"escuela#{ESCUELA}", SK_TABLERO)
        self.assertEqual(item["alarmaEn"], AHORA_MS // 1000 + 1800)
        self.assertEqual(tabla.con_alarma_vencida(AHORA_MS // 1000), [])
        reloj.ms += 1801 * 1000
        self.assertEqual(tabla.con_alarma_vencida(reloj() // 1000), [f"escuela#{ESCUELA}"])
        t.alarma()
        lead = t.estado()["leads"][0]
        self.assertEqual(lead["cobro"]["estado"], "vencido_o_rechazado")
        self.assertIn("venció sin webhook", t.estado()["bitacora"][-1]["texto"])
        self.assertNotIn("alarmaEn", tabla.obtener(f"escuela#{ESCUELA}", SK_TABLERO))  # ya no hay nada por revisar

    def test_revision_al_leer_si_la_alarma_ya_llego_el_tablero_la_corre_antes_de_responder(self):
        t, _, reloj = armar()
        reloj.ms += 1801 * 1000
        self.assertEqual(t.estado()["leads"][0]["cobro"]["estado"], "vencido_o_rechazado")

    def test_si_la_consulta_falla_la_alarma_se_reintenta_en_un_minuto(self):
        def pagos_caidos(_env):
            m = PagosCoDiMock()
            m.estado_cobro = lambda c: (_ for _ in ()).throw(RuntimeError("pey caído"))
            return m
        t, tabla, reloj = armar(pagos=pagos_caidos)
        reloj.ms += 1801 * 1000
        with self.assertLogs("inscrito.tablero", "WARNING"):
            t.alarma()
        self.assertEqual(tabla.obtener(f"escuela#{ESCUELA}", SK_TABLERO)["alarmaEn"], reloj() // 1000 + 60)
        self.assertIn("pey caído", t.estado()["bitacora"][-1]["texto"])

    def test_a_las_24_h_sin_actividad_la_demo_se_borra(self):
        t, tabla, reloj = armar()
        item = tabla.obtener(f"escuela#{ESCUELA}", SK_TABLERO)
        self.assertEqual(item["ttl"], (AHORA_MS + 24 * 3600 * 1000) // 1000 + 3600)
        reloj.ms += 24 * 3600 * 1000
        self.assertEqual(t.estado()["leads"], [])  # el TTL de DynamoDB puede tardar: se lee vacío
        t.alarma()
        self.assertIsNone(tabla.obtener(f"escuela#{ESCUELA}", SK_TABLERO))

    def test_pagado_segun_pey_pero_sin_monto_va_a_revision(self):
        """Distinto al TS a propósito: allá `NaN >= 0.005` es falso y el pago sin monto se conciliaba."""
        class SinMonto(PagosCoDiMock):
            def estado_cobro(self, cobro):
                return {"estado": "PAGADO", "transaccionId": "01TX"}
        t, _, reloj = armar(pagos=lambda env: SinMonto())
        reloj.ms += 1801 * 1000
        self.assertEqual(t.vencer_ahora("lead-1")["lead"]["etapa"], "revision")


class TablaFalsa:
    def __init__(self):
        self.llamadas = []

    def put_item(self, **kw):
        self.llamadas.append(kw)
        if kw.get("ExpressionAttributeValues", {}).get(":v") == 99:
            raise sys.modules["botocore.exceptions"].ClientError({"Error": {"Code": "ConditionalCheckFailedException"}})

    def get_item(self, **kw):
        self.llamadas.append(kw)
        return {}


class PruebasTablaDynamo(unittest.TestCase):
    def setUp(self):
        class ClientError(Exception):
            def __init__(self, respuesta):
                super().__init__("condición")
                self.response = respuesta
        exc = types.ModuleType("botocore.exceptions")
        exc.ClientError = ClientError
        self._previos = {k: sys.modules.get(k) for k in ("botocore", "botocore.exceptions")}
        sys.modules.setdefault("botocore", types.ModuleType("botocore"))
        sys.modules["botocore.exceptions"] = exc
        self.falsa = TablaFalsa()
        self.tabla = TablaDynamo("tabla", recurso=types.SimpleNamespace(Table=lambda _n: self.falsa))

    def tearDown(self):
        for k, v in self._previos.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def test_escritura_condicional_por_version_y_lectura_fuerte(self):
        self.assertTrue(self.tabla.poner_si_version({"pk": "escuela#x", "sk": "tablero", "version": 4, "datos": "{}"}, 3))
        args = self.falsa.llamadas[-1]
        self.assertEqual(args["ConditionExpression"], "#v = :v")
        self.assertEqual(args["ExpressionAttributeValues"], {":v": 3})
        self.assertFalse(self.tabla.poner_si_version({"pk": "escuela#x", "sk": "tablero", "version": 100}, 99))
        self.assertTrue(self.tabla.poner_si_version({"pk": "escuela#y", "sk": "tablero", "version": 1}, None))
        self.assertEqual(self.falsa.llamadas[-1]["ConditionExpression"], "attribute_not_exists(pk)")
        self.tabla.obtener("escuela#x", "tablero")
        self.assertTrue(self.falsa.llamadas[-1]["ConsistentRead"])

    def test_los_float_se_guardan_como_decimal(self):
        from decimal import Decimal
        self.tabla.poner({"pk": "cobro#1", "monto": 0.01, "celular": None})
        item = self.falsa.llamadas[-1]["Item"]
        self.assertEqual(item["monto"], Decimal("0.01"))
        self.assertEqual(item["sk"], "-")
        self.assertNotIn("celular", item)


if __name__ == "__main__":
    unittest.main()
