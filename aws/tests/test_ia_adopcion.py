"""Grok en el agente de adopción (ia/grok.py, ia/adopcion.py y POST /api/activacion/respuesta). Sin red: el
transporte es falso y la llave es de mentira. Cada regla dura tiene su prueba."""

import json
import socket
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito import api
from inscrito.activacion import BANCOS_CODI, LISTA_OFICIAL, identificar_banco, responder_banco
from inscrito.almacen import TablaMemoria
from inscrito.ia import adopcion as ad
from inscrito.ia import grok
from inscrito.ia.gasto import GastoMemoria

LLAVE = "xai-llave-de-mentira-para-pruebas"
ENV = {"GROK_API_KEY": LLAVE, "GROK_BASE": "https://grok.ejemplo.invalid/v1"}


def completion(contenido, prompt=200, salida=50, status=200, usage=True):
    r = {"choices": [{"message": {"role": "assistant",
                                  "content": contenido if isinstance(contenido, str) else json.dumps(contenido)}}]}
    if usage:
        r["usage"] = {"prompt_tokens": prompt, "completion_tokens": salida, "total_tokens": prompt + salida}
    return status, json.dumps(r).encode()


class GrokFalso:
    """Contesta en orden lo que se le da (una tupla (status, cuerpo) o una excepción) y guarda cada solicitud."""

    def __init__(self, *respuestas):
        self.respuestas, self.llamadas = list(respuestas), []

    def __call__(self, metodo, url, enc, cuerpo, timeout):
        self.llamadas.append({"metodo": metodo, "url": url, "enc": enc, "cuerpo": json.loads(cuerpo),
                              "crudo": cuerpo.decode(), "timeout": timeout})
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def schema(self, i):
        return self.llamadas[i]["cuerpo"]["response_format"]["json_schema"]["name"]

    def usuario(self, i):
        return json.loads(self.llamadas[i]["cuerpo"]["messages"][1]["content"])


def interp(banco=None, paso=None, duda=None, intencion="atorado"):
    return completion({"banco": banco, "paso": paso, "duda": duda, "intencion": intencion})


def redaccion(mensaje):
    return completion({"mensaje": mensaje})


def ia(transporte, env=None, gasto=None):
    return ad.Adopcion({**ENV, **(env or {})}, gasto if gasto is not None else GastoMemoria(), transporte)


def atender(texto, transporte, **kw):
    return ad.atender(texto, ia(transporte, kw.pop("env", None), kw.pop("gasto", None)), 1, "Colegio Aurora (demo)", **kw)


class PruebasCliente(unittest.TestCase):
    def test_solicitud_chat_completions_con_bearer_json_schema_8_s_y_un_intento(self):
        t = GrokFalso(interp("Banorte", 1))
        a = ia(t)
        self.assertEqual(a.interpretar("no me sale")["banco"], "Banorte")
        self.assertEqual(len(t.llamadas), 1)
        l = t.llamadas[0]
        self.assertEqual((l["metodo"], l["url"]), ("POST", "https://grok.ejemplo.invalid/v1/chat/completions"))
        self.assertEqual(l["enc"]["Authorization"], f"Bearer {LLAVE}")
        self.assertEqual(l["timeout"], 8)
        self.assertEqual(l["cuerpo"]["model"], "grok-4.3")
        self.assertEqual(l["cuerpo"]["response_format"]["type"], "json_schema")
        self.assertTrue(l["cuerpo"]["response_format"]["json_schema"]["strict"])

    def test_modelo_precios_y_tope_salen_del_entorno(self):
        cfg = grok.config_grok({"GROK_API_KEY": "x", "GROK_MODELO": "grok-otro", "GROK_USD_M_ENTRADA": "3",
                                "GROK_USD_M_SALIDA": "15", "GROK_TOPE_USD": "5"})
        self.assertEqual((cfg["modelo"], cfg["usdMEntrada"], cfg["usdMSalida"], cfg["topeUSD"]), ("grok-otro", 3, 15, 5))
        omision = grok.config_grok({})
        self.assertEqual((omision["base"], omision["modelo"], omision["usdMEntrada"], omision["usdMSalida"],
                          omision["topeUSD"], omision["llave"]), ("https://api.x.ai/v1", "grok-4.3", 1.25, 2.5, 25, None))

    def test_precio_invalido_o_base_sin_https_apaga_la_ia(self):
        for env in ({"GROK_USD_M_SALIDA": "gratis"}, {"GROK_USD_M_ENTRADA": "-1"}, {"GROK_TOPE_USD": "nan"},
                    {"GROK_BASE": "http://api.x.ai/v1"}):
            with self.assertLogs("inscrito.ia", "WARNING"):
                self.assertIsNone(grok.config_grok({"GROK_API_KEY": "x", **env}), env)
            with self.assertLogs("inscrito.ia", "WARNING"):
                self.assertFalse(ia(GrokFalso(), env).configurada, env)

    def test_calculo_del_gasto_en_micro_usd(self):
        cfg = grok.config_grok({})
        # 1,000 de entrada × 1.25 + 200 de salida × 2.50 = 1,250 + 500 micro-USD
        self.assertEqual(grok.micro_usd(cfg, 1000, 200), 1750)
        self.assertEqual(grok.micro_usd(cfg, 1, 0), 2)  # redondea hacia arriba
        # La salida incluye los tokens de razonamiento: total − entrada, o completion + reasoning.
        self.assertEqual(grok.tokens_de({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 40}), (10, 30))
        self.assertEqual(grok.tokens_de({"prompt_tokens": 10, "completion_tokens": 5,
                                         "completion_tokens_details": {"reasoning_tokens": 25}}), (10, 30))
        self.assertIsNone(grok.tokens_de({"completion_tokens": 5}))


