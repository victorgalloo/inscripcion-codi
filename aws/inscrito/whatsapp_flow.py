"""Endpoint de WhatsApp Flows (data_exchange): «Cobrar con CoDi» desde WhatsApp. Port de `src/whatsapp-flow.ts`.

Así habla Meta con el endpoint de un Flow (WhatsApp Business Platform · Cloud API, data_api_version 3.0; ver
developers.facebook.com/docs/whatsapp/flows/guides/implementingyourflowendpoint):

  POST {endpoint}
  X-Hub-Signature-256: sha256=<hex(HMAC-SHA256(app secret de Meta, cuerpo))>
  { "encrypted_flow_data": b64, "encrypted_aes_key": b64, "initial_vector": b64 }

  1. encrypted_aes_key = RSA-OAEP(SHA-256, MGF1 SHA-256) con la LLAVE PÚBLICA del negocio (la sube el negocio
     a Meta) de una llave AES-128 nueva por cada solicitud.
  2. encrypted_flow_data = AES-128-GCM(llave AES, IV de 16 bytes) del JSON; la etiqueta de 16 bytes va al final.
  3. La respuesta va cifrada con la MISMA llave AES y el IV invertido (cada byte XOR 0xFF), en base64, text/plain.
  Códigos: 421 = no se pudo descifrar (el cliente vuelve a bajar la llave pública) · 432 = firma inválida ·
           427 = flow_token ya no es válido.

Cifrado: la biblioteca estándar de Python trae HMAC y SHA-256 (la firma va con `hmac`), pero NO trae RSA-OAEP ni
AES-GCM. Para eso se usa `cryptography` (la misma que recomienda la guía de Meta para Python), que la Lambda
recibe como capa declarada en el stack de CDK (aws/capas/cripto). Se importa al usarse: el resto de la Lambda
(y la Lambda de la alarma) no la necesita.

Lo SIMULADO es el otro lado: en la demo no hay app de Meta ni número de WhatsApp Business; la Lambda hace de
cliente de WhatsApp (`cifrar_como_whatsapp`, `firmar_meta`) con una llave de demo.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import unicodedata
from typing import Any, Callable

from .demo import CONTACTOS_DEMO
from .pagos.tipos import CONCEPTO_MAX, enmascarar_celular


class ErrorDescifrado(Exception):
    pass


def _json(v: Any) -> str:
    """JSON.stringify: compacto y con UTF-8 tal cual."""
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


# ───────────────────────── firma X-Hub-Signature-256 ─────────────────────────

def firmar_meta(app_secret: str, cuerpo: str) -> str:
    """Firma de Meta: `sha256=` + hex(HMAC-SHA256(app secret, cuerpo crudo))."""
    return "sha256=" + hmac.new(app_secret.encode(), cuerpo.encode(), hashlib.sha256).hexdigest()


def verificar_firma_meta(app_secret: str, encabezado: str | None, cuerpo: str) -> bool:
    if not encabezado or not encabezado.startswith("sha256="):
        return False
    return hmac.compare_digest(encabezado.lower(), firmar_meta(app_secret, cuerpo))


# ───────────────────────── llaves RSA y cifrado (cryptography) ─────────────────────────

def _oaep():
    from cryptography.hazmat.primitives import hashes  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import padding  # noqa: PLC0415

    return padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


def _aes(llave: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: PLC0415

    return AESGCM(llave)


def importar_llave_privada(pem_o_base64: str):
    """Llave privada del negocio en PEM PKCS#8 («BEGIN PRIVATE KEY») o en base64 del DER. Meta sugiere
    `openssl genrsa`, que da PKCS#1; aquí (como en el Worker) se pide PKCS#8:
      openssl pkcs8 -topk8 -nocrypt -in privada.pem -out privada-pkcs8.pem"""
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: PLC0415

    pkcs1 = "La llave está en PKCS#1: conviértela a PKCS#8 (openssl pkcs8 -topk8 -nocrypt)"
    if "BEGIN RSA PRIVATE KEY" in pem_o_base64:
        raise ValueError(pkcs1)
    der = base64.b64decode(re.sub(r"\s+", "", re.sub(r"-----[^-]+-----", "", pem_o_base64)))
    llave = serialization.load_der_private_key(der, password=None)
    if not isinstance(llave, rsa.RSAPrivateKey):
        raise ValueError("La llave del Flow debe ser RSA")
    # Como WebCrypto (importKey "pkcs8"): solo PKCS#8; un DER en PKCS#1 también se rechaza.
    if llave.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()) != der:
        raise ValueError(pkcs1)
    return llave


def llave_publica_de(privada):
    """La pública (la que el negocio sube a Meta)."""
    return privada.public_key()


def publica_pem(publica) -> str:
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415

    return publica.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def _invertir_iv(iv: bytes) -> bytes:
    return bytes(b ^ 0xFF for b in iv)


def descifrar_solicitud(privada, cuerpo: dict[str, str]) -> dict[str, Any]:
    """Lado del NEGOCIO: descifra la solicitud que manda WhatsApp. `{"payload", "llave", "iv"}`."""
    try:
        llave = privada.decrypt(base64.b64decode(cuerpo["encrypted_aes_key"]), _oaep())
        if len(llave) != 16:
            raise ValueError("la llave AES debe ser de 128 bits")
        iv = base64.b64decode(cuerpo["initial_vector"])
        claro = _aes(llave).decrypt(iv, base64.b64decode(cuerpo["encrypted_flow_data"]), None)
        return {"payload": json.loads(claro.decode()), "llave": llave, "iv": iv}
    except Exception as e:  # noqa: BLE001 — cualquier falla de descifrado es un 421 para Meta
        raise ErrorDescifrado(str(e) or "no se pudo descifrar") from e


def cifrar_respuesta(respuesta: Any, llave: bytes, iv: bytes) -> str:
    """Lado del NEGOCIO: cifra la respuesta con la misma llave AES y el IV invertido."""
    return b64(_aes(llave).encrypt(_invertir_iv(iv), _json(respuesta).encode(), None))


def cifrar_como_whatsapp(publica, payload: Any) -> dict[str, Any]:
    """SOLO DEMO: lo que hace el cliente de WhatsApp: llave AES nueva, IV nuevo, RSA-OAEP con la pública."""
    llave, iv = os.urandom(16), os.urandom(16)
    datos = _aes(llave).encrypt(iv, _json(payload).encode(), None)
    cuerpo = {"encrypted_flow_data": b64(datos), "encrypted_aes_key": b64(publica.encrypt(llave, _oaep())),
              "initial_vector": b64(iv)}
    return {"cuerpo": cuerpo, "llave": llave, "iv": iv}


def descifrar_respuesta_como_whatsapp(texto_b64: str, llave: bytes, iv: bytes) -> Any:
    """SOLO DEMO: el cliente de WhatsApp descifra la respuesta del negocio."""
    return json.loads(_aes(llave).decrypt(_invertir_iv(iv), base64.b64decode(texto_b64), None).decode())


# ───────────────────────── protocolo ─────────────────────────

def _http(status: int, datos: Any) -> dict[str, Any]:
    return {"status": status, "cuerpo": _json(datos), "tipo": "application/json"}


def procesar_flow(cuerpo: str, firma: str | None, app_secret: str, llave_privada,
                  manejar: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Endpoint completo: firma → descifrado → ping / aviso de error / lógica → respuesta cifrada. Sin red ni
    almacenamiento: la lógica de negocio entra en `manejar(solicitud)` y devuelve `{"respuesta": …}` o
    `{"tokenInvalido": mensaje}`. Resultado: `{"status", "cuerpo", "tipo"}`."""
    if not verificar_firma_meta(app_secret, firma, cuerpo):
        return _http(432, {"error": "X-Hub-Signature-256 inválida"})
    try:
        c = json.loads(cuerpo)
        if not isinstance(c, dict) or not (c.get("encrypted_aes_key") and c.get("encrypted_flow_data") and c.get("initial_vector")):
            raise ValueError
    except ValueError:
        return _http(421, {"error": "Faltan encrypted_flow_data, encrypted_aes_key o initial_vector"})
    try:
        d = descifrar_solicitud(llave_privada, c)
    except ErrorDescifrado:
        # 421: el cliente de WhatsApp vuelve a bajar la llave pública y reintenta.
        return _http(421, {"error": "No se pudo descifrar la solicitud"})
    s = d["payload"] if isinstance(d["payload"], dict) else {}
    datos = s.get("data")
    if s.get("action") == "ping":
        respuesta = {"data": {"status": "active"}}  # health check de WhatsApp
    elif isinstance(datos, dict) and isinstance(datos.get("error"), str):
        respuesta = {"data": {"acknowledged": True}}  # aviso de error del cliente
    else:
        decision = manejar(s)
        if "tokenInvalido" in decision:
            return _http(427, {"error_msg": decision["tokenInvalido"]})
        respuesta = decision["respuesta"]
    return {"status": 200, "cuerpo": cifrar_respuesta(respuesta, d["llave"], d["iv"]), "tipo": "text/plain"}


