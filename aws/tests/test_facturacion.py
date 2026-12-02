"""Facturación: contrato, mock, adaptador HTTP genérico, fábrica, rutas y webhook. Paridad con
test/facturacion.test.ts (mismos casos y datos ficticios). Sin red: el adaptador HTTP usa un transporte falso."""

import base64
import json
import re
import time
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito.agente import construir_llms_txt, construir_oferta_agente
from inscrito.facturacion.fabrica import EMISOR_DEMO, config_facturador, crear_facturacion, secreto_webhook_facturacion
from inscrito.facturacion.mock import LEYENDA_SIMULADO, FacturacionMock
from inscrito.facturacion.proveedor_http import ErrorFacturacion, FacturacionHttp
from inscrito.facturacion.tipos import datos_fiscales_de, interpretar_evento_factura, validar_cancelacion
from inscrito.facturador import armar_solicitud_factura
from inscrito.facturas import AlmacenFacturasMemoria, iedu_de, rutas_facturas, webhook_facturacion
from inscrito.webhooks import firmar_webhook

ESCUELA = "demo-abcdefgh"
ORIGEN = "https://inscrito.ejemplo.invalid"
CONFIG = {"emisor": EMISOR_DEMO, "claves": {}}
FISCALES = {"rfc": "GOMA800101AB1", "nombre": "Ana Gomez Demo", "codigoPostal": "03100", "regimenFiscal": "605", "usoCfdi": "d10"}
# Secreto de PRUEBA: "whsec_" + base64 de un texto fijo.
SECRETO = "whsec_" + base64.b64encode(b"solo-para-tests-facturacion-0000").decode()


def solicitud():
    return armar_solicitud_factura({"llave": "01TX", "leadId": "lead-1", "escuelaId": ESCUELA, "montoMXN": 4850,
                                    "descripcion": "Inscripcion 2027-28 1o primaria", "nivel": "Primaria",
                                    "pagadoEn": 1_800_000_000}, CONFIG)


class TransporteFalso:
    def __init__(self, respuesta, status=200, encabezados=None):
        self.respuesta, self.status, self.encabezados, self.llamadas = respuesta, status, encabezados or {}, []

    def __call__(self, metodo, url, enc, cuerpo):
        self.llamadas.append({"url": url, "metodo": metodo, "enc": enc, "cuerpo": cuerpo})
        crudo = self.respuesta if isinstance(self.respuesta, str) else json.dumps(self.respuesta)
        return self.status, self.encabezados, crudo.encode()


def factura_canonica(**extra):
    return {
        "proveedor": "http", "id": "fac_123", "llave": "01TX", "uuid": "6F1C2B3A-0D4E-4F5A-8B6C-7D8E9F0A1B2C",
        "estado": "timbrada", "emisor": {"rfc": EMISOR_DEMO["rfc"], "nombre": EMISOR_DEMO["nombre"]},
        "receptor": {"rfc": "XAXX010101000", "nombre": "PUBLICO EN GENERAL", "usoCfdi": "S01"},
        "publicoEnGeneral": True,
        "conceptos": [{"claveProdServ": "01010101", "descripcion": "Inscripcion 2027-28 1o primaria", "importe": 4850}],
        "subtotal": 4850, "total": 4850, "moneda": "MXN", "formaPago": "03", "metodoPago": "PUE",
        "emitidaEn": 1_800_000_100, "metadatos": {"escuelaId": ESCUELA, "leadId": "lead-1"}, **extra,
    }


def lead_pagado():
    return {
        "id": "lead-1", "familia": "Familia Demo (tú)", "grado": "1° primaria", "canal": "WhatsApp", "etapa": "pagado",
        "cobro": {"medio": "push", "proveedor": "mock", "id": "01TX", "montoMXN": 4850,
                  "concepto": "Inscripcion 2027-28 1o primaria", "referencia": "1234567", "expiraEn": 0, "creadoEn": 0},
        "pago": {"medio": "push", "transaccionId": "01TX", "montoMXN": 4850, "comisionMXN": 0,
                 "pagadoEn": int(time.time()), "conciliadoEn": 0},
    }


def cuerpo(r):
    return json.loads(r["body"])


