#!/usr/bin/env bash
# Inscrito en AWS: pruebas (Python, biblioteca estándar, sin red ni AWS) y `cdk synth` del stack «Inscrito».
# Solo necesita python3 (y Node para el synth, como cualquier CDK). Nada se instala global: aws-cdk-lib va
# en un venv (por omisión ~/.cache/inscrito-venv; otro con INSCRITO_VENV=…). No despliega nada.
set -euo pipefail
cd "$(dirname "$0")"
export JSII_RUNTIME_PACKAGE_CACHE=disabled  # jsii no acepta cachés en carpetas con permisos de grupo

echo "== Pruebas"
python3 -m unittest discover -s tests

echo "== cdk synth"
VENV="${INSCRITO_VENV:-$HOME/.cache/inscrito-venv}"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/python" -c "import aws_cdk" 2>/dev/null || "$VENV/bin/pip" install -q --disable-pip-version-check -r infra/requirements.txt
SALIDA="${TMPDIR:-/tmp}/inscrito-cdk.out"
rm -rf "$SALIDA"
(cd infra && CDK_OUTDIR="$SALIDA" "$VENV/bin/python" app.py >/dev/null)
python3 - "$SALIDA/Inscrito.template.json" <<'PY'
import collections, json, sys
recursos = json.load(open(sys.argv[1]))["Resources"].values()
tipos = collections.Counter(r["Type"].removeprefix("AWS::") for r in recursos)
print(f"CDK synth OK: {sum(tipos.values())} recursos · " + ", ".join(f"{n} {t}" for t, n in sorted(tipos.items())))
print(f"Plantilla: {sys.argv[1]}")
PY
