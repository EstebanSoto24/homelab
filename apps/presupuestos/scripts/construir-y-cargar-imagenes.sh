#!/usr/bin/env bash
# Construye las imágenes de stt-api y presupuesto-api en local (Docker rootless) y las
# carga directamente en el containerd de k3s. NO sube nada a ningún registro externo.
#
# Uso (en el servidor Debian, con un usuario que pueda hacer sudo):
#   bash ~/homelab-gitops/apps/presupuestos/scripts/construir-y-cargar-imagenes.sh
#
# Variables opcionales:
#   TAG=0.1.0          etiqueta de las imágenes (cámbiala al actualizar código y en los deployment.yaml)
#   DOCKER=~/bin/docker
#   K3S_BIN=/usr/local/bin/k3s
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
TAG="${TAG:-0.1.0}"
DOCKER="${DOCKER:-$HOME/bin/docker}"
[ -x "$DOCKER" ] || DOCKER="docker"
K3S_BIN="${K3S_BIN:-/usr/local/bin/k3s}"

echo "== Repo: $REPO"
echo "== Etiqueta: $TAG"
echo "== Docker: $DOCKER ($("$DOCKER" --version 2>/dev/null | head -1))"

echo "== 1/4 Construyendo stt-api:$TAG (puede tardar varios minutos la primera vez)"
"$DOCKER" build -t "stt-api:$TAG" "$REPO/apps/presupuestos/stt-api"

echo "== 2/4 Construyendo presupuesto-api:$TAG"
"$DOCKER" build -t "presupuesto-api:$TAG" "$REPO/apps/presupuestos/presupuesto-api"

TMP="$(mktemp -d /tmp/presupuestos-imagenes.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

echo "== 3/4 Exportando imágenes a $TMP"
"$DOCKER" save -o "$TMP/stt-api.tar" "stt-api:$TAG"
"$DOCKER" save -o "$TMP/presupuesto-api.tar" "presupuesto-api:$TAG"

echo "== 4/4 Importando en containerd de k3s (namespace k8s.io) — requiere sudo"
sudo "$K3S_BIN" ctr -n k8s.io images import "$TMP/stt-api.tar"
sudo "$K3S_BIN" ctr -n k8s.io images import "$TMP/presupuesto-api.tar"

echo "== Imágenes locales en containerd:"
sudo "$K3S_BIN" ctr -n k8s.io images ls | grep -E "docker.io/library/(stt-api|presupuesto-api)" || true

cat <<EOF

Hecho. No se ha subido ninguna imagen a Internet.
Los manifiestos usan imagePullPolicy: Never con:
  docker.io/library/stt-api:$TAG
  docker.io/library/presupuesto-api:$TAG
Si cambias TAG, actualiza también image: en los dos k8s/deployment.yaml y sincroniza en ArgoCD.
EOF