class PruebasInterpretar(unittest.TestCase):
    def test_interpretacion_valida(self):
        t = GrokFalso(interp("Banorte", 1, "no encuentra la opción de CoDi", "atorado"))
        r = ia(t).interpretar("tengo el de la banda roja pero no veo la opción")
        self.assertEqual(r, {"banco": "Banorte", "paso": 1, "duda": "no encuentra la opción de CoDi", "intencion": "atorado"})
        esquema = t.llamadas[0]["cuerpo"]["response_format"]["json_schema"]["schema"]
        self.assertEqual(esquema["properties"]["banco"]["enum"][:-1], [b["nombre"] for b in BANCOS_CODI])
        self.assertEqual(esquema["properties"]["paso"]["enum"], [1, 2, 3, 4, None])

    def test_banco_o_paso_fuera_del_catalogo_se_rechaza_y_va_la_plantilla(self):
        for malo in (interp("Nu México"), interp("Banorte", 7), interp("Banorte", intencion="pagar_ya"),
                     completion({"banco": "Banorte", "paso": True, "duda": None, "intencion": "atorado"})):
            r = atender("no me sale", GrokFalso(malo, redaccion("Hola")))
            self.assertEqual(r["fuente"], "plantilla")
            self.assertEqual(r["mensaje"], ad.respaldo("no me sale", 1)["mensaje"])

    def test_si_las_reglas_reconocen_el_banco_no_se_gasta_en_interpretar(self):
        t = GrokFalso(redaccion("Banorte sí tiene CoDi. Búscalo en Pagar y toca Activar. Te mando {monto} de prueba."))
        r = atender("tengo banorte pero no veo la opción", t)
        self.assertEqual([t.schema(i) for i in range(len(t.llamadas))], ["mensaje"])
        self.assertEqual((r["fuente"], r["banco"], r["paso"], r["cobroPruebaMXN"]), ("grok", "Banorte", "activar", 1))
        self.assertEqual(r["interpretacion"]["banco"], "Banorte")

    def test_cuando_las_reglas_no_alcanzan_grok_interpreta_y_redacta(self):
        t = GrokFalso(interp("BBVA", 3, "qué celular poner"),
                      redaccion("Pon el mismo celular de este chat. Si te atoras, aquí está la guía: {liga}"))
        r = atender("ya casi, en el paso del celular me pide uno", t)
        self.assertEqual([t.schema(0), t.schema(1)], ["interpretacion", "mensaje"])
        bbva = identificar_banco("bbva")
        self.assertEqual(r["mensaje"], f"Pon el mismo celular de este chat. Si te atoras, aquí está la guía: {bbva['ayuda']}")
        self.assertEqual((r["fuente"], r["banco"], r["paso"]), ("grok", "BBVA", "activar"))
        self.assertEqual(t.usuario(1)["paso_atorado"], 3)

    def test_duda_sin_banco_pregunta_el_banco_y_no_hay_cobro_de_prueba(self):
        t = GrokFalso(interp(None, None, "si es seguro", "duda"),
                      redaccion("Sí es seguro: nadie te cobra sin que tú toques Aceptar. ¿Con qué banco pagas?"))
        r = atender("¿es seguro?", t)
        self.assertEqual((r["fuente"], r["paso"]), ("grok", "preguntar_banco"))
        self.assertNotIn("cobroPruebaMXN", r)
        self.assertNotIn("monto", t.usuario(1)["marcadores"])

    def test_banco_previo_da_contexto(self):
        t = GrokFalso(interp(None, 1, None, "atorado"), redaccion("En la app de Banorte búscalo en Más. Guía: {liga}"))
        r = atender("no me sale", t, banco_previo="Banorte")
        self.assertEqual((r["fuente"], r["banco"]), ("grok", "Banorte"))
        self.assertIn("banorte.com/codi", r["mensaje"])

    def test_cada_banco_del_catalogo_se_reconoce_por_su_nombre(self):
        for b in BANCOS_CODI:
            self.assertIs(identificar_banco(b["nombre"]), b, b["nombre"])


