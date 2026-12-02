"""El tablero en el hito 2: factura al conciliar por la alarma (pago sin webhook), un fallo de facturación no
revierte el cobro, el webhook de facturación es idempotente, y el flow_token no se aparta dos veces aunque dos
Lambdas lo intenten a la vez (escritura condicional de DynamoDB)."""

import unittest

from test_tablero import ENV, ESCUELA, LEAD, Reloj, TablaConIntruso, armar, pago
from inscrito.almacen import TablaMemoria
from inscrito.pagos.mock import PagosCoDiMock
from inscrito.tablero import Tablero


class PruebasTableroHito2(unittest.TestCase):
    def test_la_alarma_encuentra_el_pago_sin_webhook_concilia_y_factura(self):
        reloj, mock = Reloj(), PagosCoDiMock(ahora=lambda: 1_800_000_000)
        t = Tablero(TablaMemoria(), ESCUELA, ENV, ahora_ms=reloj, pagos=lambda _e: mock)
        t.iniciar(ESCUELA)
        t.crear_lead_demo(dict(LEAD), "0000000042")
        s = {"montoMXN": 4850, "concepto": "Inscripcion", "referencia": "1234567", "vigenciaSegundos": 1800,
             "metadatos": {"escuelaId": ESCUELA, "leadId": "lead-1"}}
        c = mock.crear_cobro_push("0000000042", s)
        cobro = {**c, "medio": "push", "id": c["transaccionId"], "creadoEn": reloj()}
        t.guardar_cobro("lead-1", cobro)
        mock.simular_aceptacion(cobro, s["metadatos"])  # pagó, pero el webhook nunca llegó
        r = t.vencer_ahora("lead-1")
        self.assertEqual(r["resultado"], "pagado_sin_webhook")
        self.assertEqual(r["lead"]["etapa"], "pagado")
        self.assertEqual(r["lead"]["factura"]["estado"], "timbrada")
        self.assertIn("Factura CFDI 4.0 timbrada", t.estado()["bitacora"][-1]["texto"])

    def test_un_error_de_configuracion_de_facturacion_no_revierte_el_cobro(self):
        env = {**ENV, "FACTURACION_CLAVES_PRODSERV": "no es json"}
        t, tabla, reloj = armar()
        t = Tablero(tabla, ESCUELA, env, ahora_ms=reloj)
        with self.assertLogs("inscrito.tablero", "WARNING"):
            r = t.aplicar_pago("msg_1", pago())
        self.assertEqual(r["resultado"]["tipo"], "conciliado")
        self.assertNotIn("factura", r)
        self.assertEqual(t.estado()["leads"][0]["etapa"], "pagado")
        self.assertIn("No se pudo facturar: FACTURACION_CLAVES_PRODSERV", t.estado()["bitacora"][-1]["texto"])

    def test_el_webhook_de_facturacion_es_idempotente_por_webhook_id(self):
        t, _, _ = armar()
        f = t.aplicar_pago("msg_1", pago())["lead"]["factura"]["factura"]
        evento = {"tipo": "factura.cancelada", "factura": {**f, "estado": "cancelada"}}
        self.assertEqual(t.evento_factura("msg_fac", evento)["tipo"], "actualizada")
        self.assertEqual(t.evento_factura("msg_fac", evento), {"tipo": "duplicado"})
        self.assertEqual(t.factura(f["id"])["registro"]["estado"], "cancelada")

    def test_dos_envios_del_formulario_a_la_vez_apartan_el_flow_token_una_sola_vez(self):
        tabla, reloj = TablaConIntruso(), Reloj()
        t = Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj)
        token = ESCUELA + "." + "a" * 32
        t.emitir_flow_token(token, ESCUELA)
        self.assertEqual(t.estado_flow_token(token), "emitido")
        otra = {}
        tabla.intruso = lambda: otra.update(r=Tablero(tabla, ESCUELA, ENV, ahora_ms=reloj).reservar_flow_token(token))
        self.assertEqual(t.reservar_flow_token(token), "usado")
        self.assertEqual(otra["r"], "ok")
        t.liberar_flow_token(token)
        self.assertEqual(t.estado_flow_token(token), "emitido")
        self.assertEqual(t.reservar_flow_token("demo-nada." + "0" * 32), "invalido")


if __name__ == "__main__":
    unittest.main()
