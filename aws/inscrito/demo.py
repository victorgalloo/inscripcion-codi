"""Datos de DEMOSTRACIÓN (port de `src/demo.ts`). Todo es inventado: escuela, familias, montos y celular."""

from __future__ import annotations

from typing import Any

ESCUELA_DEMO = {
    "nombre": "Colegio Aurora (demo)",
    # Razón social EXACTA del titular de la CLABE: es el «Beneficiario» que la familia ve en su app
    # bancaria, y el agente la repite igual en WhatsApp antes del cobro.
    "razonSocial": "Colegio Aurora, S.C. (demo)",
    "ciclo": "2027-28",
}

# Catálogo de cuotas ficticio. El monto lo decide el servidor, nunca el navegador. $4,850 queda muy por
# debajo de 1,500 UDIS (Mediana Cuantía, CUB art. 314): la familia no se topa con pasos extra de su banco.
CUOTA_INSCRIPCION = {
    "grado": "1° primaria",
    "montoMXN": 4850,
    # ≤ 40 caracteres, sin datos del menor. Sin acentos ni símbolos: viaja en la orden SPEI.
    "concepto": "Inscripcion 2027-28 1o primaria",
}

# Celular ficticio de la familia de la demo (no es un número real).
CELULAR_DEMO = "0000000042"

# 30 min: dentro del rango de 30–60 min que usa el proyecto (pey acepta desde 360 s).
VIGENCIA_SEGUNDOS = 30 * 60

# Contactos ficticios del modo «Cobrar a un contacto» (whatsapp_flow.py): los lista /api/config y los ofrece
# la pantalla del Flow.
CONTACTOS_DEMO = [
    {"id": "mariana", "nombre": "Mariana López (demo)", "celular": "0000000101"},
    {"id": "jorge", "nombre": "Jorge Ramírez (demo)", "celular": "0000000102"},
    {"id": "lucia", "nombre": "Lucía Torres (demo)", "celular": "0000000103"},
]


def leads_de_ejemplo() -> list[dict[str, Any]]:
    return [
        {"id": "ej-1", "familia": "Familia Navarro", "grado": "3° primaria", "canal": "WhatsApp", "etapa": "nuevo"},
        {"id": "ej-2", "familia": "Familia Ibarra", "grado": "Kínder 2", "canal": "WhatsApp", "etapa": "informes"},
        {"id": "ej-3", "familia": "Familia Salas", "grado": "1° secundaria", "canal": "WhatsApp", "etapa": "cobro_enviado"},
        {
            "id": "ej-4", "familia": "Familia Cordero", "grado": "2° primaria", "canal": "WhatsApp", "etapa": "pagado",
            "pago": {"medio": "push", "transaccionId": "DEMO-EJEMPLO", "montoMXN": 4850, "comisionMXN": 0,
                     "pagadoEn": 0, "conciliadoEn": 0},
        },
    ]


# Instante ficticio en que Navarro y Salas dijeron que sí al cobro por CoDi (20-nov-2026 10:00, hora del centro).
ACEPTO_DEMO = 1_795_190_400


def planes_de_ejemplo() -> list[dict[str, Any]]:
    """Familias ficticias del agente de cobranza. Navarro y Salas tienen CoDi y aceptaron recibir ahí la
    colegiatura (push). Ibarra no tiene CoDi: entra el agente de adopción y, mientras no active CoDi y diga que sí,
    solo recibe mensajes (sin push)."""
    base = {"celular": CELULAR_DEMO, "montoMXN": 4850, "diaDePago": 5, "descuentoProntoPagoMXN": 150}
    acepto = {"codiActivo": True, "aceptoCobroCodi": True, "aceptoEn": ACEPTO_DEMO}
    return [
        {**base, "familiaId": "fam-navarro", "alumno": "Sofía", **acepto},
        {**base, "familiaId": "fam-ibarra", "alumno": "Mateo", "codiActivo": False, "aceptoCobroCodi": False},
        {**base, "familiaId": "fam-salas", "alumno": "Lucía", **acepto, "montoMXN": 5200},
    ]