class PruebasReglasDuras(unittest.TestCase):
    """Montos, CLABE, folios, ligas, teléfonos y nombres nunca salen del modelo."""

    def plantilla(self, mensaje_modelo, texto="tengo banorte"):
        r = atender(texto, GrokFalso(redaccion(mensaje_modelo)))
        self.assertEqual(r["fuente"], "plantilla", mensaje_modelo)
        self.assertEqual(r["mensaje"], ad.respaldo(texto, 1)["mensaje"])

    def test_regla_cifra_de_dinero_se_descarta(self):
        for m in ("Te mando un cobro de $1 para probar.", "Son 4850 pesos.", "Cuesta 1 MXN", "Te cobro 5 USD",
                  "Te llega un cobro de un peso"):
            self.plantilla(m)

    def test_regla_url_se_descarta(self):
        for m in ("Entra a https://banorte.com/codi", "Ve a www.banorte.com", "Busca en banorte.com/codi",
                  "Revisa codi.org.mx"):
            self.plantilla(m)

    def test_regla_seis_o_mas_digitos_se_descarta(self):
        for m in ("Tu folio es 123456.", "Llama al 477 908 3304", "La CLABE 012-180-0012", "Referencia 1234567890"):
            self.plantilla(m)

    def test_regla_correo_se_descarta(self):
        self.plantilla("Escríbenos a ayuda@colegio.mx")

    def test_regla_marcador_desconocido_o_que_no_le_toca_se_descarta(self):
        for m in ("Hola {nombre}, actívalo así.", "Tu CLABE es {clabe}", "Hola {", "Listo }", "Hola {{monto}}"):
            self.plantilla(m)
        # {monto} solo cuando hay cobro de prueba: un banco que no paga no lo admite.
        self.plantilla("Te mando {monto} de prueba.", texto="tengo intercam")

    def test_regla_mensaje_vacio_largo_o_no_texto_se_descarta(self):
        for m in ("", "   ", "a" * 701):
            self.plantilla(m)
        r = atender("tengo banorte", GrokFalso(completion({"mensaje": 5})))
        self.assertEqual(r["fuente"], "plantilla")

    def test_regla_los_marcadores_los_llena_el_codigo(self):
        r = atender("tengo banorte", GrokFalso(redaccion("Listo, en {colegio} te esperamos. Acepta el cobro de {monto}. Guía: {liga}")))
        self.assertEqual(r["fuente"], "grok")
        self.assertEqual(r["mensaje"], "Listo, en Colegio Aurora (demo) te esperamos. Acepta el cobro de $1. Guía: http://www.banorte.com/codi")
        sin_banco = atender("¿es seguro?", GrokFalso(interp(intencion="duda"), redaccion("Lista oficial: {liga}")))
        self.assertEqual(sin_banco["mensaje"], f"Lista oficial: {LISTA_OFICIAL}")

    def test_regla_al_modelo_no_van_datos_personales(self):
        texto = ("Soy de la familia, mi cel es 477 123 4567, mi correo ana.perez@correo.invalid, mi CLABE "
                 "012180001234567891, vi esto: https://phishing.invalid/x?y=1 y el folio 4321 no me sale")
        t = GrokFalso(interp(None, 2, None, "atorado"), redaccion("Revisa el paso dos y me dices."))
        atender(texto, t)
        for l in t.llamadas:
            for prohibido in ("477", "4567", "ana.perez", "correo.invalid", "012180001234567891", "phishing", "4321",
                              "Colegio Aurora", "0000000042"):
                self.assertNotIn(prohibido, l["crudo"], prohibido)
        self.assertIn("[número]", t.usuario(0)["mensaje_familia"])
        self.assertIn("[correo]", t.usuario(0)["mensaje_familia"])
        self.assertIn("[liga]", t.usuario(0)["mensaje_familia"])

    def test_enmascarar(self):
        self.assertEqual(ad.enmascarar("paso 3 de 4, tengo 2 hijos"), "paso 3 de 4, tengo 2 hijos")
        self.assertEqual(ad.enmascarar("cel 4771234567 y 477-123-4567"), "cel [número] y [número]")
        self.assertEqual(ad.enmascarar("x" * 900), "x" * ad.MAX_TEXTO)


