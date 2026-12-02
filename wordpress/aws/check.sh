#!/usr/bin/env bash
# Plugin «Paga con CoDi»: pruebas (Python, sin red ni AWS) y `cdk synth` del stack «PagaConCodi».
# Usa el mismo venv que aws/check.sh (por omisión ~/.cache/inscrito-venv; otro con INSCRITO_VENV=…), pero solo
# necesita aws-cdk-lib. Nada se instala global. No despliega nada.
set -euo pipefail
cd "$(dirname "$0")"
export JSII_RUNTIME_PACKAGE_CACHE=disabled

VENV="${INSCRITO_VENV:-$HOME/.cache/inscrito-venv}"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/python" -c "import aws_cdk" 2>/dev/null ||
  "$VENV/bin/pip" install -q --disable-pip-version-check -r infra/requirements.txt

echo "== Pruebas"
"$VENV/bin/python" -m unittest discover -s tests

echo "== cdk synth"
SALIDA="${TMPDIR:-/tmp}/paga-con-codi-cdk.out"
rm -rf "$SALIDA"
(cd infra && CDK_OUTDIR="$SALIDA" "$VENV/bin/python" app.py >/dev/null)
python3 - "$SALIDA/PagaConCodi.template.json" <<'PY'
import collections, json, sys
recursos = json.load(open(sys.argv[1]))["Resources"].values()
tipos = collections.Counter(r["Type"].removeprefix("AWS::") for r in recursos)
print(f"CDK synth OK: {sum(tipos.values())} recursos · " + ", ".join(f"{n} {t}" for t, n in sorted(tipos.items())))
print("Rutas: " + " ".join(sorted(r["Properties"]["RouteKey"] for r in recursos if r["Type"] == "AWS::ApiGatewayV2::Route")))
print(f"Plantilla: {sys.argv[1]}")
PY
