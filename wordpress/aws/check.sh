#!/usr/bin/env bash
# Pruebas del backend AWS del plugin y, si hay aws-cdk-lib instalado, `synth` de la infraestructura.
set -euo pipefail
cd "$(dirname "$0")"
python3 -m unittest discover -s tests
if python3 -c "import aws_cdk" 2>/dev/null; then
  (cd infra && JSII_RUNTIME_PACKAGE_CACHE=disabled CDK_OUTDIR="${TMPDIR:-/tmp}/paga-con-codi-cdk" python3 app.py >/dev/null && echo "CDK synth OK")
fi
