"""Contador de gasto de Grok (ia/gasto.py) y su tope duro: antes, justo en el tope y con llamadas concurrentes.
DynamoDB falso que evalúa la escritura condicional como la real (sin AWS)."""

import json
import threading
import unittest
from decimal import Decimal

from _base import sys  # noqa: F401 — agrega aws/ al path

try:
    from botocore.exceptions import ClientError
except ImportError:  # el venv de check.sh no trae boto3 (viene en el runtime de Lambda): uno mínimo igual al real
    import types

    class ClientError(Exception):
        def __init__(self, respuesta, operacion):
            super().__init__(f"{operacion}: {respuesta['Error']['Code']}")
            self.response = respuesta

    botocore = types.ModuleType("botocore")
    botocore.exceptions = types.ModuleType("botocore.exceptions")
    botocore.exceptions.ClientError = ClientError
    sys.modules.update({"botocore": botocore, "botocore.exceptions": botocore.exceptions})

from inscrito.ia import adopcion as ad
from inscrito.ia import grok
from inscrito.ia.gasto import PK, SK, GastoDynamo, GastoMemoria
from test_ia_adopcion import ENV, GrokFalso, completion, interp, redaccion

CFG = grok.config_grok(ENV)


class TablaFalsa:
    """`Table` de boto3 en memoria. Entiende las dos expresiones de gasto.py y su condición, atómicamente."""

    def __init__(self, micro=None):
        self.item = None if micro is None else {"pk": PK, "sk": SK, "microUSD": Decimal(micro)}
        self.candado = threading.Lock()
        self.llamadas = []

    def get_item(self, Key, **kw):
        self.llamadas.append(("get_item", Key, kw))
        return {"Item": dict(self.item)} if self.item else {}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, ConditionExpression=None):
        assert Key == {"pk": PK, "sk": SK}
        with self.candado:
            self.llamadas.append(("update_item", UpdateExpression, ConditionExpression))
            actual = self.item.get("microUSD") if self.item else None
            if ConditionExpression:
                assert ConditionExpression == "attribute_not_exists(microUSD) OR microUSD <= :limite"
                if actual is not None and actual > ExpressionAttributeValues[":limite"]:
                    raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
            self.item = self.item or {"pk": PK, "sk": SK}
            if UpdateExpression == "ADD microUSD :m, llamadas :uno":
                self.item["microUSD"] = (actual or 0) + ExpressionAttributeValues[":m"]
                self.item["llamadas"] = self.item.get("llamadas", 0) + ExpressionAttributeValues[":uno"]
            else:
                assert UpdateExpression == "ADD microUSD :d"
                self.item["microUSD"] = (actual or 0) + ExpressionAttributeValues[":d"]


class Recurso:
    def __init__(self, tabla):
        self.tabla = tabla

    def Table(self, nombre):  # noqa: N802 — nombre de boto3
        assert nombre == "inscrito-pruebas"
        return self.tabla


def reserva_de_una_llamada():
    """La reserva que aparta una interpretación de «no me sale» (la misma solicitud que arma adopcion.py)."""
    t = GrokFalso(interp())
    g = GastoMemoria()
    reservas = []
    original = g.reservar
    g.reservar = lambda m, tope: reservas.append(m) or original(m, tope)
    ad.Adopcion(ENV, g, t).interpretar("no me sale")
    return reservas[0]


