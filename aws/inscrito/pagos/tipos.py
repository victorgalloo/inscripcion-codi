"""PagosCoDi: la única puerta entre el CRM de admisiones y CoDi® (port de `src/pagos/tipos.ts`).

El resto del sistema (agente, tablero, conciliación) solo conoce esta interfaz. Hay dos implementaciones:

  - `PagosCoDiMock` (pagos/mock.py): CoDi SIMULADO, el de la demo pública. No mueve dinero.
  - `PagosCoDiPey`  (pagos/pey.py):  cliente de la API pública de pey (https://docs.pey.mx).

Los datos viajan como diccionarios con las MISMAS llaves que el TypeScript (`montoMXN`, `referencia`,
`expiraEn`…): así el JSON que sale de la Lambda es idéntico al del Worker y `public/` no cambia.

Vocabulario CoDi (Reglas del SPEI, Banxico, Circular 8/2019): el colegio es el Cliente Beneficiario, la
familia el Cliente Emisor. El Mensaje de Cobro lleva Monto, Concepto, Referencia Numérica y Vigencia, y
llega por QR o como notificación push a la app bancaria ligada al celular de la familia.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Literal, Protocol, TypedDict

Proveedor = Literal["mock", "pey"]
Medio = Literal["push", "qr"]


class ErrorValidacion(ValueError):
    """Datos de un cobro o de un webhook que no cumplen las reglas de CoDi o del proyecto."""


class SolicitudCobro(TypedDict):
    """Datos de un Mensaje de Cobro CoDi."""

    montoMXN: float  # > 0 y <= 1,000,000
    concepto: str  # 1 a 40 caracteres, sin datos del menor
    referencia: str  # 1 a 7 dígitos: la llave de conciliación
    vigenciaSegundos: int  # mínimo 360 en pey
    metadatos: dict[str, str]  # pey los devuelve en el webhook


class CobroQR(TypedDict):
    proveedor: Proveedor
    id: str  # IDC de Banxico
    qrString: str
    montoMXN: float
    concepto: str
    referencia: str
    expiraEn: int  # unix s


class CobroPush(TypedDict):
    proveedor: Proveedor
    celular: str  # enmascarado
    transaccionId: str
    folioCodi: str
    montoMXN: float
    concepto: str
    referencia: str
    expiraEn: int


class PagoRecibido(TypedDict, total=False):
    """Evento normalizado «llegó un pago CoDi». Es lo que consume la conciliación."""

    medio: Medio
    transaccionId: str
    cobroId: str  # IDC del QR pagado (solo QR)
    montoMXN: float
    referencia: str
    concepto: str
    pagadoEn: int
    claveRastreo: str
    clabeOrdenante: str  # YA enmascarada
    metadatos: dict[str, str]


class EstadoTransaccion(TypedDict, total=False):
    id: str
    estado: Literal["PENDIENTE", "PAGADO"]
    montoMXN: float
    pagadoEn: int


class EstadoCobro(TypedDict, total=False):
    estado: Literal["PENDIENTE", "PAGADO"]
    transaccionId: str
    montoMXN: float
    referencia: str  # metadata.numRef de pey, si viene
    pagadoEn: int
    claveRastreo: str


class PagosCoDi(Protocol):
    proveedor: Proveedor

    def crear_cobro_push(self, celular: str, solicitud: SolicitudCobro) -> CobroPush: ...
    def crear_cobro_qr(self, solicitud: SolicitudCobro) -> CobroQR: ...
    def consultar_transaccion(self, id_: str) -> EstadoTransaccion: ...
    def estado_cobro(self, cobro: dict[str, Any]) -> EstadoCobro: ...
    def interpretar_webhook(self, payload: Any) -> PagoRecibido: ...


def es_numero(n: Any) -> bool:
    return isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n)


def validar_solicitud(s: dict[str, Any]) -> None:
    """Validaciones comunes a cualquier proveedor (reglas de CoDi vía pey)."""
    monto = s.get("montoMXN")
    if not (es_numero(monto) and 0 < monto <= 1_000_000):
        raise ErrorValidacion("El monto debe ser mayor a 0 y hasta 1,000,000 MXN")
    if abs(round(monto * 100) - monto * 100) > 1e-6:
        raise ErrorValidacion("El monto admite máximo dos decimales")
    if not re.fullmatch(r"[0-9]{1,7}", str(s.get("referencia") or "")):
        raise ErrorValidacion("La referencia numérica debe tener de 1 a 7 dígitos")
    vigencia = s.get("vigenciaSegundos")
    if not isinstance(vigencia, int) or isinstance(vigencia, bool) or vigencia < 360:
        raise ErrorValidacion("La vigencia mínima es de 360 segundos")
    validar_concepto(str(s.get("concepto") or ""))
    if len(s.get("metadatos") or {}) > 50:
        raise ErrorValidacion("Máximo 50 metadatos")


# Concepto de pago: hasta 40 caracteres en la app móvil (Circular 3/2012, art. 17 Ter, fracc. IX).
CONCEPTO_MAX = 40


def validar_concepto(concepto: str) -> None:
    if not concepto.strip():
        raise ErrorValidacion("El concepto es obligatorio")
    if len(concepto) > CONCEPTO_MAX:
        raise ErrorValidacion(f"El concepto admite máximo {CONCEPTO_MAX} caracteres")


# Vigencia que usa este proyecto: de 30 a 60 minutos (pey acepta desde 360 s).
VIGENCIA_MIN_SEGUNDOS = 30 * 60
VIGENCIA_MAX_SEGUNDOS = 60 * 60


def _sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if not "\u0300" <= c <= "\u036f").lower()


def validar_politica_cobro(s: dict[str, Any], monto_confirmado_mxn: Any,
                           datos_privados: list[str] | None = None) -> None:
    """Reglas de negocio encima de las de pey (docs/regulacion.md): monto EXACTO al confirmado,
    vigencia de 30 a 60 min y concepto sin datos personales (p. ej. el nombre del menor)."""
    validar_solicitud(s)
    if not (es_numero(monto_confirmado_mxn) and abs(s["montoMXN"] - monto_confirmado_mxn) < 0.005):
        raise ErrorValidacion("El monto del cobro debe ser igual al que confirmó la familia")
    if not VIGENCIA_MIN_SEGUNDOS <= s["vigenciaSegundos"] <= VIGENCIA_MAX_SEGUNDOS:
        raise ErrorValidacion("La vigencia debe ser de 30 a 60 minutos")
    concepto = _sin_acentos(s["concepto"])
    for dato in datos_privados or []:
        if len(dato.strip()) >= 3 and _sin_acentos(dato.strip()) in concepto:
            raise ErrorValidacion("El concepto no debe llevar datos personales (p. ej. el nombre del menor)")


def validar_celular(celular: Any) -> None:
    if not isinstance(celular, str) or not re.fullmatch(r"[0-9]{10}", celular):
        raise ErrorValidacion("El celular debe tener 10 dígitos")


def enmascarar_celular(celular: str) -> str:
    return "•• •••• ••" + celular[-2:]


def enmascarar_clabe(clabe: str | None) -> str | None:
    """CLABE enmascarada: solo los últimos 4 dígitos (criterio de la CUB, art. 316 Bis 1)."""
    d = re.sub(r"\D", "", clabe or "")
    return "•••• •••• •••• ••" + d[-4:] if len(d) >= 4 else None
