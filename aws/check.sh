#!/usr/bin/env bash
# Inscrito en AWS: pruebas (Python, sin red ni AWS) y `cdk synth` del stack «Inscrito».
# Solo necesita python3 (y Node para el synth, como cualquier CDK). Nada se instala global: aws-cdk-lib y
# cryptography (la de la capa del WhatsApp Flow) van en un venv (por omisión ~/.cache/inscrito-venv; otro con
# INSCRITO_VENV=…). El synth arma la capa con pip (ruedas arm64 de PyPI o de la caché de pip). No despliega nada.
set -euo pipefail
cd "$(dirname "$0")"
export JSII_RUNTIME_PACKAGE_CACHE=disabled  # jsii no acepta cachés en carpetas con permisos de grupo

VENV="${INSCRITO_VENV:-$HOME/.cache/inscrito-venv}"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/python" -c "import aws_cdk, cryptography" 2>/dev/null ||
  "$VENV/bin/pip" install -q --disable-pip-version-check -r infra/requirements.txt -r capas/cripto/requirements.txt

echo "== Pruebas"
"$VENV/bin/python" -m unittest discover -s tests

echo "== cdk synth"
SALIDA="${TMPDIR:-/tmp}/inscrito-cdk.out"
rm -rf "$SALIDA"
(cd infra && CDK_OUTDIR="$SALIDA" "$VENV/bin/python" app.py >/dev/null)
python3 - "$SALIDA/Inscrito.template.json" <<'PY'
import collections, json, sys
recursos = json.load(open(sys.argv[1]))["Resources"].values()
tipos = collections.Counter(r["Type"].removeprefix("AWS::") for r in recursos)
print(f"CDK synth OK: {sum(tipos.values())} recursos · " + ", ".join(f"{n} {t}" for t, n in sorted(tipos.items())))
dist = next(r for r in recursos if r["Type"] == "AWS::CloudFront::Distribution")["Properties"]["DistributionConfig"]
print("CloudFront → API: " + " ".join(b["PathPattern"] for b in dist["CacheBehaviors"]) + " · lo demás → S3 (OAC)")
print(f"Plantilla: {sys.argv[1]}")
PY
