#!/usr/bin/env bash
# Banco de pruebas de «Paga con CoDi» en un WordPress de verdad (Docker, proyecto pcc-prueba). No se entrega.
#   wordpress/pruebas-wp/correr.sh
# Levanta WordPress + MariaDB + wp-cli + el backend local (el código de wordpress/aws/ con un pey falso), instala el
# zip de empacar.sh, corre las comprobaciones de pruebas.mjs (navegador sin ventana con Playwright), imprime
# «N de M» y baja todo con `docker compose down -v`. Cero llamadas a pey y cero AWS.
set -euo pipefail
cd "$(dirname "$0")"
AQUI="$(pwd)"
export COMPOSE_PROJECT_NAME=pcc-prueba
DC=(docker compose -p pcc-prueba -f "$AQUI/docker-compose.yml")

libre() {  # primer puerto libre desde $1 (ss -ltn)
  local p=$1
  while ss -ltnH | awk '{print $4}' | grep -qE "[:.]$p\$"; do p=$((p + 1)); done
  echo "$p"
}
export PCC_PUERTO_WP="$(libre 18480)"
export PCC_PUERTO_CONTROL="$(libre $((PCC_PUERTO_WP + 1)))"
TMP="$AQUI/.tmp"
export PCC_CERTS="$TMP/certs"

bajar() { "${DC[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; }
trap bajar EXIT
bajar
rm -rf "$TMP" && mkdir -p "$PCC_CERTS" "$AQUI/capturas"
rm -f "$AQUI"/capturas/*.png

# CA de prueba y certificado para el host «backend» (solo para este banco; se borra al terminar).
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=CA de prueba pcc" \
  -keyout "$PCC_CERTS/ca.key" -out "$PCC_CERTS/ca.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=backend" -keyout "$PCC_CERTS/backend.key" -out "$TMP/backend.csr" 2>/dev/null
printf 'subjectAltName=DNS:backend\n' > "$TMP/ext.cnf"
openssl x509 -req -in "$TMP/backend.csr" -CA "$PCC_CERTS/ca.pem" -CAkey "$PCC_CERTS/ca.key" -CAcreateserial \
  -days 2 -extfile "$TMP/ext.cnf" -out "$PCC_CERTS/backend.pem" 2>/dev/null
chmod 644 "$PCC_CERTS"/*

# El zip, igual que lo recibe un jurado.
# (empacar.sh exige una carpeta fuera del repo: la de siempre, ~/.cache/paga-con-codi)
../empacar.sh | tail -2
export PCC_ZIP="$HOME/.cache/paga-con-codi/paga-con-codi.zip"

echo "== Levantando pcc-prueba (WordPress en http://127.0.0.1:$PCC_PUERTO_WP, control en :$PCC_PUERTO_CONTROL)"
"${DC[@]}" up -d --quiet-pull 2>&1 | grep -v -E '^\s*$' | tail -3 || true
for _ in $(seq 1 90); do
  "${DC[@]}" exec -T cli test -f /var/www/html/wp-config.php 2>/dev/null && break
  sleep 2
done
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:$PCC_PUERTO_CONTROL/_banco/salud" >/dev/null 2>&1 && break
  sleep 1
done

export PCC_URL="http://127.0.0.1:$PCC_PUERTO_WP"
export PCC_CONTROL="http://127.0.0.1:$PCC_PUERTO_CONTROL"
export PCC_TMP="$TMP"
estado=0
timeout 1800 node "$AQUI/pruebas.mjs" || estado=$?
if [ "$estado" -ne 0 ] && [ -n "${PCC_LOGS:-}" ]; then "${DC[@]}" logs --tail 80 backend wordpress || true; fi
bajar
rm -rf "$TMP"
trap - EXIT
exit "$estado"