class PruebasRespaldo(unittest.TestCase):
    """Si no hay llave, el modelo falla, tarda o devuelve algo inválido: la plantilla (`respaldo`)."""

    def igual_que_hoy(self, texto, r):
        hoy = ad.respaldo(texto, 1)
        self.assertEqual({k: v for k, v in r.items() if k not in ("interpretacion", "fuente")}, hoy)
        self.assertEqual(r["fuente"], "plantilla")

    def test_sin_llave_no_se_llama(self):
        t = GrokFalso()
        for texto in ("no me sale", "tengo banorte", "", "tengo intercam"):
            r = ad.atender(texto, ad.Adopcion({}, GastoMemoria(), t), 1, "Colegio Aurora (demo)")
            self.igual_que_hoy(texto, r)
            self.igual_que_hoy(texto, ad.atender(texto, None, 1, "Colegio Aurora (demo)"))
        self.assertEqual(t.llamadas, [])

    def test_tiempo_limite_red_http_y_json_roto(self):
        for falla in (socket.timeout("timed out"), TimeoutError(), OSError("sin red"),
                      (500, b"{}"), (429, b'{"error":"rate"}'), (200, b"no es json"),
                      completion("esto no es json"), completion([1, 2]), (200, b'{"choices": []}')):
            for texto in ("no me sale", "tengo banorte"):
                self.igual_que_hoy(texto, atender(texto, GrokFalso(falla)))

    def test_falla_en_redactar_tras_interpretar(self):
        self.igual_que_hoy("no me sale", atender("no me sale", GrokFalso(interp("BBVA", 1), OSError("sin red"))))

    def test_con_banco_de_la_lista_o_sin_texto_es_lo_mismo_que_responder_banco(self):
        for texto in ("tengo banorte", "bbva", "", "   "):
            self.assertEqual(ad.respaldo(texto, 1), responder_banco(texto, 1))

    def test_sin_banco_en_el_texto_no_afirma_que_el_banco_no_aparece(self):
        # Hito «activación»: «¿es seguro?», «no me sale» y «ya no quiero» ya tienen su plantilla (test_respaldo_reglas.py);
        # lo de e7d45f5 sigue: sin banco en el texto nunca dice «no aparece» ni manda cobro de prueba.
        for texto, paso in (("no sé, ¿es seguro?", "preguntar_banco"), ("ya no quiero", "no_quiere"),
                            ("no me sale", "preguntar_banco"), ("tengo banco patito", "preguntar_banco")):
            r = ad.atender(texto, None, 1, "Colegio Aurora (demo)")
            self.assertEqual(r["paso"], paso, texto)
            self.assertNotIn("Ese banco no aparece", r["mensaje"])
            self.assertNotIn("cobroPruebaMXN", r)
        self.assertEqual(ad.atender("tengo banco patito", None, 1, "Colegio Aurora (demo)")["mensaje"], ad.SIN_BANCO)
        self.assertIn(LISTA_OFICIAL, ad.SIN_BANCO)
        self.assertNotRegex(ad.SIN_BANCO, r"\$|\d{3,}")

    def test_sin_banco_en_el_texto_sigue_con_el_banco_que_ya_habia_dicho(self):
        r = ad.atender("no sé, ¿es seguro?", None, 1, "Colegio Aurora (demo)", "Banorte")
        banorte = responder_banco("Banorte", 1)
        # Hito «activación»: primero contesta la duda y luego sigue igual que responder_banco con ese banco.
        self.assertEqual({k: v for k, v in r.items() if k not in ("interpretacion", "fuente", "mensaje")},
                         {k: v for k, v in banorte.items() if k != "mensaje"})
        self.assertTrue(r["mensaje"].endswith(banorte["mensaje"]))
        self.assertEqual(r["paso"], "activar")
        # un banco previo que no es del catálogo no cuenta
        self.assertEqual(ad.atender("ok", None, 1, "Colegio Aurora (demo)", "Banco Patito")["mensaje"], ad.SIN_BANCO)

    def test_si_el_modelo_entendio_un_banco_fuera_de_la_lista_y_luego_falla_se_le_dice(self):
        r = atender("tengo banco patito", GrokFalso(interp(None, intencion="dice_banco"), OSError("sin red")))
        self.assertEqual(r["fuente"], "plantilla")
        self.assertEqual(r["mensaje"], responder_banco("tengo banco patito", 1)["mensaje"])
        self.assertEqual(r["paso"], "alternativa")
        self.assertIn("no aparece en la lista oficial", r["mensaje"])

    def test_un_transporte_que_truena_no_tumba_la_ruta(self):
        app = api.App(TablaMemoria(), {"PAGOS_PROVEEDOR": "mock", **ENV}, transporte_grok=GrokFalso(RuntimeError("x")))
        r = app.manejar({"rawPath": "/api/activacion/respuesta", "requestContext": {"http": {"method": "POST"}},
                         "headers": {}, "body": json.dumps({"texto": "no me sale"})})
        self.assertEqual(r["statusCode"], 200)
        self.assertEqual(json.loads(r["body"])["fuente"], "plantilla")


