#!/usr/bin/env python3
"""Revisa el paquete de entrega del hackatón contra las reglas (§10).

Uso:  python3 docs/hackaton/entrega/verificar.py [--sin-red]

Sale con 0 solo si todo pasa. Revisa:
  - límites de palabras (descripción 500, instrucciones 1000, voz del video ~430);
  - que no queden pendientes marcados con ⟦ ⟧ en lo que se pega;
  - palabras que no pueden ir (nombre viejo, proveedores de facturación, frases que suenan a producto oficial);
  - que la demo pública responda y traiga lo que piden las instrucciones.
"""
from __future__ import annotations

import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

AQUI = Path(__file__).resolve().parent
GUION = AQUI.parent / "guion-video.md"
DEMO = "https://hackathoncodi.superleads.mx"  # demo de AWS (la que se entrega desde el 4-dic)
REPO = "https://github.com/victorgalloo/inscripcion-codi"

PIEZAS = [
    ("1-descripcion.md", "Descripción", 500),
    ("2-instrucciones.md", "Instrucciones", 1000),
    ("3-componentes.md", "Componentes previos", None),
    ("4-integrantes-y-enlaces.md", "Integrantes y enlaces", None),
]
# Unas 143 palabras por minuto en español hablado con calma: 3 minutos.
MAX_VOZ = 430

PROHIBIDO = [
    (r"inscripci[oó]n con codi", "nombre viejo del proyecto (§6.8)"),
    (r"facturapi|facturama|finkok|sw sapien|gigstack|facturalo|solucion factible", "proveedor de facturación"),
    (
        r"(?<!no es un )(producto|servicio|app|plataforma|soluci[oó]n|socio|aliado) oficial de (pey|banxico|banco de m[eé]xico)",
        "suena a producto oficial",
    ),
    (r"respaldad[oa] por (pey|banxico)", "suena a producto respaldado"),
]


def entre_marcas(texto: str) -> str | None:
    m = re.search(r"<!-- inicio -->(.*?)<!-- fin -->", texto, re.S)
    return m.group(1).strip() if m else None


def palabras(texto: str) -> int:
    sin_codigo = re.sub(r"```.*?```", lambda b: " ".join(b.group(0).split()), texto, flags=re.S)
    limpio = re.sub(r"[|*_`#>\-]+", " ", sin_codigo)
    return len([p for p in limpio.split() if re.search(r"\w", p)])


def voz_del_guion(texto: str) -> str:
    return " ".join(re.findall(r"\| «(.*?)» \|", texto))