class PruebasTipos(unittest.TestCase):
    def test_datos_fiscales_normaliza_mayusculas_y_valida_rfc_cp_regimen_y_uso(self):
        d = datos_fiscales_de(FISCALES)
        self.assertEqual(d["nombre"], "ANA GOMEZ DEMO")
        self.assertEqual(d["usoCfdi"], "D10")
        self.assertRaisesRegex(ValueError, "código postal", datos_fiscales_de, {**FISCALES, "codigoPostal": "123"})
        self.assertRaisesRegex(ValueError, "régimen", datos_fiscales_de, {**FISCALES, "regimenFiscal": "x"})
        self.assertRaisesRegex(ValueError, "uso del CFDI", datos_fiscales_de, {**FISCALES, "usoCfdi": "deducir"})

    def test_cancelacion_el_motivo_01_exige_el_uuid_sustituto_los_demas_no_lo_llevan(self):
        self.assertRaisesRegex(ValueError, "01 exige", validar_cancelacion, {"motivo": "01"})
        validar_cancelacion({"motivo": "01", "folioSustitucion": factura_canonica()["uuid"]})
        validar_cancelacion({"motivo": "02"})
        self.assertRaises(ValueError, validar_cancelacion, {"motivo": "03", "folioSustitucion": factura_canonica()["uuid"]})
        self.assertRaises(ValueError, validar_cancelacion, {"motivo": "05"})

    def test_iedu_opcional_valida_curp_y_nivel_sin_datos_none(self):
        self.assertIsNone(iedu_de(None))
        i = iedu_de({"nombreAlumno": "Alumno Demo", "CURP": "XEXX010101HNEXXXA4", "nivelEducativo": "Primaria", "autRVOE": "RVOE-DEMO"})
        self.assertEqual(i["version"], "1.0")
        self.assertRaisesRegex(ValueError, "CURP", iedu_de, {"nombreAlumno": "A", "CURP": "X", "nivelEducativo": "Primaria", "autRVOE": "R"})


class PruebasMock(unittest.TestCase):
    def test_mock_uuid_con_forma_real_ligas_internas_idempotente_por_llave_y_sin_datos_del_alumno(self):
        m = FacturacionMock(ahora=lambda: 1_800_000_100)
        s = solicitud()
        s["conceptos"][0]["iedu"] = {"version": "1.0", "nombreAlumno": "Alumno Demo", "CURP": "XEXX010101HNEXXXA4",
                                     "nivelEducativo": "Primaria", "autRVOE": "R"}
        f = m.emitir(s)
        self.assertRegex(f["uuid"], r"^[0-9A-F]{8}-[0-9A-F]{4}-4[0-9A-F]{3}-[89AB][0-9A-F]{3}-[0-9A-F]{12}$")
        self.assertEqual(f["estado"], "timbrada")
        self.assertEqual(f["pdfUrl"], f"/api/facturas/{f['id']}/pdf")
        self.assertEqual(f["xmlUrl"], f"/api/facturas/{f['id']}/xml")
        self.assertNotIn("Alumno Demo", json.dumps(f))
        self.assertEqual(m.emitir(s), f)

    def test_mock_pdf_y_xml_de_muestra_marcados_simulado_sin_validez_fiscal(self):
        m = FacturacionMock()
        f = m.emitir(solicitud())
        pdf = m.archivo(f, "pdf")
        texto = pdf["cuerpo"].decode("latin-1")
        self.assertEqual(pdf["tipo"], "application/pdf")
        self.assertTrue(texto.startswith("%PDF-1.4"))
        self.assertTrue(texto.rstrip().endswith("%%EOF"))
        self.assertIn("SIMULADO, SIN VALIDEZ FISCAL", texto)
        # El xref apunta a cada objeto.
        xref = int(re.search(r"startxref\n(\d+)", texto).group(1))
        self.assertTrue(texto[xref:].startswith("xref"))
        xml = m.archivo(f, "xml")["cuerpo"]
        self.assertIn(LEYENDA_SIMULADO, xml)
        self.assertIn('TipoFactor="Exento"', xml)
        self.assertIn('FormaPago="03"', xml)
        self.assertIn('MetodoPago="PUE"', xml)
        self.assertIn(f["uuid"], xml)


