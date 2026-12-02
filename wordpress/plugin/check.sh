#!/usr/bin/env bash
# Plugin «Paga con CoDi» (PHP): `php -l` a cada archivo y las pruebas sin WordPress (tests/run.php).
# Usa el `php` del PATH, u otro con PHP="…" (por ejemplo PHP="docker run --rm -v $PWD:$PWD -w $PWD php:7.4-cli php").
# Nada se instala. Sin php, lo dice y sale con 2: las pruebas quedan escritas pero no se corrieron.
set -euo pipefail
cd "$(dirname "$0")"
AQUI="$(pwd)"  # rutas absolutas: así también sirve un php en Docker que monte el repo
PHP="${PHP:-php}"
if ! $PHP -v >/dev/null 2>&1; then
  echo "SIN PHP: no hay '$PHP' en este equipo; no se corrió php -l ni las pruebas (tests/run.php)."
  exit 2
fi
echo "== $($PHP -r 'echo "PHP ", PHP_VERSION;')"
echo "== php -l"
n=0
while IFS= read -r -d '' f; do
  salida="$($PHP -l "$AQUI/$f" 2>&1)" || { echo "Error de sintaxis: $f"; echo "$salida"; exit 1; }
  n=$((n + 1))
done < <(find paga-con-codi tests -name '*.php' -print0 | sort -z)
echo "Sintaxis OK: $n archivos"
echo "== Pruebas"
$PHP "$AQUI/tests/run.php"