# ───────────────────────── formulario «Cobrar con CoDi» ─────────────────────────

# Vigencias que ofrece el formulario (dentro de los 30–60 min del proyecto).
VIGENCIAS_MIN = (30, 60)
# Tope de la demo: $12,000, por debajo de 1,500 UDIS (Mediana Cuantía, CUB art. 314). Con pey el tope lo pone CoDi.
MONTO_MAX_CONTACTO = 12_000
# Pantalla del Flow y datos iniciales (respuesta a INIT). Ver docs/whatsapp-flow.json.
PANTALLA_COBRO = "COBRO"


def datos_pantalla_cobro(contactos: list[dict[str, str]] | None = None) -> dict[str, Any]:
    contactos = CONTACTOS_DEMO if contactos is None else contactos
    return {
        "contactos": [*({"id": c["id"], "title": c["nombre"], "description": enmascarar_celular(c["celular"])} for c in contactos),
                      {"id": "otro", "title": "Otro número (10 dígitos)"}],
        "vigencias": [{"id": str(m), "title": f"{m} min"} for m in VIGENCIAS_MIN],
        "concepto_max": CONCEPTO_MAX,
    }


def limpiar_concepto(concepto: str) -> str:
    """Concepto para la orden SPEI: sin acentos ni símbolos raros (no todos los bancos los muestran)."""
    s = "".join(c for c in unicodedata.normalize("NFD", concepto) if not "\u0300" <= c <= "\u036f")
    s = re.sub(r"[^A-Za-z0-9 .,\-/#()]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _texto(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _numero(texto: str) -> float:
    try:
        return float(texto) if texto.strip() else 0.0  # Number("") es 0 en JavaScript
    except ValueError:
        return float("nan")


def validar_formulario_cobro(data: dict[str, Any], contactos: list[dict[str, str]] | None = None,
                             solo_ficticios: bool = False, solo_celular: str | None = None,
                             monto_max: float | None = None) -> dict[str, Any]:
    """Valida lo que mandó el formulario (todo llega como texto). `solo_ficticios`: en la demo pública solo se
    aceptan números que empiezan con 0000, para que nadie escriba uno real. `solo_celular` y `monto_max` (modo
    pey): el único celular al que se cobra (el de prueba, sea escrito o de la lista) y el monto máximo (el de prueba).
    `{"ok": True, "contacto", "montoMXN", "concepto", "vigenciaSegundos"}` o `{"ok": False, "campo", "error"}`."""
    contactos = CONTACTOS_DEMO if contactos is None else contactos

    def mal(campo: str, error: str) -> dict[str, Any]:
        return {"ok": False, "campo": campo, "error": error}

    monto_texto = re.sub(r"[$,\s]", "", _texto(data.get("monto")))
    if not re.fullmatch(r"[0-9]+(\.[0-9]{1,2})?", monto_texto):
        return mal("monto", "Escribe el monto en pesos, con máximo dos decimales")
    monto = float(monto_texto)
    monto = int(monto) if monto.is_integer() else monto
    if not monto > 0:
        return mal("monto", "El monto debe ser mayor a $0")
    if monto > MONTO_MAX_CONTACTO:
        return mal("monto", "En la demo, el monto máximo es $12,000.00")
    if monto_max is not None and not monto <= monto_max:
        return mal("monto", f"Con pey en pruebas, el monto máximo es ${monto_max:,.2f}")

    original = _texto(data.get("concepto")).strip()
    if not original:
        return mal("concepto", "Escribe el concepto del cobro")
    if len(original) > CONCEPTO_MAX:
        return mal("concepto", f"El concepto admite máximo {CONCEPTO_MAX} caracteres")
    concepto = limpiar_concepto(original)
    if not concepto:
        return mal("concepto", "El concepto debe llevar letras o números")

    escrito = re.sub(r"[\s-]", "", _texto(data.get("celular")))
    elegido = _texto(data.get("contacto"))
    if elegido == "otro" or (not elegido and escrito):
        if not re.fullmatch(r"[0-9]{10}", escrito):
            return mal("celular", "El celular debe tener 10 dígitos")
        if solo_ficticios and not escrito.startswith("0000"):
            return mal("celular", "En la demo usa un número ficticio que empiece con 0000")
        contacto = {"nombre": f"Contacto {enmascarar_celular(escrito)}", "celular": escrito}
    else:
        c = next((x for x in contactos if x["id"] == elegido), None)
        if not c:
            return mal("contacto", "Elige un contacto o escribe su número")
        contacto = {"nombre": c["nombre"], "celular": c["celular"]}
    if solo_celular is not None and contacto["celular"] != solo_celular:
        return mal("celular" if escrito else "contacto", "Con pey en pruebas, solo se cobra al celular de prueba")

    vigencia = _numero(_texto(data.get("vigencia")))
    if vigencia not in VIGENCIAS_MIN:
        return mal("vigencia", "La vigencia debe ser de 30 o 60 minutos")
    return {"ok": True, "contacto": contacto, "montoMXN": monto, "concepto": concepto, "vigenciaSegundos": int(vigencia) * 60}


# ───────────────────────── flow_token ─────────────────────────

def nuevo_flow_token(escuela: str) -> str:
    """El flow_token lo genera el NEGOCIO al mandar el mensaje de Flow (Cloud API) y WhatsApp lo devuelve en cada
    solicitud: es la sesión. Aquí: `<escuela>.<32 hex al azar>` (impredecible)."""
    return f"{escuela}.{os.urandom(16).hex()}"


def escuela_de_flow_token(token: Any) -> str | None:
    m = re.fullmatch(r"(demo-[a-z0-9]{8,24})\.[0-9a-f]{32}", _texto(token))
    return m.group(1) if m else None