class PruebasHttp(unittest.TestCase):
    def test_http_post_a_la_ruta_por_defecto_con_bearer_idempotency_key_y_el_contrato_canonico(self):
        t = TransporteFalso(factura_canonica())
        h = FacturacionHttp(base="https://facturas.ejemplo.invalid/v1/", api_key="llave-de-prueba", transporte=t)
        s = solicitud()
        f = h.emitir(s)
        self.assertEqual(t.llamadas[0]["url"], "https://facturas.ejemplo.invalid/v1/facturas")
        self.assertEqual(t.llamadas[0]["metodo"], "POST")
        cab = t.llamadas[0]["enc"]
        self.assertEqual(cab["Authorization"], "Bearer llave-de-prueba")
        self.assertEqual(cab["Idempotency-Key"], "01TX")
        self.assertEqual(cab["Content-Type"], "application/json")
        self.assertEqual(json.loads(t.llamadas[0]["cuerpo"]), json.loads(json.dumps(s)))
        self.assertEqual(f["proveedor"], "http")
        self.assertEqual(f["uuid"], factura_canonica()["uuid"])

    def test_http_cabecera_prefijo_y_rutas_sobreescribibles_llave_desde_la_boveda(self):
        t = TransporteFalso(factura_canonica(estado="cancelada"))
        h = FacturacionHttp(base="https://facturas.ejemplo.invalid", api_key=lambda: "llave-boveda", cabecera="X-Api-Key",
                            prefijo="", rutas={"cancelar": "/cfdi/{id}/baja", "consultar": "/cfdi/{id}"}, transporte=t)
        h.cancelar("fac 1", {"motivo": "02"})
        h.consultar("fac_1")
        self.assertEqual(t.llamadas[0]["url"], "https://facturas.ejemplo.invalid/cfdi/fac%201/baja")
        self.assertEqual(t.llamadas[0]["enc"]["X-Api-Key"], "llave-boveda")
        self.assertEqual(json.loads(t.llamadas[0]["cuerpo"]), {"motivo": "02"})
        self.assertEqual(t.llamadas[1]["url"], "https://facturas.ejemplo.invalid/cfdi/fac_1")
        self.assertEqual(t.llamadas[1]["metodo"], "GET")

    def test_http_4xx_no_reintentable_5xx_429_y_red_si_respuesta_fuera_de_contrato_error(self):
        def err(transporte, llave="k"):
            with self.assertRaises(ErrorFacturacion) as c:
                FacturacionHttp(base="https://x.invalid", api_key=llave, transporte=transporte).emitir(solicitud())
            return c.exception

        e422 = err(TransporteFalso({"error": "RFC no existe"}, 422))
        self.assertEqual(e422.status, 422)
        self.assertFalse(e422.reintentable)
        self.assertIn("RFC no existe", str(e422))
        self.assertTrue(err(TransporteFalso({}, 503)).reintentable)
        self.assertTrue(err(TransporteFalso({}, 429)).reintentable)

        def sin_red(*_):
            raise OSError("fetch failed")

        red = err(sin_red)
        self.assertEqual(red.status, 0)
        self.assertTrue(red.reintentable)
        self.assertIn("fuera del contrato", str(err(TransporteFalso({"ok": 1}))))
        self.assertIn("FACTURACION_API_KEY", str(err(TransporteFalso({}), llave="")))

    def test_http_descarga_pdf_xml_por_la_ruta_de_archivo(self):
        t = TransporteFalso("%PDF-1.4 ...")
        h = FacturacionHttp(base="https://x.invalid", api_key="k", transporte=t)
        a = h.archivo(factura_canonica(), "pdf")
        self.assertEqual(t.llamadas[0]["url"], "https://x.invalid/facturas/fac_123/pdf")
        self.assertEqual(a["cuerpo"].decode(), "%PDF-1.4 ...")

    def test_fabrica_mock_por_defecto_http_exige_url_claves_por_nivel_desde_json(self):
        self.assertEqual(crear_facturacion({}).proveedor, "mock")
        self.assertEqual(crear_facturacion({"FACTURACION_PROVEEDOR": "mock"}).proveedor, "mock")
        self.assertRaisesRegex(ValueError, "FACTURACION_URL", crear_facturacion, {"FACTURACION_PROVEEDOR": "http"})

        class Boveda:
            def __init__(self, v):
                self.v = v

            def get(self):
                return self.v

        t = TransporteFalso(factura_canonica())
        h = crear_facturacion({"FACTURACION_PROVEEDOR": "http", "FACTURACION_URL": "https://facturas.ejemplo.invalid",
                               "FACTURACION_API_KEY": Boveda("desde-boveda"), "FACTURACION_RUTA_EMITIR": "/cfdi"},
                              transporte=t)
        h.emitir(solicitud())
        self.assertEqual(t.llamadas[0]["url"], "https://facturas.ejemplo.invalid/cfdi")
        self.assertEqual(t.llamadas[0]["enc"]["Authorization"], "Bearer desde-boveda")
        c = config_facturador({"FACTURACION_CLAVES_PRODSERV": '{"Primaria":"12345678","Secundaria":"malo"}'})
        self.assertEqual(c["claves"], {"Primaria": "12345678"})
        self.assertEqual(c["emisor"], EMISOR_DEMO)
        self.assertEqual(secreto_webhook_facturacion({"FACTURACION_WEBHOOK_SECRET": Boveda("s")}), "s")


