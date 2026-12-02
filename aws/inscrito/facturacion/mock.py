"""FacturacionMock: timbrado SIMULADO para la demo pública. Port de `src/facturacion/mock.ts`.

No habla con ningún proveedor ni con el SAT. Devuelve facturas con la MISMA forma que la respuesta canónica
(facturacion/tipos.py), con un UUID de forma real, y arma un PDF y un XML de muestra marcados «SIMULADO, sin
validez fiscal». Así el agente facturador, el tablero y las rutas corren el mismo código que en producción.
Cambiar a un proveedor real = FACTURACION_PROVEEDOR="http" (o una clase nueva).
"""

from __future__ import annotations

import copy
import time
import uuid as uuidlib
from datetime import datetime, timezone
from typing import Any, Callable

from ..cobranza import OFFSET_CDMX_SEG
from .tipos import Factura, SolicitudFactura, validar_cancelacion

LEYENDA_SIMULADO = "SIMULADO, sin validez fiscal"


class FacturacionMock:
    proveedor = "mock"

    def __init__(self, ahora: Callable[[], int] | None = None, uuid: Callable[[], str] | None = None):
        self._ahora = ahora or (lambda: int(time.time()))
        self._uuid = uuid or (lambda: str(uuidlib.uuid4()).upper())
        # Emitidas en esta instancia (para consultar/cancelar e idempotencia en pruebas).
        self._emitidas: dict[str, Factura] = {}

    def emitir(self, s: SolicitudFactura) -> Factura:
        previa = next((f for f in self._emitidas.values() if f["llave"] == s["llave"]), None)
        if previa:
            return copy.deepcopy(previa)  # idempotente por llave, como se le pide a un proveedor real
        id_ = "fac_demo_" + self._uuid()[:8].lower()
        f: Factura = {
            "proveedor": "mock",
            "id": id_,
            "llave": s["llave"],
            "uuid": self._uuid(),
            "estado": "timbrada",
            "emisor": {"rfc": s["emisor"]["rfc"], "nombre": s["emisor"]["nombre"]},
            "receptor": {"rfc": s["receptor"]["rfc"], "nombre": s["receptor"]["nombre"], "usoCfdi": s["receptor"]["usoCfdi"]},
            "publicoEnGeneral": s["publicoEnGeneral"],
            # Sin el complemento IEDU: el nombre y la CURP del alumno no se guardan.
            "conceptos": [{"claveProdServ": c["claveProdServ"], "descripcion": c["descripcion"], "importe": c["importe"]}
                          for c in s["conceptos"]],
            "subtotal": s["subtotal"],
            "total": s["total"],
            "moneda": "MXN",
            "formaPago": s["formaPago"],
            "metodoPago": s["metodoPago"],
            # Ligas internas: las sirve esta misma Lambda (GET /api/facturas/{id}/pdf y /xml).
            "pdfUrl": f"/api/facturas/{id_}/pdf",
            "xmlUrl": f"/api/facturas/{id_}/xml",
            "emitidaEn": self._ahora(),
            "metadatos": dict(s["metadatos"]),
        }
        self._emitidas[id_] = f
        return copy.deepcopy(f)

    def consultar(self, id_: str) -> Factura:
        f = self._emitidas.get(id_)
        if not f:
            raise LookupError("Factura no encontrada (mock)")
        return copy.deepcopy(f)

    def cancelar(self, id_: str, c: dict[str, Any]) -> Factura:
        validar_cancelacion(c)
        f = self._emitidas.get(id_)
        # Cada petición crea su propia instancia: si no la conoce, la cancelación igual procede.
        base = f or {"id": id_, "estado": "timbrada"}
        cancelada = {**base, "estado": "cancelada", "canceladaEn": self._ahora(), "motivoCancelacion": c["motivo"]}
        if c.get("folioSustitucion"):
            cancelada["sustituidaPor"] = c["folioSustitucion"]
        if f:
            self._emitidas[id_] = cancelada
        return copy.deepcopy(cancelada)

    def archivo(self, f: Factura, formato: str) -> dict[str, Any]:
        if formato == "pdf":
            return {"tipo": "application/pdf", "cuerpo": pdf_de_muestra(f)}
        return {"tipo": "application/xml; charset=utf-8", "cuerpo": xml_de_muestra(f)}


_XML = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;"}


def _xml(s: str) -> str:
    return "".join(_XML.get(c, c) for c in s)


