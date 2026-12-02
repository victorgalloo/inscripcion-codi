"""Hito «hallazgos» A: un aviso de pago que no encuentra su cobro no queda «visto»; el reintento de pey (mismo
webhook-id) vuelve a conciliar. DynamoDB en memoria, sin red."""

import unittest

from _base import PeyFalso  # noqa: F401 — agrega aws/ al path
from inscrito.almacen import TablaMemoria
from inscrito.pagos.mock import PagosCoDiMock
from inscrito.tablero import Tablero
from test_tablero import ESCUELA, ENV, LEAD, Reloj, TablaConIntruso, cobro_push, pago


class PruebasWebhookVisto(unittest.TestCase):
    def armar_sin_cobro(self):
        reloj = Reloj()
        t = Tablero(TablaMemoria(), ESCUELA, ENV, ahora_ms=reloj)
        t.iniciar(ESCUELA)
        t.crear_lead_demo(dict(LEAD), "0000000042")
        return t, reloj

    def conciliaciones(self, t):
        return [e for e in t.estado()["bitacora"] if "conciliado →" in e["texto"]]

    def test_aviso_sin_cobro_y_luego_el_mismo_aviso_con_el_cobro_guardado_concilia(self):
        t, reloj = self.armar_sin_cobro()
        self.assertEqual(t.aplicar_pago("msg_1", pago())["resultado"]["tipo"], "sin_cobro")
        t.guardar_cobro("lead-1", cobro_push(reloj))
        r = t.aplicar_pago("msg_1", pago())  # el reintento de pey: el MISMO webhook-id
        self.assertEqual(r["resultado"]["tipo"], "conciliado")
        self.assertEqual(r["lead"]["etapa"], "pagado")

    def test_aviso_conciliado_repetido_es_duplicado_y_concilia_una_sola_vez(self):
        t, reloj = self.armar_sin_cobro()
        t.guardar_cobro("lead-1", cobro_push(reloj))
        self.assertEqual(t.aplicar_pago("msg_1", pago())["resultado"]["tipo"], "conciliado")
        self.assertEqual(t.aplicar_pago("msg_1", pago())["resultado"]["tipo"], "duplicado")
        self.assertEqual(len(self.conciliaciones(t)), 1)

    def test_no_coincide_repetido_no_vuelve_a_evaluarse(self):
        t, reloj = self.armar_sin_cobro()
        t.guardar_cobro("lead-1", cobro_push(reloj))
        self.assertEqual(t.aplicar_pago("msg_1", pago(monto=1))["resultado"]["tipo"], "no_coincide")
        self.assertEqual(t.aplicar_pago("msg_1", pago(monto=1))["resultado"]["tipo"], "duplicado")
        rechazos = [e for e in t.estado()["bitacora"] if "RECHAZADO" in e["texto"]]
        self.assertEqual(len(rechazos), 1)
        self.assertEqual(t.estado()["leads"][0]["etapa"], "revision")

    def test_colegiatura_aviso_antes_de_guardar_su_cobro_y_el_reintento_concilia(self):
        tabla, reloj, mock = TablaConIntruso(), Reloj(), PagosCoDiMock()
        enviados = []
        original = mock.crear_cobro_push
        mock.crear_cobro_push = lambda cel, s: enviados.append(s) or original(cel, s)
        t = Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj, pagos=lambda env: mock)
        t.iniciar(ESCUELA)
        t.iniciar_colegiaturas(2027, 1)
        id_ = "fam-navarro-2027-01"
        for _ in range(2):  # aviso previo y víspera: no cobran
            t.avanzar_colegiatura(id_)

        def pago_col():
            s = enviados[0]
            return {"medio": "push", "transaccionId": "01TXCOL", "montoMXN": s["montoMXN"], "referencia": s["referencia"],
                    "concepto": s["concepto"], "pagadoEn": 1, "metadatos": {"escuelaId": ESCUELA, "colegiaturaId": id_}}

        primero = {}
        # El push ya salió pero su cobro aún no queda guardado cuando llega el aviso de pago.
        tabla.intruso = lambda: primero.update(Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj).aplicar_pago("msg_c", pago_col()))
        t.avanzar_colegiatura(id_)
        self.assertEqual(primero["resultado"]["tipo"], "no_coincide")
        r = t.aplicar_pago("msg_c", pago_col())  # el reintento de pey, mismo webhook-id
        self.assertEqual(r["resultado"]["tipo"], "conciliado")
        self.assertEqual(t.aplicar_pago("msg_c", pago_col())["resultado"]["tipo"], "duplicado")
        self.assertTrue(next(c for c in t.estado()["colegiaturas"] if c["id"] == id_)["pagada"])


if __name__ == "__main__":
    unittest.main()
