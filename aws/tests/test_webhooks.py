"""Paridad con test/webhooks.test.ts (6 casos)."""

import base64
import json
import unittest

from _base import sys  # noqa: F401 — agrega aws/ al path
from inscrito.webhooks import firmar_webhook, verificar_webhook

# Secreto de PRUEBA: "whsec_" + base64("solo-para-tests-0123456789abcdef").
SECRETO = "whsec_" + base64.b64encode(b"solo-para-tests-0123456789abcdef").decode()
CUERPO = json.dumps({"type": "codi.pn.payment_received", "amount": 4850}, separators=(",", ":"))


def encabezados(ts, secreto=SECRETO, body=CUERPO):
    return {"webhook-id": "msg_1", "webhook-timestamp": str(ts),
            "webhook-signature": firmar_webhook(secreto, "msg_1", ts, body)}


class PruebasWebhooks(unittest.TestCase):
    def test_acepta_una_firma_valida(self):
        ts = 1_800_000_000
        self.assertEqual(verificar_webhook(SECRETO, encabezados(ts), CUERPO, ts + 10),
                         {"ok": True, "id": "msg_1", "timestamp": ts})

    def test_coincide_con_el_vector_de_ejemplo_de_standard_webhooks(self):
        # Vector publicado en github.com/standard-webhooks/standard-webhooks (spec).
        firma = firmar_webhook("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "msg_p5jXN8AQM9LWM0D4loKWxJek",
                               1614265330, '{"test": 2432232314}')
        self.assertEqual(firma, "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=")

    def test_rechaza_cuerpo_alterado(self):
        ts = 1_800_000_000
        self.assertFalse(verificar_webhook(SECRETO, encabezados(ts), CUERPO.replace("4850", "1"), ts)["ok"])

    def test_rechaza_otro_secreto(self):
        ts = 1_800_000_000
        otro = "whsec_" + base64.b64encode(b"otro-secreto-cualquiera-00000000").decode()
        self.assertFalse(verificar_webhook(SECRETO, encabezados(ts, otro), CUERPO, ts)["ok"])

    def test_rechaza_timestamps_viejos_replay(self):
        ts = 1_800_000_000
        self.assertEqual(verificar_webhook(SECRETO, encabezados(ts), CUERPO, ts + 3600),
                         {"ok": False, "motivo": "webhook-timestamp fuera de tolerancia"})

    def test_rechaza_si_faltan_encabezados(self):
        self.assertFalse(verificar_webhook(SECRETO, {}, CUERPO)["ok"])


if __name__ == "__main__":
    unittest.main()
