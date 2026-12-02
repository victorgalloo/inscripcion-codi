"""Endpoint del WhatsApp Flow (whatsapp_flow.py). Paridad con test/whatsapp-flow.test.ts.

Como el TS cruza WebCrypto contra node:crypto, aquí «Meta» cifra con otra vía de `cryptography`: la API de
bajo nivel `Cipher(AES, GCM)` (la del ejemplo de Python de la guía de Meta) y la llave pública serializada y
vuelta a cargar; el endpoint usa `AESGCM`. La firma de Meta se calcula aparte con `hmac`."""

import base64
import hashlib
import hmac
import json
import os
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from inscrito.demo import CONTACTOS_DEMO
from inscrito.whatsapp_flow import (
    cifrar_como_whatsapp,
    descifrar_respuesta_como_whatsapp,
    descifrar_solicitud,
    escuela_de_flow_token,
    firmar_meta,
    importar_llave_privada,
    limpiar_concepto,
    llave_publica_de,
    nuevo_flow_token,
    procesar_flow,
    validar_formulario_cobro,
    verificar_firma_meta,
)

PRIVADA = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = PRIVADA.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
PUBLICA_META = serialization.load_pem_public_key(PRIVADA.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
APP_SECRET = "app-secret-de-prueba"


def cifrar_como_meta(payload):
    """«Meta»: AES-128-GCM con la API de bajo nivel + RSA-OAEP-256 con la pública."""
    llave, iv = os.urandom(16), os.urandom(16)
    c = Cipher(algorithms.AES(llave), modes.GCM(iv)).encryptor()
    datos = c.update(json.dumps(payload).encode()) + c.finalize() + c.tag
    oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    cuerpo = json.dumps({"encrypted_flow_data": base64.b64encode(datos).decode(),
                         "encrypted_aes_key": base64.b64encode(PUBLICA_META.encrypt(llave, oaep)).decode(),
                         "initial_vector": base64.b64encode(iv).decode()})
    return cuerpo, llave, iv


def descifrar_respuesta_como_meta(texto, llave, iv):
    datos = base64.b64decode(texto)
    d = Cipher(algorithms.AES(llave), modes.GCM(bytes(b ^ 0xFF for b in iv), datos[-16:])).decryptor()
    return json.loads(d.update(datos[:-16]) + d.finalize())


def firma_hmac(cuerpo):
    return "sha256=" + hmac.new(APP_SECRET.encode(), cuerpo.encode(), hashlib.sha256).hexdigest()


def endpoint(manejar=lambda s: {"respuesta": {"screen": "COBRO", "data": {}}}):
    privada = importar_llave_privada(PEM)
    return lambda cuerpo, firma=...: procesar_flow(cuerpo, firma_hmac(cuerpo) if firma is ... else firma,
                                                    APP_SECRET, privada, manejar)


BASE = {"monto": "350", "concepto": "Colegiatura noviembre", "contacto": "mariana", "vigencia": "30"}


class PruebasWhatsappFlow(unittest.TestCase):
    def test_firma_x_hub_signature_256_igual_a_la_de_hmac_rechaza_otra(self):
        cuerpo = '{"a":1}'
        self.assertEqual(firmar_meta(APP_SECRET, cuerpo), firma_hmac(cuerpo))
        self.assertTrue(verificar_firma_meta(APP_SECRET, firma_hmac(cuerpo), cuerpo))
        self.assertFalse(verificar_firma_meta(APP_SECRET, firma_hmac(cuerpo), '{"a":2}'))
        self.assertFalse(verificar_firma_meta("otro", firma_hmac(cuerpo), cuerpo))
        self.assertFalse(verificar_firma_meta(APP_SECRET, None, cuerpo))

    def test_descifra_una_solicitud_cifrada_por_meta_y_responde_con_el_iv_invertido(self):
        payload = {"version": "3.0", "action": "data_exchange", "screen": "COBRO", "data": {"monto": "350"}, "flow_token": "t"}
        cuerpo, llave, iv = cifrar_como_meta(payload)
        recibido = []

        def manejar(s):
            recibido.append(s)
            return {"respuesta": {"screen": "SUCCESS", "data": {"ok": True}}}

        r = endpoint(manejar)(cuerpo)
        self.assertEqual(r["status"], 200)
        self.assertEqual(r["tipo"], "text/plain")
        self.assertEqual(recibido, [payload])
        self.assertEqual(descifrar_respuesta_como_meta(r["cuerpo"], llave, iv), {"screen": "SUCCESS", "data": {"ok": True}})

    def test_ida_y_vuelta_con_el_cliente_simulado_y_la_publica_derivada_de_la_privada(self):
        privada = importar_llave_privada(PEM)
        c = cifrar_como_whatsapp(llave_publica_de(privada), {"version": "3.0", "action": "INIT", "flow_token": "x"})
        self.assertEqual(descifrar_solicitud(privada, c["cuerpo"])["payload"], {"version": "3.0", "action": "INIT", "flow_token": "x"})
        r = endpoint()(json.dumps(c["cuerpo"]))
        self.assertEqual(descifrar_respuesta_como_whatsapp(r["cuerpo"], c["llave"], c["iv"]), {"screen": "COBRO", "data": {}})

    def test_codigos_de_meta_432_firma_invalida_421_no_se_puede_descifrar_427_flow_token_invalido(self):
        ep = endpoint(lambda s: {"tokenInvalido": "Este cobro ya se envió"})
        cuerpo, _, _ = cifrar_como_meta({"version": "3.0", "action": "data_exchange", "data": {}, "flow_token": "t"})
        self.assertEqual(ep(cuerpo, "sha256=00")["status"], 432)
        self.assertEqual(ep(cuerpo, None)["status"], 432)
        roto = json.dumps({**json.loads(cuerpo), "encrypted_flow_data": base64.b64encode(b"basura").decode()})
        self.assertEqual(ep(roto)["status"], 421)
        self.assertEqual(ep("{}")["status"], 421)
        r = ep(cuerpo)
        self.assertEqual(r["status"], 427)
        self.assertEqual(json.loads(r["cuerpo"]), {"error_msg": "Este cobro ya se envió"})

    def test_health_check_ping_y_aviso_de_error_del_cliente_no_tocan_la_logica_de_negocio(self):
        def no_debe_llamarse(_s):
            raise AssertionError("no debe llamarse")

        ep = endpoint(no_debe_llamarse)
        cuerpo, llave, iv = cifrar_como_meta({"version": "3.0", "action": "ping"})
        self.assertEqual(descifrar_respuesta_como_meta(ep(cuerpo)["cuerpo"], llave, iv), {"data": {"status": "active"}})
        cuerpo, llave, iv = cifrar_como_meta({"version": "3.0", "action": "data_exchange", "flow_token": "t",
                                              "data": {"error": "x", "error_message": "y"}})
        self.assertEqual(descifrar_respuesta_como_meta(ep(cuerpo)["cuerpo"], llave, iv), {"data": {"acknowledged": True}})

    def test_llave_pkcs1_mensaje_claro_para_convertirla(self):
        pkcs1 = PRIVADA.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                      serialization.NoEncryption()).decode()
        self.assertRaisesRegex(ValueError, "PKCS#8", importar_llave_privada, pkcs1)
        # Además (Python): el DER de PKCS#1 en base64 también se rechaza, como en WebCrypto; el de PKCS#8 entra.
        der1 = PRIVADA.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.TraditionalOpenSSL,
                                     serialization.NoEncryption())
        self.assertRaisesRegex(ValueError, "PKCS#8", importar_llave_privada, base64.b64encode(der1).decode())
        der8 = PRIVADA.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        self.assertIsNotNone(importar_llave_privada(base64.b64encode(der8).decode()))

    def test_formulario_valido_contacto_del_directorio(self):
        self.assertEqual(validar_formulario_cobro(BASE), {
            "ok": True, "contacto": {"nombre": CONTACTOS_DEMO[0]["nombre"], "celular": CONTACTOS_DEMO[0]["celular"]},
            "montoMXN": 350, "concepto": "Colegiatura noviembre", "vigenciaSegundos": 1800})

    def test_formulario_monto_con_signo_y_comas_dos_decimales_mayor_a_0_y_hasta_12000(self):
        def monto(m):
            return validar_formulario_cobro({**BASE, "monto": m})

        self.assertEqual(monto("$1,250.50")["montoMXN"], 1250.5)
        for m in ("", "0", "-5", "12.345", "abc", "12000.01"):
            self.assertIs(monto(m)["ok"], False, m)
        self.assertIs(monto("12000")["ok"], True)

    def test_formulario_concepto_obligatorio_hasta_40_caracteres_sin_acentos_para_la_orden_spei(self):
        self.assertIs(validar_formulario_cobro({**BASE, "concepto": "x" * 40})["ok"], True)
        self.assertEqual(validar_formulario_cobro({**BASE, "concepto": "x" * 41}),
                         {"ok": False, "campo": "concepto", "error": "El concepto admite máximo 40 caracteres"})
        self.assertIs(validar_formulario_cobro({**BASE, "concepto": "   "})["ok"], False)
        self.assertEqual(limpiar_concepto("Inscripción niño 2° 🎒"), "Inscripcion nino 2")

    def test_formulario_otro_numero_de_10_digitos_en_la_demo_solo_ficticios(self):
        def otro(celular, solo_ficticios=True):
            return validar_formulario_cobro({**BASE, "contacto": "otro", "celular": celular}, solo_ficticios=solo_ficticios)

        ok = otro("0000 000 777")
        self.assertTrue(ok["ok"] and ok["contacto"]["celular"] == "0000000777" and ok["contacto"]["nombre"] == "Contacto •• •••• ••77")
        self.assertIs(otro("123")["ok"], False)
        self.assertEqual(otro("5512345678"), {"ok": False, "campo": "celular",
                                              "error": "En la demo usa un número ficticio que empiece con 0000"})
        self.assertIs(otro("5512345678", False)["ok"], True)
        self.assertIs(validar_formulario_cobro({**BASE, "contacto": "nadie"})["ok"], False)

    def test_formulario_vigencia_solo_30_o_60_min(self):
        self.assertEqual(validar_formulario_cobro({**BASE, "vigencia": "60"})["vigenciaSegundos"], 3600)
        for v in ("", "15", "45", "90"):
            self.assertIs(validar_formulario_cobro({**BASE, "vigencia": v})["ok"], False, v)

    def test_flow_token_impredecible_y_ligado_a_la_sesion_de_demo(self):
        t = nuevo_flow_token("demo-abcdefgh12")
        self.assertRegex(t, r"^demo-abcdefgh12\.[0-9a-f]{32}$")
        self.assertNotEqual(t, nuevo_flow_token("demo-abcdefgh12"))
        self.assertEqual(escuela_de_flow_token(t), "demo-abcdefgh12")
        for malo in ("", "demo-abc.123", "x.0123456789abcdef0123456789abcdef", None):
            self.assertIsNone(escuela_de_flow_token(malo))


if __name__ == "__main__":
    unittest.main()