def fecha_iso(unix: int) -> str:
    """Fecha del CFDI: hora local del lugar de expedición (centro de México), sin zona."""
    return datetime.fromtimestamp(unix + OFFSET_CDMX_SEG, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _dinero(n: float) -> str:
    return f"{n:.2f}"


def xml_de_muestra(f: Factura) -> str:
    """XML con la forma de un CFDI 4.0 timbrado. SIN sello ni certificado: no es un CFDI válido."""
    conceptos = "\n".join(
        f'    <cfdi:Concepto ClaveProdServ="{_xml(c["claveProdServ"])}" Cantidad="1" ClaveUnidad="E48" '
        f'Descripcion="{_xml(c["descripcion"])}" ValorUnitario="{_dinero(c["importe"])}" Importe="{_dinero(c["importe"])}" ObjetoImp="02">\n'
        f'      <cfdi:Impuestos><cfdi:Traslados><cfdi:Traslado Base="{_dinero(c["importe"])}" Impuesto="002" TipoFactor="Exento"/></cfdi:Traslados></cfdi:Impuestos>\n'
        "    </cfdi:Concepto>"
        for c in f["conceptos"]
    )
    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        f"<!-- {LEYENDA_SIMULADO}. Muestra generada por la demo de Inscrito: sin sello, sin certificado y sin timbre del SAT. -->",
        f'<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Version="4.0" Fecha="{fecha_iso(f["emitidaEn"])}" '
        f'FormaPago="{_xml(f["formaPago"])}" SubTotal="{_dinero(f["subtotal"])}" Moneda="MXN" Total="{_dinero(f["total"])}" '
        f'TipoDeComprobante="I" Exportacion="01" MetodoPago="{f["metodoPago"]}" Sello="{LEYENDA_SIMULADO}" Certificado="" '
        'NoCertificado="00000000000000000000">',
        f'  <cfdi:Emisor Rfc="{_xml(f["emisor"]["rfc"])}" Nombre="{_xml(f["emisor"]["nombre"])}"/>',
        f'  <cfdi:Receptor Rfc="{_xml(f["receptor"]["rfc"])}" Nombre="{_xml(f["receptor"]["nombre"])}" UsoCFDI="{_xml(f["receptor"]["usoCfdi"])}"/>',
        "  <cfdi:Conceptos>",
        conceptos,
        "  </cfdi:Conceptos>",
        f'  <cfdi:Impuestos><cfdi:Traslados><cfdi:Traslado Base="{_dinero(f["subtotal"])}" Impuesto="002" TipoFactor="Exento"/></cfdi:Traslados></cfdi:Impuestos>',
        f'  <cfdi:Complemento><Timbre UUID="{_xml(f.get("uuid") or "")}" Estado="{f["estado"]}" Leyenda="{LEYENDA_SIMULADO}"/></cfdi:Complemento>',
        "</cfdi:Comprobante>",
        "",
    ])


def _latin1(s: str) -> str:
    """Texto apto para Helvetica/WinAnsi: deja latin-1 (acentos, ñ, ·) y quita lo demás."""
    return "".join(c for c in s if "\x20" <= c <= "\x7e" or "\xa0" <= c <= "\xff")


def _pdf_texto(s: str) -> str:
    return "".join("\\" + c if c in "\\()" else c for c in _latin1(s))


def pdf_de_muestra(f: Factura) -> bytes:
    """PDF de una página con los datos de la factura y la leyenda SIMULADO."""
    lineas: list[tuple[int, str]] = [
        (16, f"FACTURA DE MUESTRA - {LEYENDA_SIMULADO.upper()}"),
        (10, "CFDI 4.0 de ingreso generado por la demo de Inscrito. No tiene sello ni timbre del SAT."),
        (10, ""),
        (11, f"Folio fiscal (UUID): {f.get('uuid') or 'pendiente'}"),
        (11, f"Estado: {f['estado']}"),
        (11, f"Emisor: {f['emisor']['nombre']} · RFC {f['emisor']['rfc']}"),
        (11, f"Receptor: {f['receptor']['nombre']} · RFC {f['receptor']['rfc']} · Uso {f['receptor']['usoCfdi']}"),
        (11, f"Fecha: {fecha_iso(f['emitidaEn'])}"),
        (11, f"Forma de pago {f['formaPago']} (transferencia, CoDi/SPEI) · Método {f['metodoPago']} · Moneda MXN"),
        (10, ""),
        *[(11, f"{c['claveProdServ']} · {c['descripcion']} · ${_dinero(c['importe'])} · IVA exento") for c in f["conceptos"]],
        (10, ""),
        (11, f"Subtotal: ${_dinero(f['subtotal'])}    IVA: exento    Total: ${_dinero(f['total'])} MXN"),
    ]
    y = 790
    partes = []
    for tam, texto in lineas:
        partes.append(f"BT /F1 {tam} Tf 50 {y} Td ({_pdf_texto(texto)}) Tj ET")
        y -= tam + 10
    contenido = "\n".join(partes)
    objetos = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        f"<< /Length {len(contenido)} >>\nstream\n{contenido}\nendstream",
    ]
    # Todo es latin-1 (un byte por carácter): las posiciones del xref son índices de la cadena.
    pdf = "%PDF-1.4\n"
    posiciones = []
    for i, o in enumerate(objetos):
        posiciones.append(len(pdf))
        pdf += f"{i + 1} 0 obj\n{o}\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n"
    pdf += "".join(f"{p:010d} 00000 n \n" for p in posiciones)
    pdf += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return pdf.encode("latin-1")
