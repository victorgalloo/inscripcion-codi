"""Puerta para agentes de IA (agente.py): oferta, llms.txt y el flujo 402 → 200. Paridad con
test/agente.test.ts. El beneficiario del modo pey es ficticio; pey se simula con un transporte falso."""

import json
import unittest

from _base import PeyFalso  # noqa: F401 — agrega aws/ al path
from inscrito.agente import (
    AlmacenMemoria,
    construir_llms_txt,
    construir_oferta_agente,
    consultar_apartado_agente,
    procesar_apartado_agente,
)
from inscrito.pagos.mock import PagosCoDiMock
from inscrito.pagos.pey import PagosCoDiPey, interpretar_evento_pey

ORIGEN = "https://inscrito.ejemplo.invalid"
ENV_MOCK = {"PAGOS_PROVEEDOR": "mock"}
ENV_PEY = {"PAGOS_PROVEEDOR": "pey", "PEY_MONTO_PRUEBA_MXN": "0.01",
           "PEY_BENEFICIARIO": "Titular Ficticio (CLABE de pruebas)"}


def apartar(almacen, pagos, body=None, enc=None, env=ENV_MOCK):
    r = procesar_apartado_agente({k.lower(): v for k, v in (enc or {}).items()}, body or {}, {}, ORIGEN, env,
                                 lambda _e: almacen, pagos)
    return r["statusCode"], r["headers"], json.loads(r["body"])


class PeyQr:
    """pey falso: crea el QR y responde PENDING hasta que `pagado` sea True."""

    def __init__(self):
        self.pagado, self.llamadas = False, []

    def __call__(self, metodo, url, enc, cuerpo):
        self.llamadas.append({"metodo": metodo, "url": url, "cuerpo": json.loads(cuerpo) if cuerpo else None})
        if url.endswith("/codi/qr") and metodo == "POST":
            return 201, json.dumps({"id": "357b2f0d9d", "qrString": '{"IDC":"357b2f0d9d"}'}).encode()
        if "/transaction/codi/qr/357b2f0d9d" in url:
            items = [{"id": "01TXPEYPRUEBA", "status": "PAID", "amount": 0.01, "datePaid": 1795000000,
                      "metadata": {"trackingKey": "SPEI01"}}] if self.pagado else []
            return 200, json.dumps({"items": items}).encode()
        return 404, b"{}"