class PruebasGasto(unittest.TestCase):
    def test_se_suma_lo_real_con_los_tokens_de_la_respuesta(self):
        g = GastoMemoria()
        t = GrokFalso(interp(), redaccion("¿Con qué banco pagas?"))
        ad.atender("no me sale", ad.Adopcion(ENV, g, t), 1, "Colegio")
        # Cada respuesta falsa reporta 200 de entrada y 50 de salida: 200 × 1.25 + 50 × 2.50 = 375 micro-USD.
        self.assertEqual(g.actual(), 2 * 375)
        self.assertEqual(g.llamadas, 2)

    def test_sin_tokens_reportados_se_queda_la_reserva_y_con_error_http_sin_tokens_no_se_cobra(self):
        reserva = reserva_de_una_llamada()
        g = GastoMemoria()
        ad.atender("no me sale", ad.Adopcion(ENV, g, GrokFalso(TimeoutError())), 1, "Colegio")
        self.assertEqual(g.actual(), reserva)
        g2 = GastoMemoria()
        ad.atender("no me sale", ad.Adopcion(ENV, g2, GrokFalso((401, b'{"error":"llave"}'))), 1, "Colegio")
        self.assertEqual(g2.actual(), 0)
        g3 = GastoMemoria()
        ad.atender("no me sale", ad.Adopcion(ENV, g3, GrokFalso(completion("roto", prompt=100, salida=10))), 1, "Colegio")
        self.assertEqual(g3.actual(), 100 * 1.25 + 10 * 2.5)  # JSON inválido pero con tokens: se cobra lo real

    def test_tope_antes_se_llama(self):
        g = GastoMemoria(micro=1_000_000)
        t = GrokFalso(interp(), redaccion("¿Con qué banco pagas?"))
        r = ad.atender("no me sale", ad.Adopcion({**ENV, "GROK_TOPE_USD": "2"}, g, t), 1, "Colegio")
        self.assertEqual((r["fuente"], len(t.llamadas)), ("grok", 2))

    def test_tope_justo_en_el_tope(self):
        reserva = reserva_de_una_llamada()
        tope = 2_000_000
        # Cabe exactamente una reserva: se llama.
        g = GastoMemoria(micro=tope - reserva)
        t = GrokFalso(interp())
        ad.Adopcion({**ENV, "GROK_TOPE_USD": "2"}, g, t).interpretar("no me sale")
        self.assertEqual(len(t.llamadas), 1)
        # Un micro-dólar de menos: ya no se llama y va la plantilla.
        g = GastoMemoria(micro=tope - reserva + 1)
        t = GrokFalso(interp())
        r = ad.atender("no me sale", ad.Adopcion({**ENV, "GROK_TOPE_USD": "2"}, g, t), 1, "Colegio")
        self.assertEqual((r["fuente"], t.llamadas), ("plantilla", []))
        # En el tope: nada.
        g = GastoMemoria(micro=tope)
        t = GrokFalso()
        r = ad.atender("tengo banorte", ad.Adopcion({**ENV, "GROK_TOPE_USD": "2"}, g, t), 1, "Colegio")
        self.assertEqual((r["fuente"], t.llamadas, g.actual()), ("plantilla", [], tope))

    def test_tope_concurrente_no_se_pasa(self):
        reserva = reserva_de_una_llamada()
        tope = 5 * reserva + reserva // 2  # caben 5 reservas, no 6
        for g in (GastoMemoria(), GastoDynamo("inscrito-pruebas", Recurso(TablaFalsa()))):
            barrera = threading.Barrier(12)
            llamadas = []

            def transporte(*a, **kw):
                llamadas.append(1)
                return completion({"banco": None, "paso": None, "duda": None, "intencion": "otro"},
                                  usage=False)  # sin tokens: se queda la reserva (el peor caso)

            def una():
                barrera.wait()
                try:
                    ad.Adopcion({**ENV, "GROK_TOPE_USD": str(tope / 1_000_000)}, g, transporte).interpretar("x")
                except ad.SinIA:
                    pass

            hilos = [threading.Thread(target=una) for _ in range(12)]
            for h in hilos:
                h.start()
            for h in hilos:
                h.join()
            self.assertEqual(len(llamadas), 5, type(g).__name__)
            self.assertLessEqual(g.actual(), tope)

    def test_dynamo_escritura_condicional_y_lectura(self):
        tabla = TablaFalsa()
        g = GastoDynamo("inscrito-pruebas", Recurso(tabla))
        self.assertEqual(g.actual(), 0)
        self.assertTrue(g.reservar(600, 1000))
        self.assertFalse(g.reservar(600, 1000))
        g.ajustar(-100)
        self.assertEqual(g.actual(), 500)
        self.assertTrue(g.reservar(500, 1000))
        self.assertFalse(g.reservar(1, 1000))
        self.assertFalse(GastoDynamo("inscrito-pruebas", Recurso(TablaFalsa())).reservar(1001, 1000))
        self.assertEqual(tabla.llamadas[0], ("get_item", {"pk": PK, "sk": SK},
                                             {"ConsistentRead": True, "ProjectionExpression": "microUSD"}))
        self.assertEqual(tabla.item["llamadas"], 2)

    def test_reserva_cubre_lo_peor_de_una_llamada(self):
        cuerpo = grok.cuerpo_solicitud(CFG, [{"role": "user", "content": "x" * 1000}], "n", {"type": "object"})
        self.assertGreaterEqual(grok.reserva_micro_usd(CFG, cuerpo), grok.micro_usd(CFG, len(cuerpo) // 2, grok.MAX_TOKENS))
        self.assertEqual(json.loads(cuerpo)["max_tokens"], grok.MAX_TOKENS)


if __name__ == "__main__":
    unittest.main()
