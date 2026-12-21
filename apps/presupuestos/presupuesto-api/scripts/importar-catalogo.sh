#!/usr/bin/env bash
# Importa presupuestos históricos (.xlsx/.xlsm) al catálogo de presupuesto-api a través
# del endpoint /v1/catalogo/importar, usando un port-forward temporal a k3s.
#
# Uso (en el servidor Debian):
#   importar-catalogo.sh <carpeta_o_ficheros...> [--purgar-demo]
#
# Ejemplos:
#   importar-catalogo.sh ~/presupuestos-datos
#   importar-catalogo.sh ~/presupuestos-datos/baños_2024.xlsx ~/presupuestos-datos/cocinas_2025.xlsx
#   importar-catalogo.sh apps/presupuestos/presupuesto-api/ejemplos/catalogo_demo.xlsx
#   importar-catalogo.sh --purgar-demo
#
# Requisitos:
#   - kubectl con acceso al clúster (KUBECONFIG=~/.kube/config por defecto)
#   - La API key se lee de $PRESUPUESTO_API_KEY o de ~/presupuestos-credenciales.txt
#   - El pod presupuesto-api debe estar Running en el namespace presupuestos
#   - Si defines PRESUPUESTO_URL (p. ej. http://127.0.0.1:8001), no usa port-forward
set -euo pipefail

KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
export KUBECONFIG
LOCAL_PORT="${LOCAL_PORT:-18080}"
PURGAR_DEMO=0
FICHEROS=()

for arg in "$@"; do
  case "$arg" in
    --purgar-demo) PURGAR_DEMO=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) FICHEROS+=("$arg") ;;
  esac
done

# --- API key ---
if [ -z "${PRESUPUESTO_API_KEY:-}" ]; then
  CRED_FILE="$HOME/presupuestos-credenciales.txt"
  if [ -f "$CRED_FILE" ]; then
    PRESUPUESTO_API_KEY="$(grep -E '^PRESUPUESTO_API_KEY=' "$CRED_FILE" | head -1 | cut -d= -f2-)"
  fi
fi
if [ -z "${PRESUPUESTO_API_KEY:-}" ]; then
  echo "ERROR: define PRESUPUESTO_API_KEY o asegúrate de que existe $HOME/presupuestos-credenciales.txt" >&2
  exit 1
fi

purgar_demo() {
  echo "== Borrando del catálogo las partidas de origen 'catalogo_demo.xlsx'"
  kubectl -n postgre-vyr exec deploy/postgres -- psql -U postgres -d presupuestos \
    -c "DELETE FROM catalogo_partidas WHERE origen = 'catalogo_demo.xlsx';"
}

if [ "$PURGAR_DEMO" = "1" ]; then
  purgar_demo
  [ "${#FICHEROS[@]}" -eq 0 ] && exit 0
fi

# --- Recolectar Excel ---
EXCELS=()
for f in "${FICHEROS[@]}"; do
  if [ -d "$f" ]; then
    while IFS= read -r -d '' x; do EXCELS+=("$x"); done < <(find "$f" -maxdepth 3 -type f \( -iname '*.xlsx' -o -iname '*.xlsm' \) -not -name '~$*' -print0 | sort -z)
  elif [ -f "$f" ]; then
    EXCELS+=("$f")
  else
    echo "AVISO: no existe '$f', se ignora." >&2
  fi
done

if [ "${#EXCELS[@]}" -eq 0 ]; then
  echo "ERROR: no se han encontrado ficheros .xlsx/.xlsm. Uso: $0 <carpeta_o_ficheros...>" >&2
  exit 1
fi
echo "== Ficheros a importar: ${#EXCELS[@]}"

# --- URL del servicio (port-forward temporal si no se indica PRESUPUESTO_URL) ---
PF_PID=""
cleanup() { [ -n "$PF_PID" ] && kill "$PF_PID" 2>/dev/null || true; }
trap cleanup EXIT

if [ -n "${PRESUPUESTO_URL:-}" ]; then
  BASE="${PRESUPUESTO_URL%/}"
else
  echo "== Abriendo port-forward local :$LOCAL_PORT -> svc/presupuesto-api:8000"
  PF_LOG="$(mktemp)"
  kubectl -n presupuestos port-forward svc/presupuesto-api "${LOCAL_PORT}:8000" >"$PF_LOG" 2>&1 &
  PF_PID=$!
  BASE="http://127.0.0.1:${LOCAL_PORT}"
  for _ in $(seq 1 30); do
    curl -sf "$BASE/health" >/dev/null 2>&1 && break
    if ! kill -0 "$PF_PID" 2>/dev/null; then
      echo "ERROR: el port-forward ha fallado:" >&2; cat "$PF_LOG" >&2; rm -f "$PF_LOG"; exit 1
    fi
    sleep 1
  done
  rm -f "$PF_LOG"
  curl -sf "$BASE/health" >/dev/null || { echo "ERROR: presupuesto-api no responde en $BASE/health" >&2; exit 1; }
fi
echo "== Servicio: $BASE"

# --- Subir ficheros ---
RES_DIR="$(mktemp -d)"
cleanup_all() { cleanup; rm -rf "$RES_DIR"; }
trap cleanup_all EXIT

i=0
for f in "${EXCELS[@]}"; do
  i=$((i + 1))
  echo "-- [$i/${#EXCELS[@]}] $(basename "$f")"
  if curl -sS -f -X POST "$BASE/v1/catalogo/importar" \
      -H "Authorization: Bearer ${PRESUPUESTO_API_KEY}" \
      -F "files=@${f}" -o "$RES_DIR/resp_${i}.json"; then
    python3 - "$RES_DIR/resp_${i}.json" <<'PY' || true
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    a = d["archivos"][0]
    st = a.get("estadisticas", {})
    print(f"   importadas={st.get('importadas', 0)} insertadas={a.get('insertadas', 0)} actualizadas={a.get('actualizadas', 0)} omitidas={st.get('omitidas', 0)}")
    for enc in st.get("encabezados", []):
        print(f"   cabecera detectada en hoja '{enc['hoja']}' fila {enc['fila']}: {enc['columnas']}")
    for av in st.get("avisos", []):
        print(f"   aviso: {av}")
except Exception as e:
    print("   (no se pudo resumir la respuesta:", e, ")")
PY
  else
    echo "   ERROR al importar $(basename "$f") (revisa que el pod esté Running y la API key)" >&2
    [ -f "$RES_DIR/resp_${i}.json" ] && cat "$RES_DIR/resp_${i}.json" >&2 && echo >&2
  fi
done

python3 - "$RES_DIR" <<'PY'
import glob, json, sys
imp = ins = act = omi = 0
for fn in glob.glob(sys.argv[1] + "/resp_*.json"):
    try:
        d = json.load(open(fn))
    except Exception:
        continue
    r = d.get("resumen", {})
    imp += r.get("partidas_importadas", 0); ins += r.get("insertadas", 0)
    act += r.get("actualizadas", 0); omi += r.get("lineas_omitidas", 0)
print(f"== RESUMEN TOTAL: partidas importadas={imp} (nuevas={ins}, actualizadas={act}), líneas omitidas={omi}")
PY

echo "== Catálogo actual:"
curl -sS -H "Authorization: Bearer ${PRESUPUESTO_API_KEY}" "$BASE/health" | python3 -m json.tool | grep -E 'catalogo_partidas|db_ok|status' || true