class PruebasAgente(unittest.TestCase):
    def test_oferta_y_llms_txt_exponen_programas_colegiaturas_cupo_y_protocolo_402_codi_en_mxn(self):
        o = construir_oferta_agente(ENV_MOCK, ORIGEN)
        self.assertEqual(o["schema"], "inscrito.agent-offer.v1")
        self.assertEqual((o["pago"]["rail"], o["pago"]["currency"], o["pago"]["commission_pct"]), ("CoDi", "MXN", 0))
        self.assertEqual(o["pago"]["http_status_sin_pago"], 402)
        self.assertGreaterEqual(len(o["programas"]), 5)
        p1 = next(p for p in o["programas"] if p["id"] == "1-primaria")
        self.assertEqual((p1["inscripcion_mxn"], p1["colegiatura_mensual_mxn"], p1["lugares_disponibles"]), (4850, 6200, 6))
        # En modo pey, el monto de cobro baja a $0.01 MXN y el beneficiario es el titular de la CLABE de pruebas.
        op = construir_oferta_agente(ENV_PEY, ORIGEN)
        self.assertEqual(op["escuela"]["razon_social_beneficiario"], "Titular Ficticio (CLABE de pruebas)")
        self.assertEqual(next(p for p in op["programas"] if p["id"] == "1-primaria")["inscripcion_mxn"], 0.01)
        llms = construir_llms_txt(ENV_MOCK, ORIGEN)
        for texto in ("/agente/oferta.json", "/api/agente/apartar", "/api/inscripcion", "HTTP 402 Payment Required",
                      "0% de comisión"):
            self.assertIn(texto, llms)

    def test_flujo_402_en_modo_mock_apartar_da_402_y_al_aprobar_en_el_banco_repetir_da_200_inscrito(self):
        almacen, mock = AlmacenMemoria(), PagosCoDiMock()
        # 1) El agente de IA pide apartar lugar sin pago previo → 402 Payment Required.
        status, enc, r = apartar(almacen, mock, {"familia": "Familia Ejemplo", "grado": "1-primaria", "celular": "0000000042"})
        self.assertEqual(status, 402)
        self.assertTrue(enc["WWW-Authenticate"].startswith("x402-codi "))
        self.assertEqual((r["status"], r["amount_mxn"], r["currency"], r["rail"], r["commission_pct"]),
                         ("payment_required", 4850, "MXN", "CoDi", 0))
        self.assertTrue(r["codi_qr_id"].startswith("DEMO"))
        self.assertEqual(r["push_status"], "qr_ready")
        self.assertIn("escuela=demo-agente01", r["approval_url"])
        self.assertIn("/api/agente/apartar/", r["poll_url"])
        token, lead_id, qr_id = r["payment_token"], r["lead_id"], r["codi_qr_id"]

        # 2) Antes de que el padre apruebe: poll_url y el reintento siguen en 402 con el mismo cobro.
        poll = consultar_apartado_agente(token, ENV_MOCK, ORIGEN, lambda _e: almacen, mock)
        self.assertEqual(poll["statusCode"], 402)
        self.assertEqual(json.loads(poll["body"])["codi_qr_id"], qr_id)
        status, _, r = apartar(almacen, mock, enc={"X-Payment-Token": token})
        self.assertEqual((status, r["codi_qr_id"]), (402, qr_id))

        # 3) La familia aprueba en su banco → llega el webhook de CoDi y el tablero concilia.
        lead = almacen.lead(lead_id)["lead"]
        evento = mock.simular_aceptacion(lead["cobro"], {"escuelaId": "demo-agente01", "leadId": lead_id})
        self.assertEqual(almacen.aplicar_pago("msg_402_1", interpretar_evento_pey(evento))["resultado"]["tipo"], "conciliado")

        # 4) El agente repite con el token (en el encabezado) → 200 OK «Inscrito».
        status, _, r = apartar(almacen, mock, enc={"X-Payment-Token": token})
        self.assertEqual((status, r["status"], r["etapa"]), (200, "inscrito", "Inscrito · Pagado"))
        self.assertEqual((r["pago"]["rail"], r["pago"]["currency"], r["pago"]["amount_mxn"], r["pago"]["commission_pct"]),
                         ("CoDi", "MXN", 4850, 0))
        # Y el cupo de 1° primaria en la oferta baja de 6 a 5.
        o = construir_oferta_agente(ENV_MOCK, ORIGEN, almacen.estado()["leads"])
        self.assertEqual(next(p for p in o["programas"] if p["id"] == "1-primaria")["lugares_disponibles"], 5)

    def test_flujo_402_en_modo_pey_respalda_con_qr_sin_celular_de_prueba_y_concilia_al_consultar_el_estado(self):
        almacen, transporte = AlmacenMemoria(), PeyQr()
        pey = PagosCoDiPey("sk_prueba", transporte=transporte)
        # Pide push en modo pey sin PEY_CELULAR_PRUEBA → cae en fallback_qr por $0.01 MXN.
        status, _, r = apartar(almacen, pey, {"familia": "Familia Prueba", "grado": "Kínder 2", "medio": "push"}, env=ENV_PEY)
        self.assertEqual((status, r["amount_mxn"], r["codi_qr_id"], r["push_status"]), (402, 0.01, "357b2f0d9d", "fallback_qr"))
        self.assertEqual(r["beneficiario"], "Titular Ficticio (CLABE de pruebas)")
        self.assertEqual(transporte.llamadas[0]["cuerpo"]["amount"], 0.01)
        # Cuando pey reporta PAID en GET /transaction/codi/qr/{id}, el reintento concilia y responde 200.
        transporte.pagado = True
        status, _, r = apartar(almacen, pey, {"payment_token": r["payment_token"]}, env=ENV_PEY)
        self.assertEqual((status, r["status"]), (200, "inscrito"))
        self.assertEqual((r["pago"]["amount_mxn"], r["pago"]["transaction_id"], r["pago"]["clave_rastreo"]),
                         (0.01, "01TXPEYPRUEBA", "SPEI01"))

    def test_validaciones_celular_invalido_422_escuela_invalida_400_token_desconocido_404(self):
        almacen, mock = AlmacenMemoria(), PagosCoDiMock()
        self.assertEqual(apartar(almacen, mock, {"celular": "123"})[0], 422)
        self.assertEqual(apartar(almacen, mock, {"escuela": "otra-escuela"})[0], 400)
        self.assertEqual(apartar(almacen, mock, {"payment_token": "demo-agente01.lead-inexistente"})[0], 404)


if __name__ == "__main__":
    unittest.main()