def armar_rutas():
    facturacion = FacturacionMock()
    almacen = AlmacenFacturasMemoria([lead_pagado()], facturacion, CONFIG, ESCUELA, esperar=lambda ms: None)

    def llamar(metodo, ruta, body=None):
        r = rutas_facturas(metodo, ruta, body or {}, ESCUELA, ORIGEN, almacen, facturacion)
        assert r is not None, f"sin ruta {ruta}"
        return r

    return almacen, llamar


class PruebasRutas(unittest.TestCase):
    def test_rutas_post_emite_201_y_repetirlo_no_timbra_otra_200_ya_facturada(self):
        _, llamar = armar_rutas()
        r1 = llamar("POST", "/api/facturas", {"leadId": "lead-1"})
        self.assertEqual(r1["statusCode"], 201)
        j1 = cuerpo(r1)
        self.assertEqual(j1["resultado"]["tipo"], "timbrada")
        id_ = j1["resultado"]["registro"]["factura"]["id"]
        self.assertEqual(j1["ligas"]["pdf"], f"{ORIGEN}/api/facturas/{id_}/pdf?escuela={ESCUELA}")
        r2 = llamar("POST", "/api/facturas", {"leadId": "lead-1"})
        self.assertEqual(r2["statusCode"], 200)
        self.assertEqual(cuerpo(r2)["resultado"]["tipo"], "ya_facturada")
        self.assertEqual(llamar("POST", "/api/facturas", {})["statusCode"], 400)
        self.assertEqual(llamar("POST", "/api/facturas", {"leadId": "otro"})["statusCode"], 409)

    def test_rutas_get_factura_pdf_y_xml_404_si_no_existe(self):
        almacen, llamar = armar_rutas()
        id_ = cuerpo(llamar("POST", "/api/facturas", {"leadId": "lead-1"}))["resultado"]["registro"]["factura"]["id"]
        g = llamar("GET", f"/api/facturas/{id_}")
        self.assertEqual(g["statusCode"], 200)
        self.assertEqual(cuerpo(g)["leadId"], "lead-1")
        pdf = llamar("GET", f"/api/facturas/{id_}/pdf")
        self.assertEqual(pdf["headers"]["Content-Type"], "application/pdf")
        self.assertTrue(pdf["isBase64Encoded"])
        self.assertTrue(base64.b64decode(pdf["body"]).startswith(b"%PDF"))
        self.assertIn("SIMULADO", llamar("GET", f"/api/facturas/{id_}/xml")["body"])
        self.assertEqual(llamar("GET", "/api/facturas/fac_nada")["statusCode"], 404)
        self.assertIsNone(rutas_facturas("GET", "/api/tablero", {}, ESCUELA, ORIGEN, almacen, FacturacionMock()))

    def test_rutas_datos_fiscales_sustituye_cancelar_valida_el_motivo(self):
        _, llamar = armar_rutas()
        anterior = cuerpo(llamar("POST", "/api/facturas", {"leadId": "lead-1"}))["resultado"]["registro"]["factura"]
        self.assertEqual(llamar("POST", "/api/facturas/datos-fiscales", {"leadId": "lead-1", **FISCALES, "rfc": "MAL"})["statusCode"], 422)
        s = llamar("POST", "/api/facturas/datos-fiscales", {"leadId": "lead-1", **FISCALES})
        self.assertEqual(s["statusCode"], 201)
        js = cuerpo(s)
        self.assertEqual(js["resultado"]["tipo"], "sustituida")
        self.assertEqual(js["resultado"]["registro"]["anteriores"][0]["id"], anterior["id"])
        self.assertEqual(js["resultado"]["registro"]["anteriores"][0]["estado"], "cancelada")
        nueva = js["resultado"]["registro"]["factura"]
        self.assertEqual(llamar("POST", f"/api/facturas/{nueva['id']}/cancelar", {"motivo": "01"})["statusCode"], 422)
        c = llamar("POST", f"/api/facturas/{nueva['id']}/cancelar", {"motivo": "03"})
        self.assertEqual(c["statusCode"], 200)
        self.assertEqual(cuerpo(c)["factura"]["estado"], "cancelada")
        self.assertEqual(llamar("GET", f"/api/facturas/{nueva['id']}/cancelar")["statusCode"], 405)


