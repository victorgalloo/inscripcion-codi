"""Agente facturador (facturador.py). Paridad con test/facturador.test.ts: mismos casos y datos fiscales
FICTICIOS (forma válida, no corresponden a nadie)."""

import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito.cobranza import instante_cdmx
from inscrito.conciliacion import conciliar
from inscrito.facturacion.fabrica import EMISOR_DEMO
from inscrito.facturacion.mock import FacturacionMock
from inscrito.facturacion.proveedor_http import ErrorFacturacion
from inscrito.facturador import (
    ESPERAS_MS,
    ContextoFacturador,
    RepoMemoria,
    aplicar_evento_factura,
    armar_solicitud_factura,
    decidir_facturacion,
    facturar_lead,
    fin_del_mes_cdmx,
    nivel_de_grado,
    pago_de_lead,
    sustituir_con_datos_fiscales,
)

ESCUELA = "demo-abcdefgh"
PAGADO = instante_cdmx(2026, 11, 26, 10)
CONFIG = {"emisor": EMISOR_DEMO, "claves": {}}
FISCALES = {"rfc": "GOMA800101AB1", "nombre": "ANA GOMEZ DEMO", "codigoPostal": "03100", "regimenFiscal": "605", "usoCfdi": "D10"}


def lead_pagado(**extra):
    return {
        "id": "lead-1", "familia": "Familia Demo (tú)", "grado": "1° primaria", "canal": "WhatsApp", "etapa": "pagado",
        "cobro": {"medio": "push", "proveedor": "mock", "id": "01TX", "montoMXN": 4850,
                  "concepto": "Inscripcion 2027-28 1o primaria", "referencia": "1234567", "expiraEn": PAGADO, "creadoEn": 0},
        "pago": {"medio": "push", "transaccionId": "01TX", "montoMXN": 4850, "comisionMXN": 0, "pagadoEn": PAGADO, "conciliadoEn": 0},
        **extra,
    }


class FacturacionQueFalla:
    """Falla las primeras `fallas` veces con el error dado; luego timbra con el mock."""

    proveedor = "mock"

    def __init__(self, fallas, error=lambda: ErrorFacturacion(503, "Proveedor de facturación HTTP 503")):
        self.mock = FacturacionMock(ahora=lambda: PAGADO + 60)
        self.fallas, self.error, self.n = fallas, error, 0
        self.emitidas, self.canceladas = [], []

    def emitir(self, s):
        self.emitidas.append(s)
        self.n += 1
        if self.n <= self.fallas:
            raise self.error()
        return self.mock.emitir(s)

    def consultar(self, id_):
        return self.mock.consultar(id_)

    def cancelar(self, id_, c):
        self.canceladas.append({"id": id_, "c": c})
        return self.mock.cancelar(id_, c)

    def archivo(self, f, formato):
        return self.mock.archivo(f, formato)


def contexto(leads, facturacion, ahora=None):
    repo, esperas = RepoMemoria(leads), []
    ctx = ContextoFacturador(repo, facturacion, CONFIG, ESCUELA, esperar=esperas.append, ahora=ahora)
    return ctx, repo, esperas


UUID = r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$"


