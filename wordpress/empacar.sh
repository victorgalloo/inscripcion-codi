#!/usr/bin/env bash
# Arma paga-con-codi.zip (el plugin, listo para «Subir plugin» en WordPress) FUERA del repo.
#   wordpress/empacar.sh [carpeta]     por omisión ~/.cache/paga-con-codi
# Reproducible: mismos archivos → mismo zip byte por byte (orden fijo, fecha fija = la del último commit que tocó
# el plugin, permisos 644/755, sin atributos extra). Solo python3 (biblioteca estándar). No sube nada.
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(git rev-parse --show-toplevel)"
SALIDA="$(mkdir -p "${1:-$HOME/.cache/paga-con-codi}" && cd "${1:-$HOME/.cache/paga-con-codi}" && pwd)"
case "$SALIDA/" in "$REPO"/*) echo "La salida debe quedar fuera del repo ($REPO)"; exit 1 ;; esac
FECHA="$(git log -1 --format=%ct -- plugin/paga-con-codi 2>/dev/null || true)"
python3 - plugin/paga-con-codi "$SALIDA/paga-con-codi.zip" "${FECHA:-315532800}" <<'PY'
import hashlib, os, sys, time, zipfile

origen, destino, epoca = sys.argv[1], sys.argv[2], max(int(sys.argv[3]), 315532800)
fecha = time.gmtime(epoca)[:6]
entradas = []
for carpeta, subcarpetas, archivos in os.walk(origen):
    subcarpetas[:] = sorted(d for d in subcarpetas if d not in ("__pycache__", "node_modules") and not d.startswith("."))
    rel = os.path.relpath(carpeta, os.path.dirname(origen))
    entradas.append((rel + "/", None))
    entradas += [(os.path.join(rel, a), os.path.join(carpeta, a)) for a in sorted(archivos) if not a.startswith(".")]
tmp = destino + ".tmp"
with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for nombre, ruta in sorted(entradas):
        info = zipfile.ZipInfo(nombre, fecha)
        info.create_system = 3
        if ruta is None:
            info.external_attr = (0o40755 << 16) | 0x10
            z.writestr(info, b"")
        else:
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(ruta, "rb") as f:
                z.writestr(info, f.read())
os.replace(tmp, destino)
with zipfile.ZipFile(destino) as z:
    for i in z.infolist():
        if not i.is_dir():
            print(f"{i.file_size:>8}  {i.filename}")
print(f"{os.path.getsize(destino)} bytes · sha256 {hashlib.sha256(open(destino, 'rb').read()).hexdigest()}")
print(destino)
PY