def peticion_webhook(texto, secreto=SECRETO, ts=None):
    ts = int(time.time()) if ts is None else ts
    return {"content-type": "application/json", "webhook-id": "msg_fac_1", "webhook-timestamp": str(ts),
            "webhook-signature": firmar_webhook(secreto, "msg_fac_1", ts, texto)}, texto


class PruebasWebhook(unittest.TestCase):
    def test_webhook_de_facturacion_firma_buena_aplica_el_evento_una_vez_firma_mala_401(self):
        almacen, llamar = armar_rutas()
        f = cuerpo(llamar("POST", "/api/facturas", {"leadId": "lead-1"}))["resultado"]["registro"]["factura"]
        texto = json.dumps({"tipo": "factura.cancelada", "factura": {**f, "estado": "cancelada", "motivoCancelacion": "03"}})

        def webhook(enc_cuerpo, secreto=SECRETO):
            return webhook_facturacion(*enc_cuerpo, secreto, lambda _e: almacen, lambda e: e == ESCUELA)

        otro = "whsec_" + base64.b64encode(b"otro-secreto-cualquiera-0000000").decode()
        self.assertEqual(webhook(peticion_webhook(texto, otro))["statusCode"], 401)
        self.assertEqual(almacen.repo.actuales()[0]["factura"]["estado"], "timbrada")

        buena = webhook(peticion_webhook(texto))
        self.assertEqual(buena["statusCode"], 200)
        self.assertEqual(cuerpo(buena)["resultado"]["tipo"], "actualizada")
        self.assertEqual(almacen.repo.actuales()[0]["factura"]["estado"], "cancelada")

        self.assertEqual(cuerpo(webhook(peticion_webhook(texto)))["resultado"]["tipo"], "duplicado")
        self.assertEqual(webhook(peticion_webhook("{}"))["statusCode"], 400)
        self.assertEqual(webhook(peticion_webhook(texto), secreto=None)["statusCode"], 500)
        otra_escuela = json.dumps({"tipo": "factura.timbrada", "factura": {**f, "metadatos": {}}})
        self.assertEqual(webhook(peticion_webhook(otra_escuela))["statusCode"], 422)

    def test_evento_canonico_rechaza_tipos_desconocidos_o_sin_factura(self):
        self.assertRaisesRegex(ValueError, "no soportado", interpretar_evento_factura, {"tipo": "otro"})
        self.assertRaisesRegex(ValueError, "no trae", interpretar_evento_factura, {"tipo": "factura.timbrada"})
        self.assertEqual(interpretar_evento_factura({"tipo": "factura.timbrada", "factura": factura_canonica()})["factura"]["id"], "fac_123")


class PruebasParaAgentes(unittest.TestCase):
    def test_oferta_json_y_llms_txt_anuncian_la_factura_automatica_y_el_endpoint_de_datos_fiscales(self):
        o = construir_oferta_agente({"PAGOS_PROVEEDOR": "mock"}, ORIGEN)
        self.assertIs(o["facturacion"]["automatica"], True)
        self.assertEqual(o["facturacion"]["cfdi"], "4.0")
        self.assertEqual(o["endpoints"]["datos_fiscales"], f"{ORIGEN}/api/facturas/datos-fiscales")
        self.assertIn("XAXX010101000", o["facturacion"]["sin_datos_fiscales"])
        txt = construir_llms_txt({"PAGOS_PROVEEDOR": "mock"}, ORIGEN)
        self.assertRegex(txt, r"## Factura \(CFDI 4\.0\): llega sola")
        self.assertIn("/api/facturas/datos-fiscales", txt)


if __name__ == "__main__":
    unittest.main()