class PruebasFacturador(unittest.TestCase):
    def test_nivel_educativo_desde_el_grado(self):
        self.assertEqual(nivel_de_grado("Kínder 2"), "Preescolar")
        self.assertEqual(nivel_de_grado("1° primaria"), "Primaria")
        self.assertEqual(nivel_de_grado("1° secundaria"), "Secundaria")
        self.assertIsNone(nivel_de_grado("Taller de robótica"))

    def test_sin_datos_fiscales_publico_en_general_e_informacion_global(self):
        s = armar_solicitud_factura(pago_de_lead(lead_pagado(), ESCUELA), CONFIG)
        self.assertIs(s["publicoEnGeneral"], True)
        self.assertEqual(s["receptor"], {"rfc": "XAXX010101000", "nombre": "PUBLICO EN GENERAL",
                                         "codigoPostal": EMISOR_DEMO["codigoPostal"], "regimenFiscal": "616", "usoCfdi": "S01"})
        self.assertEqual(s["informacionGlobal"], {"periodicidad": "01", "meses": "11", "anio": 2026})
        self.assertEqual(s["lugarExpedicion"], EMISOR_DEMO["codigoPostal"])

    def test_cfdi_de_ingreso_forma_03_pue_mxn_iva_exento_y_total_igual_a_subtotal(self):
        s = armar_solicitud_factura(pago_de_lead(lead_pagado(), ESCUELA), CONFIG)
        self.assertEqual((s["tipoComprobante"], s["formaPago"], s["metodoPago"], s["moneda"], s["exportacion"]),
                         ("I", "03", "PUE", "MXN", "01"))
        c = s["conceptos"][0]
        self.assertEqual(c["claveUnidad"], "E48")
        self.assertEqual(c["objetoImp"], "02")
        self.assertEqual(c["traslado"], {"impuesto": "002", "tipoFactor": "Exento", "base": 4850})
        self.assertEqual((s["subtotal"], s["total"], s["llave"]), (4850, 4850, "01TX"))
        self.assertEqual(s["metadatos"], {"escuelaId": ESCUELA, "leadId": "lead-1", "pago": "01TX"})

    def test_totales_en_centavos_no_arrastra_decimales_de_punto_flotante(self):
        s = armar_solicitud_factura({**pago_de_lead(lead_pagado(), ESCUELA), "montoMXN": 0.1 + 0.2}, CONFIG)
        self.assertEqual(s["total"], 0.3)

    def test_clave_de_producto_la_configurada_por_nivel_si_no_hay_01010101(self):
        p = pago_de_lead(lead_pagado(), ESCUELA)
        self.assertEqual(armar_solicitud_factura(p, CONFIG)["conceptos"][0]["claveProdServ"], "01010101")
        con_claves = {**CONFIG, "claves": {"Primaria": "12345678"}}
        self.assertEqual(armar_solicitud_factura(p, con_claves)["conceptos"][0]["claveProdServ"], "12345678")

    def test_con_datos_fiscales_a_nombre_de_la_familia_sin_informacion_global_rfc_invalido_se_rechaza(self):
        p = pago_de_lead(lead_pagado(), ESCUELA)
        s = armar_solicitud_factura(p, CONFIG, datos_fiscales=FISCALES)
        self.assertIs(s["publicoEnGeneral"], False)
        self.assertEqual(s["receptor"]["rfc"], "GOMA800101AB1")
        self.assertNotIn("informacionGlobal", s)
        self.assertRaisesRegex(ValueError, "RFC", armar_solicitud_factura, p, CONFIG, {**FISCALES, "rfc": "XYZ"})
        self.assertRaisesRegex(ValueError, "genérico", armar_solicitud_factura, p, CONFIG, {**FISCALES, "rfc": "XAXX010101000"})

    def test_decision_sin_pago_no_factura_un_pago_una_factura(self):
        sin_pago = lead_pagado(etapa="cobro_enviado")
        del sin_pago["pago"]
        self.assertEqual(decidir_facturacion(sin_pago), "no_pagado")
        self.assertEqual(decidir_facturacion(lead_pagado()), "facturar")
        self.assertEqual(decidir_facturacion(lead_pagado(factura={"llave": "01TX", "estado": "timbrando", "intentos": 0})), "ya_facturada")
        self.assertEqual(decidir_facturacion(lead_pagado(factura={"llave": "01TX", "estado": "error", "intentos": 3})), "en_error")

    def test_timbra_a_publico_en_general_y_arma_el_whatsapp_que_ofrece_la_factura_a_su_nombre(self):
        f = FacturacionQueFalla(0)
        ctx, repo, _ = contexto([lead_pagado()], f)
        self.assertEqual(facturar_lead(ctx, "lead-1")["tipo"], "timbrada")
        self.assertEqual(len(f.emitidas), 1)
        reg = repo.actuales()[0]["factura"]
        self.assertEqual(reg["estado"], "timbrada")
        self.assertRegex(reg["factura"]["uuid"], UUID)
        self.assertEqual(reg["datosFiscalesHasta"], fin_del_mes_cdmx(PAGADO + 60))
        self.assertIn("público en general", reg["mensajeFamilia"])
        self.assertIn("RFC, nombre o razón social", reg["mensajeFamilia"])
        self.assertIn("antes del 30/11/2026", reg["mensajeFamilia"])
        self.assertIn("4,850.00", reg["mensajeFamilia"])
        self.assertRegex(repo.bitacora[0]["texto"], r"CFDI 4\.0 timbrada · público en general")

    def test_idempotencia_el_mismo_pago_dos_veces_timbra_una_sola_vez(self):
        f = FacturacionQueFalla(0)
        ctx, _, _ = contexto([lead_pagado()], f)
        facturar_lead(ctx, "lead-1")
        self.assertEqual(facturar_lead(ctx, "lead-1")["tipo"], "ya_facturada")
        self.assertEqual(len(f.emitidas), 1)

    def test_reintentos_con_espera_creciente_al_tercer_fallo_avisa_al_colegio_y_el_cobro_sigue_pagado(self):
        f = FacturacionQueFalla(5)
        ctx, repo, esperas = contexto([lead_pagado()], f)
        r = facturar_lead(ctx, "lead-1")
        self.assertEqual(r["tipo"], "escalada")
        self.assertEqual(len(f.emitidas), 3)
        self.assertEqual(esperas, list(ESPERAS_MS))
        self.assertGreater(esperas[1], esperas[0])
        lead = repo.actuales()[0]
        self.assertEqual(lead["etapa"], "pagado")  # nunca se revierte el cobro
        self.assertEqual(lead["pago"]["transaccionId"], "01TX")
        self.assertEqual(lead["factura"]["estado"], "error")
        self.assertEqual(lead["factura"]["intentos"], 3)
        self.assertRegex(r["avisoColegio"], r"tras 3 intentos.*sigue conciliado")
        # Reintento manual: vuelve a intentar y ahora sí timbra.
        self.assertEqual(facturar_lead(ctx, "lead-1", reintentar=True)["tipo"], "timbrada")

    def test_se_recupera_si_el_proveedor_responde_al_segundo_intento(self):
        f = FacturacionQueFalla(1)
        ctx, _, esperas = contexto([lead_pagado()], f)
        self.assertEqual(facturar_lead(ctx, "lead-1")["tipo"], "timbrada")
        self.assertEqual(len(f.emitidas), 2)
        self.assertEqual(esperas, [ESPERAS_MS[0]])

    def test_un_error_no_reintentable_4xx_escala_de_inmediato_sin_reintentar(self):
        f = FacturacionQueFalla(5, lambda: ErrorFacturacion(422, "Proveedor de facturación HTTP 422: CP inválido"))
        ctx, _, esperas = contexto([lead_pagado()], f)
        self.assertEqual(facturar_lead(ctx, "lead-1")["tipo"], "escalada")
        self.assertEqual(len(f.emitidas), 1)
        self.assertEqual(esperas, [])

    def test_datos_fiscales_dentro_del_mes_timbra_la_nueva_relacion_04_y_cancela_la_anterior_con_motivo_01(self):
        f = FacturacionQueFalla(0)
        ctx, repo, _ = contexto([lead_pagado()], f, ahora=lambda: PAGADO + 3600)
        facturar_lead(ctx, "lead-1")
        anterior = repo.actuales()[0]["factura"]["factura"]
        self.assertEqual(sustituir_con_datos_fiscales(ctx, "lead-1", FISCALES)["tipo"], "sustituida")
        nueva = f.emitidas[1]
        self.assertEqual(nueva["cfdiRelacionados"], {"tipoRelacion": "04", "uuids": [anterior["uuid"]]})
        self.assertEqual(nueva["receptor"]["rfc"], "GOMA800101AB1")
        self.assertNotEqual(nueva["llave"], f.emitidas[0]["llave"])
        reg = repo.actuales()[0]["factura"]
        self.assertEqual(f.canceladas, [{"id": anterior["id"], "c": {"motivo": "01", "folioSustitucion": reg["factura"]["uuid"]}}])
        self.assertEqual(reg["anteriores"][0]["estado"], "cancelada")
        self.assertIs(reg["factura"]["publicoEnGeneral"], False)
        self.assertIn("a nombre de ANA GOMEZ DEMO", reg["mensajeFamilia"])

    def test_datos_fiscales_fuera_del_mes_ya_no_se_sustituye(self):
        ctx, _, _ = contexto([lead_pagado()], FacturacionQueFalla(0), ahora=lambda: instante_cdmx(2026, 12, 2, 10))
        facturar_lead(ctx, "lead-1")
        self.assertEqual(sustituir_con_datos_fiscales(ctx, "lead-1", FISCALES)["tipo"], "fuera_de_plazo")

    def test_factura_pendiente_el_webhook_timbrada_la_completa_y_entonces_sale_el_whatsapp(self):
        mock = FacturacionMock(ahora=lambda: PAGADO)

        class Pendiente:
            proveedor = "mock"

            def emitir(self, s):
                return {**mock.emitir(s), "estado": "pendiente", "uuid": None}

            def cancelar(self, id_, c):
                return mock.cancelar(id_, c)

        ctx, repo, _ = contexto([lead_pagado()], Pendiente())
        self.assertEqual(facturar_lead(ctx, "lead-1")["tipo"], "pendiente")
        self.assertNotIn("mensajeFamilia", repo.actuales()[0]["factura"])
        f = repo.actuales()[0]["factura"]["factura"]
        e = aplicar_evento_factura(repo, {"tipo": "factura.timbrada",
                                          "factura": {**f, "estado": "timbrada", "uuid": "6F1C2B3A-0D4E-4F5A-8B6C-7D8E9F0A1B2C"}})
        self.assertEqual(e["tipo"], "actualizada")
        reg = repo.actuales()[0]["factura"]
        self.assertEqual(reg["estado"], "timbrada")
        self.assertIn("6F1C2B3A", reg["mensajeFamilia"])

    def test_cadena_completa_conciliar_marca_pagado_y_el_facturador_emite_con_la_transaccion_como_llave(self):
        sin_pagar = lead_pagado(etapa="cobro_enviado")
        del sin_pagar["pago"]
        r = conciliar([sin_pagar], {"medio": "push", "transaccionId": "01TX", "montoMXN": 4850, "referencia": "1234567",
                                    "concepto": "Inscripcion 2027-28 1o primaria", "pagadoEn": PAGADO,
                                    "metadatos": {"escuelaId": ESCUELA, "leadId": "lead-1"}}, 0)
        self.assertEqual(r["resultado"]["tipo"], "conciliado")
        f = FacturacionQueFalla(0)
        ctx, _, _ = contexto(r["leads"], f)
        self.assertEqual(facturar_lead(ctx, "lead-1")["tipo"], "timbrada")
        self.assertEqual(f.emitidas[0]["llave"], "01TX")
        self.assertEqual(f.emitidas[0]["conceptos"][0]["descripcion"], "Inscripcion 2027-28 1o primaria")


if __name__ == "__main__":
    unittest.main()