def traer(url: str) -> tuple[int, str]:
    """Devuelve (código HTTP, cuerpo). Código 0 = no hubo respuesta."""
    try:
        pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (verificar-entrega)"})
        with urllib.request.urlopen(pedido, timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


def main() -> int:
    sin_red = "--sin-red" in sys.argv
    filas: list[tuple[str, str, str]] = []

    def anota(ok: bool | None, que: str, detalle: str) -> None:
        filas.append(("OK   " if ok else "AVISO" if ok is None else "FALTA", que, detalle))

    for archivo, nombre, limite in PIEZAS:
        ruta = AQUI / archivo
        if not ruta.exists():
            anota(False, nombre, "no existe el archivo")
            continue
        cuerpo = entre_marcas(ruta.read_text(encoding="utf-8"))
        if cuerpo is None:
            anota(False, nombre, "sin marcas de inicio y fin")
            continue
        n = palabras(cuerpo)
        if limite:
            anota(n <= limite, f"{nombre}: palabras", f"{n} de {limite}")
        pendientes = re.findall(r"⟦(.*?)⟧", cuerpo, re.S)
        anota(not pendientes, f"{nombre}: pendientes", f"{len(pendientes)} sin resolver" if pendientes else "ninguno")
        for patron, motivo in PROHIBIDO:
            hallado = re.search(patron, cuerpo, re.I)
            if hallado:
                anota(False, f"{nombre}: texto", f"«{hallado.group(0)}»: {motivo}")

    if GUION.exists():
        guion = GUION.read_text(encoding="utf-8")
        n = palabras(voz_del_guion(guion))
        anota(n <= MAX_VOZ, "Video: voz en off", f"{n} de {MAX_VOZ} palabras (3 min)")
        for patron, motivo in PROHIBIDO[1:]:
            hallado = re.search(patron, voz_del_guion(guion), re.I)
            if hallado:
                anota(False, "Video: texto", f"«{hallado.group(0)}»: {motivo}")
    else:
        anota(False, "Video: guion", "no existe")

    enlaces = (AQUI / "4-integrantes-y-enlaces.md").read_text(encoding="utf-8")
    hay_video = re.search(r"Video de demostración[^\n]*https?://", enlaces)
    anota(bool(hay_video), "Video: enlace", "puesto" if hay_video else "falta grabarlo y poner la liga")

    reglas = AQUI / "5-reglas.md"
    if reglas.exists():
        cuentan = reglas.read_text(encoding="utf-8").split("## Después de entregar")[0]
        abiertas = re.findall(r"^- \[ \] (§[\d.]+)", cuentan, re.M)
        cerradas = re.findall(r"^- \[x\] ", cuentan, re.M)
        total = len(abiertas) + len(cerradas)
        detalle = f"{len(cerradas)} de {total} cumplidas"
        if abiertas:
            detalle += " · faltan " + ", ".join(abiertas)
        anota(not abiertas, "Reglas: lista de control", detalle)
    else:
        anota(False, "Reglas: lista de control", "no existe 5-reglas.md")

    if sin_red:
        anota(None, "Demo pública", "no se revisó (--sin-red)")
    else:
        portada = ""
        for camino, para in [
            ("/", "abre"),
            ("/api/config", "servidor"),
            ("/agente/oferta.json", "parte E de las instrucciones"),
            ("/llms.txt", "parte E de las instrucciones"),
        ]:
            codigo, cuerpo = traer(DEMO + camino)
            anota(codigo == 200, f"Demo {camino}", f"HTTP {codigo} ({para})")
            if camino == "/":
                portada = cuerpo
            if camino == "/api/config":
                simulada = '"proveedor":"mock"' in cuerpo.replace(" ", "")
                anota(not simulada, "Demo: cobro real por el API", "simulada (§6.2)" if simulada else "bien")
        codigo, aviso = traer(DEMO + "/privacidad")
        completo = codigo == 200 and re.search(r"derechos|ARCO", aviso) is not None
        anota(completo, "Demo /privacidad", "aviso completo" if completo else f"HTTP {codigo}: falta el aviso de privacidad (§16.3)")
        if not portada:
            anota(False, "Demo: portada", "no se pudo leer; pestañas y nombre sin revisar")
        else:
            for pestana, nombre, parte in [("tab-adopcion", "Adopción", "A"), ("tab-colegiaturas", "Colegiaturas", "B")]:
                hay = pestana in portada
                anota(hay, f"Demo: pestaña {nombre}", "está" if hay else f"no está (parte {parte})")
            viejo = re.search(r"inscripci[oó]n con codi", portada, re.I)
            anota(not viejo, "Demo: nombre en pantalla", "dice «Inscripción con CoDi» (§6.8)" if viejo else "bien")
        codigo, _ = traer(DEMO + "/equipo")
        anota(codigo == 200, "Demo /equipo", f"HTTP {codigo} (panel del colegio)")
        codigo, _ = traer(REPO)
        anota(codigo == 200, "Repositorio", f"HTTP {codigo}")

    ancho = max(len(q) for _, q, _ in filas)
    for estado, que, detalle in filas:
        print(f"{estado}  {que.ljust(ancho)}  {detalle}")
    faltan = sum(1 for e, _, _ in filas if e == "FALTA")
    print(f"\n{len(filas) - faltan} de {len(filas)} en orden · {faltan} por resolver")
    return 1 if faltan else 0


if __name__ == "__main__":
    sys.exit(main())