class PruebasRuta(unittest.TestCase):
    def setUp(self):
        self.grok = GrokFalso()
        self.gasto = GastoMemoria()
        self.env = {"PAGOS_PROVEEDOR": "mock", **ENV}
        self.app = api.App(TablaMemoria(), self.env, gasto_ia=self.gasto, transporte_grok=self.grok)

    def llamar(self, metodo, ruta, cuerpo=None):
        r = self.app.manejar({"rawPath": ruta, "requestContext": {"http": {"method": metodo}}, "headers": {},
                              "body": json.dumps(cuerpo) if cuerpo is not None else None})
        return r["statusCode"], json.loads(r["body"]), r["body"]

    def test_respuesta_con_grok(self):
        self.grok.respuestas += [interp("HSBC", 2, None, "atorado"), redaccion("Toca Activar CoDi y acepta. Te mando {monto}.")]
        status, r, _ = self.llamar("POST", "/api/activacion/respuesta", {"texto": "no me deja aceptar"})
        self.assertEqual(status, 200)
        self.assertEqual((r["fuente"], r["banco"], r["paso"], r["mensaje"]),
                         ("grok", "HSBC", "activar", "Toca Activar CoDi y acepta. Te mando $1."))
        self.assertEqual(r["interpretacion"], {"banco": "HSBC", "paso": 2, "duda": None, "intencion": "atorado"})
        self.assertGreater(self.gasto.actual(), 0)

    def test_texto_que_no_es_texto_es_400(self):
        self.assertEqual(self.llamar("POST", "/api/activacion/respuesta", {"texto": 5})[0], 400)
        self.assertEqual(self.llamar("GET", "/api/activacion/respuesta")[0], 405)

    def test_config_trae_ia_y_nunca_la_llave(self):
        self.gasto.ajustar(1_234_567)
        _, c, crudo = self.llamar("GET", "/api/config")
        self.assertEqual(c["ia"], {"configurada": True, "modelo": "grok-4.3", "gastoUSD": 1.2346, "topeUSD": 25})
        self.assertNotIn(LLAVE, crudo)
        self.assertNotIn("xai-", crudo)
        self.assertNotIn("llave", json.dumps(c["ia"]))

    def test_config_sin_llave(self):
        app = api.App(TablaMemoria(), {"PAGOS_PROVEEDOR": "mock"})
        c = json.loads(app.manejar({"rawPath": "/api/config", "requestContext": {"http": {"method": "GET"}},
                                    "headers": {}})["body"])
        self.assertEqual(c["ia"], {"configurada": False, "modelo": "grok-4.3", "gastoUSD": 0, "topeUSD": 25})

    def test_la_llave_se_lee_del_secreto_inscrito_pey(self):
        env = api.EnvLambda({}, lambda: {"grokApiKey": LLAVE})
        self.assertEqual(env["GROK_API_KEY"], LLAVE)
        self.assertIsNone(api.EnvLambda({}, lambda: {"grokApiKey": ""}).get("GROK_API_KEY"))
        # Una GROK_API_KEY en el entorno de la Lambda no cuenta: solo la del secreto.
        self.assertIsNone(api.EnvLambda({"GROK_API_KEY": "otra"}, lambda: {}).get("GROK_API_KEY"))


if __name__ == "__main__":
    unittest.main()
