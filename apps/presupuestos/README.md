# Presupuestos por voz — guía de uso

Sistema para que el empresario envíe por **Telegram** un audio con la conversación con el cliente y reciba un **borrador de presupuesto en Excel** (partidas, medidas, precios del catálogo histórico de la empresa, totales, dudas a confirmar y avisos). Todo se ejecuta en el servidor Debian (`server-debian`, k3s) y solo la transcripción se envía a **DeepSeek V4.1 Flash 1214 vía OpenRouter** (pago por uso).

## Componentes

| Componente | Dónde vive | Qué hace |
|---|---|---|
| **n8n** (ya existía) | ns `n8n`, `n8n.estebansoto.space` | Orquesta: Telegram → STT → OpenRouter → presupuesto-api → Telegram. Workflow: [`../automation/n8n/workflows/presupuestos-telegram.json`](../automation/n8n/workflows/presupuestos-telegram.json) |
| **stt-api** | ns `stt`, `apps/presupuestos/stt-api/` | Transcribe el audio en CPU (WhisperX `large-v3-turbo` int8 + alineación + pyannote community-1) y separa hablantes. Guarda audios/resultados en PVC `stt-data` (20 GiB). Runbook: [`stt-api/README.md`](stt-api/README.md) |
| **presupuesto-api** | ns `presupuestos`, `apps/presupuestos/presupuesto-api/` | Catálogo de precios + cálculo determinista + Excel. BD `presupuestos` en PostgreSQL `postgre-vyr`; ficheros en PVC `presupuesto-data` (5 GiB). Runbook: [`presupuesto-api/README.md`](presupuesto-api/README.md) |
| **PostgreSQL** (ya existía) | ns `postgre-vyr` | Base `presupuestos` con rol propio `presupuestos` (tablas `catalogo_partidas`, `presupuestos_generados`, `importaciones_catalogo`) |
| **OpenRouter** | API externa | Modelo `deepseek/deepseek-v4.1-flash-1214` con salida JSON estructurada. Key en credencial de n8n |

```
Telegram → Cloudflare → Traefik → n8n (ns n8n)
   ├─ descarga el audio (Get File de Telegram)
   ├─ POST stt-api.stt.svc.cluster.local:8000/v1/jobs  → polling hasta done
   ├─ POST https://openrouter.ai/api/v1/chat/completions (deepseek/deepseek-v4.1-flash-1214, JSON Schema)
   ├─ POST presupuesto-api.presupuestos.svc.cluster.local:8000/v1/presupuestos/generar
   │    (o POST /v1/presupuestos/{id}/completar si el audio responde a un presupuesto)
   └─ Telegram: envía el .xlsx + resumen (totales, pendientes, dudas, coste IA)
```

Ningún servicio nuevo está expuesto a Internet: `stt-api` y `presupuesto-api` son `ClusterIP` y una `NetworkPolicy` solo permite entrada desde el namespace `n8n`.

## Puesta en marcha (una vez)

Los pasos que requieren `sudo` en el host o credenciales externas los ejecutas tú. Si algo ya existe (por ejemplo, los Secret o la base de datos creados durante la instalación inicial), sáltatelo.

### 1. Datasets ZFS (sudo en `server-debian`)

```bash
sudo zfs create -o mountpoint=legacy -o quota=20G -o atime=off polonia/stt-data
sudo zfs create -o mountpoint=legacy -o quota=5G  -o atime=off polonia/presupuesto-data
zfs list -o name,used,avail,quota,mountpoint polonia/stt-data polonia/presupuesto-data
```

Sin estos datasets, los PVC `stt-data` y `presupuesto-data` no se montan y los pods se quedan en `ContainerCreating`.

### 2. Base de datos y secretos

```bash
# 1) Rol + base en PostgreSQL central (si no existen)
APP_DB_PASS="$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-24)"
kubectl -n postgre-vyr exec -i deploy/postgres -- psql -U postgres -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASS" <<'SQL'
CREATE ROLE presupuestos LOGIN PASSWORD :'pw';
CREATE DATABASE presupuestos OWNER presupuestos ENCODING 'UTF8' TEMPLATE template0;
SQL

# 2) Namespaces y secretos (fuera de Git: el repo es público)
STT_API_KEY="$(openssl rand -hex 24)"
PRESUPUESTO_API_KEY="$(openssl rand -hex 24)"

kubectl create namespace stt          --dry-run=client -o yaml | kubectl apply -f -
kubectl create namespace presupuestos --dry-run=client -o yaml | kubectl apply -f -

kubectl -n stt create secret generic stt-secrets --from-literal=api-key="$STT_API_KEY"
kubectl -n presupuestos create secret generic presupuesto-secrets \
  --from-literal=api-key="$PRESUPUESTO_API_KEY" \
  --from-literal=database-url="postgresql://presupuestos:${APP_DB_PASS}@postgres.postgre-vyr.svc.cluster.local:5432/presupuestos"

# 3) Token de Hugging Face (read) con las condiciones de pyannote aceptadas
kubectl -n stt patch secret stt-secrets --type merge \
  -p '{"stringData":{"hf-token":"hf_XXXXXXXX"}}'
kubectl -n stt rollout restart deploy/stt-api     # el pod lee el Secret al arrancar
```

Guarda `STT_API_KEY` y `PRESUPUESTO_API_KEY`: son los que llevan las credenciales de n8n `STT API - Presupuestos` y `Presupuesto API - Presupuestos` (si los regeneras, actualiza ambas).

### 3. Imágenes locales (sin registro externo)

Las imágenes se construyen en el propio Debian con Docker rootless y se cargan directamente en el containerd de k3s; **no se suben a ningún registro**. Los Deployment usan `imagePullPolicy: Never` y las etiquetas locales `docker.io/library/stt-api:0.1.0` y `docker.io/library/presupuesto-api:0.1.2`.

```bash
cd ~/homelab-gitops
bash apps/presupuestos/scripts/construir-y-cargar-imagenes.sh
# Pide sudo solo para: k3s ctr -n k8s.io images import ...
```

- El script construye ambas imágenes (`~/bin/docker build`), las exporta con `docker save` a `/tmp` y las importa en containerd con `sudo k3s ctr -n k8s.io images import`. No se conecta a ningún registro.
- La primera build de `stt-api` descarga ~2 GB (PyTorch CPU, WhisperX, ffmpeg) y tarda varios minutos (~1,1 GB de imagen final); la de `presupuesto-api` es rápida (~260 MB).
- Para actualizar código: `TAG=0.1.2 bash apps/presupuestos/scripts/construir-y-cargar-imagenes.sh`, cambia `image:` en los `k8s/deployment.yaml` a `docker.io/library/...:0.1.2`, commit/push y sincroniza en ArgoCD. Si olvidas cargar la imagen antes de sincronizar, los pods quedan en `ErrImageNeverPull` (no intentan descargar nada de Internet).
- Si algún día quieres usar un registro (GHCR, Docker Hub...), cambia `image:` y `imagePullPolicy` a `IfNotPresent`/`Always` y añade `imagePullSecrets` si es privado.

### 4. Datos de la empresa en presupuesto-api

Ya están configurados en `apps/presupuestos/presupuesto-api/k8s/deployment.yaml` con los datos de **INSTALACIONES Y OBRAS EGS** (nombre, CIF/NIF, dirección, población, teléfono, email) extraídos de la plantilla corporativa. Si cambian, edita:

```
EMPRESA_NOMBRE, EMPRESA_CIF, EMPRESA_DIRECCION, EMPRESA_POBLACION, EMPRESA_TELEFONO, EMPRESA_EMAIL, EMPRESA_WEB
```

Opcionalmente ajusta `IVA_PCT` (21), `GG_PCT` (0), `BENEFICIO_PCT` (0) y `MATCH_THRESHOLD` (0.50). Estos porcentajes se pueden sobreescribir por petición desde n8n (`CFG.iva_pct`, `CFG.gg_pct`, `CFG.beneficio_pct`).

### 5. Commit/push y ArgoCD

```bash
cd ~/homelab-gitops
git status                      # revisa: apps/presupuestos/, clusters/homelab/stt-api.yaml, presupuesto-api.yaml...
git add apps/presupuestos clusters/homelab/stt-api.yaml clusters/homelab/presupuesto-api.yaml apps/automation/n8n/workflows
git commit -m "Add presupuestos: stt-api + presupuesto-api (ArgoCD) + workflow n8n"
git push

kubectl apply -f clusters/homelab/stt-api.yaml
kubectl apply -f clusters/homelab/presupuesto-api.yaml
```

Después, en ArgoCD (UI o `argocd app sync`), sincroniza `stt-api` y `presupuesto-api` (las Applications son de sincronización manual). Comprueba:

```bash
kubectl -n stt get pods,pvc,svc,networkpolicy
kubectl -n presupuestos get pods,pvc,svc,networkpolicy
kubectl -n stt logs deploy/stt-api -f
kubectl -n presupuestos logs deploy/presupuesto-api -f
```

### 6. Importar el catálogo de precios

Con `presupuesto-api` corriendo (usa `kubectl -n presupuestos port-forward svc/presupuesto-api 8001:8000` o ejecuta el curl desde el pod de n8n):

```bash
export PRESUPUESTO_URL="http://127.0.0.1:8001"
export PRESUPUESTO_API_KEY="<la del Secret presupuesto-secrets/api-key>"

# a) Presupuestos históricos reales de la empresa (uno o varios .xlsx)
curl -sS -X POST "$PRESUPUESTO_URL/v1/catalogo/importar" \
  -H "Authorization: Bearer $PRESUPUESTO_API_KEY" \
  -F "files=@/ruta/presupuesto_2024.xlsx" \
  -F "files=@/ruta/presupuesto_2025.xlsx" | python3 -m json.tool
```

Revisa en la respuesta `estadisticas.encabezados` (columnas detectadas), `importadas` y `avisos`. El parser reconoce tanto el formato **Presto/CYPE de la empresa** (`Código | nat | Ud. | Resumen | CanPres | PrPres | ImpPres | TotPres`) como Excel genéricos con cabecera Descripción + Precio; revisa las cabeceras soportadas en [`presupuesto-api/README.md`](presupuesto-api/README.md#catálogo-importar-presupuestos-históricos).

```bash
```bash
# b) Atajo recomendado: subir todos los .xlsx de una carpeta (port-forward + subida + resumen)
#    Primero copia los Excel al Debian, p. ej. desde tu equipo:
#      scp -r ~/mis-presupuestos ess-debian@192.168.1.220:/home/ess-debian/presupuestos-datos/
bash apps/presupuestos/presupuesto-api/scripts/importar-catalogo.sh ~/presupuestos-datos

# c) Opcional: demo para probar el flujo sin datos reales (precios inventados)
bash apps/presupuestos/presupuesto-api/scripts/importar-catalogo.sh \
  apps/presupuestos/presupuesto-api/ejemplos/catalogo_demo.xlsx
```

El script lee la API key de `~/presupuestos-credenciales.txt` (o de `$PRESUPUESTO_API_KEY`), abre un `port-forward` temporal y muestra por cada fichero las partidas importadas, la cabecera detectada y los avisos. Si cargas la demo, bórrala antes de usar precios reales:

```bash
bash apps/presupuestos/presupuesto-api/scripts/importar-catalogo.sh --purgar-demo
```

Comprobaciones útiles:

```bash
curl -sS "$PRESUPUESTO_URL/health" | python3 -m json.tool
curl -sS -H "Authorization: Bearer $PRESUPUESTO_API_KEY" "$PRESUPUESTO_URL/v1/catalogo?limit=5" | python3 -m json.tool
curl -sS -H "Authorization: Bearer $PRESUPUESTO_API_KEY" "$PRESUPUESTO_URL/v1/catalogo/buscar?q=demolicion+de+alicatado&unidad=m2" | python3 -m json.tool
```

### 7. n8n: credenciales y activación del workflow

El workflow ya está importado en n8n (inactivo) con el nombre **«Presupuestos por voz (Telegram → STT → DeepSeek → Excel)»** y las anotaciones (sticky notes) explicando cada bloque. Si necesitas reimportarlo:

```bash
kubectl -n n8n exec -i deploy/n8n -c n8n -- sh -c 'cat > /tmp/wf.json' < apps/automation/n8n/workflows/presupuestos-telegram.json
kubectl -n n8n exec deploy/n8n -c n8n -- n8n import:workflow --input=/tmp/wf.json
```

En la UI de n8n:

1. **Credentials** → edita las credenciales que llevan «(EDITAR)»:
   - `Telegram - Presupuestos (EDITAR)` → token del bot creado con **@BotFather** (`/newbot`). Puede ser un bot nuevo o el de otro flujo; usa uno dedicado.
   - `OpenRouter - Presupuestos (EDITAR)` → `Authorization: Bearer sk-or-v1-...` (API key de OpenRouter con saldo).
   - `STT API - Presupuestos` y `Presupuesto API - Presupuestos` → ya llevan los tokens internos generados; si rotas los Secret, actualiza su valor.
2. Abre el workflow y revisa la nota **«📌 PRESUPUESTOS POR VOZ — Léeme primero»** y la nota **«⚙️ Configuración del flujo»**.
3. Activa el workflow con el interruptor **Active**. Al activarlo se registran los webhooks de Telegram y del nodo `Esperar`.
4. Envía un audio al bot y espera.

## Uso diario (por Telegram)

1. El empresario envía al bot una **nota de voz** o un **archivo de audio** (`.ogg`, `.opus`, `.mp3`, `.m4a`, `.wav`...) con la conversación con el cliente. Telegram limita la descarga de bots a **20 MB** (aprox. 1–2 h en OGG/Opus; para audios más largos, comprímelos o divídelos).
2. El bot responde «🎙️ Audio recibido. Transcribiendo…».
3. Cuando termina (en CPU, cuenta con bastantes minutos para audios largos), el bot envía:
   - **`presupuesto_PRES-AAAAMMDD-XXXXXX.xlsx`** con 3 hojas:
     - **Presupuesto**: documento para el cliente (cabecera de empresa, datos, capítulos, partidas, importes con fórmulas, IVA y total). Las filas amarillas están incluidas en el total de forma provisional.
     - **Pendiente de revisar**: partidas sin precio/cantidad/unidad, avisos de confianza, **dudas** a confirmar con el cliente/empresario y **avisos** de la IA/transcripción.
     - **Datos extraídos**: partidas tal cual las extrajo la IA + modelo y coste de IA del presupuesto.
   - Un **mensaje resumen** con totales, partidas pendientes, dudas y coste OpenRouter de esa llamada.
4. El empresario revisa el Excel, confirma medidas/dudas con el cliente y completa/corrige las partidas pendientes. El borrador **no se envía al cliente** por el sistema: solo llega al chat que mandó el audio.
5. **Completar un presupuesto existente por audio**: responde en Telegram al mensaje del **Excel** o del **resumen** (contiene el ID `PRES-AAAAMMDD-XXXXXX`) con una nota de voz indicando solo lo que falte o haya que corregir:
   - medidas/cantidades («la demolición de alicatado son 12,5 metros»), unidades («el punto de luz es una unidad»), calidades, notas o quién lo pide;
   - partidas nuevas que no estaban en la lista;
   - precios explícitos si quieres incluir una partida que no está en catálogo («la mampara de cristal cuesta 450 euros»). Se usan como **precio manual provisional** (amarillo, pendiente de revisar), nunca los inventa la IA;
   - respuestas a las dudas existentes.
   El flujo detecta el ID en el mensaje respondido, transcribe el audio, envía el presupuesto actual + la transcripción a la IA y llama a `POST /v1/presupuestos/{id}/completar`. Se actualizan las partidas existentes por número, se añaden las nuevas, se recalcula con el catálogo actual y se reenvía **el mismo presupuesto** (mismo ID, revisión+1) con su Excel y resumen de cambios. Si respondes a un mensaje sin ID o el presupuesto no existe, el bot avisa y no crea nada.
6. Opcional: registrar el resultado para futuras mejoras:
   ```bash
   curl -sS -X POST "$PRESUPUESTO_URL/v1/presupuestos/<id>/feedback" \
     -H "Authorization: Bearer $PRESUPUESTO_API_KEY" -H "Content-Type: application/json" \
     -d '{"estado":"aprobado","comentario":"Revisado con el cliente; faltaba medir ventana."}'
   ```

### Qué esperar (y qué no)

- Es un **borrador**. La IA transcribe y estructura; el catálogo y el código calculan; una persona valida. No es un presupuesto final automático.
- La diarización (quién habla) es buena con dos personas y audio decente, pero falla con solapamientos, ruido de obra, eco o volumen bajo. El prompt pide marcar como `dudoso` lo que no esté claro; revisa los avisos.
- Las medidas y los números deben verificarse: los errores de transcripción ("3,20" vs "3,70") cambian el importe. El Excel marca confianza baja y el mensaje lista las dudas.
- Sin catálogo importado, todas las partidas quedan «Sin precio en catálogo» (y el total sale 0). Importa primero los presupuestos históricos reales.

## Configuración y operación

### Cambiar modelo, prompt, diarización o porcentajes

Todo está en el workflow de n8n:

- **Modelo, endpoints, diarización, % de cálculo, usuarios autorizados, máx. intentos**: nodo Code **«Configuracion y filtro»** → objeto `CFG`. (Ver nota «⚙️ Configuración del flujo».)
- **Prompt y JSON Schema**: nodo Code **«Preparar analisis IA»** (dos modos: `nuevo` para crear y `completar` para actualizar un presupuesto existente; edita los `SYSTEM_PROMPT`/`SCHEMA` y `provider`, `reasoning`, `max_tokens`).
- **Textos de los mensajes de Telegram**: nodos «Enviar ayuda», «Aviso transcripcion», «Notificar error ...» y «Preparar envio» (incluye títulos distintos para presupuesto nuevo vs actualizado).
- **Diarización**: para conversación empresario+cliente usa `diarizar: 'true'`, `min_speakers: 2`, `max_speakers: 3` (o 2/2 si solo hablan dos). Para una nota de una sola persona, `diarizar: 'false'` (evita que pyannote invente un segundo hablante).
- **Modelo ASR** (Whisper): `MODEL_NAME`, `ASR_BEAM_SIZE`, `OMP_NUM_THREADS`... en `apps/presupuestos/stt-api/k8s/deployment.yaml`.
- **Datos de empresa, IVA/GG/beneficio por defecto, umbral de matching**: env del Deployment de `presupuesto-api`.

Tras editar en n8n: guarda el workflow (los cambios en nodos se aplican al instante en la siguiente ejecución). Para versionar el JSON en Git: exporta con `n8n export:workflow --id=<id> --output=...` y sustitúyelo en `apps/automation/n8n/workflows/`.

### Ver qué ha pasado (logs y ejecuciones)

```bash
kubectl -n n8n logs deploy/n8n -c n8n --tail=100 -f      # ejecuciones, errores de nodos
kubectl -n stt logs deploy/stt-api --tail=100 -f         # descargas de modelos, transcripciones
kubectl -n presupuestos logs deploy/presupuesto-api --tail=100 -f
kubectl -n n8n exec deploy/n8n -c n8n -- n8n list:workflow
```

En n8n: pestaña **Executions** → abre la ejecución → inspecciona entrada/salida de cada nodo (útil para ver el JSON de la IA o el error exacto de OpenRouter).

### Endpoints (referencia rápida)

Con `kubectl -n <ns> port-forward svc/<svc> <puerto-local>:8000`:

```bash
# stt-api
curl -s http://127.0.0.1:8000/health
curl -sS -H "Authorization: Bearer $STT_API_KEY" http://127.0.0.1:8000/v1/jobs?limit=5

# presupuesto-api
curl -s http://127.0.0.1:8001/health
curl -sS -X POST http://127.0.0.1:8001/v1/presupuestos/generar \
  -H "Authorization: Bearer $PRESUPUESTO_API_KEY" -H "Content-Type: application/json" \
  --data @apps/presupuestos/presupuesto-api/ejemplos/payload_ejemplo.json
```

Documentación interactiva OpenAPI de cada servicio: `/docs` (vía port-forward).

### Retención y privacidad (RGPD)

- **Audio**: `stt-api` lo guarda en `/data/uploads` solo mientras se procesa y lo borra al terminar; los JSON de transcripción se borran a los `RETENTION_DAYS` días (3 por defecto). El texto de la transcripción también queda en la ejecución de n8n (histórico de ejecuciones de n8n; puedes limitar su retención en n8n).
- **Transcripción → OpenRouter**: incluye nombres, direcciones y medidas de clientes. Informa y pide consentimiento para grabar conversaciones; si lo necesitas, pseudonimiza antes de enviar. El workflow pide `provider.data_collection: 'deny'` (evita proveedores que almacenan datos); si OpenRouter responde `No endpoints found matching your data policy`, elimina esa línea en «Preparar analisis IA».
- **Secretos**: `stt-secrets` y `presupuesto-secrets` en k8s (creados a mano); credenciales de Telegram/OpenRouter/APIs en n8n. **Nunca** en Git (el repo es público).
- **Excel y copias**: `presupuesto-api` guarda los `.xlsx` generados y copia de los Excel históricos importados en el PVC `presupuesto-data`. Los registros quedan en PostgreSQL (`presupuestos_generados`). Define con la empresa cuánto tiempo conservarlos y bórralos cuando proceda.

### Costes de OpenRouter

- Modelo: `deepseek/deepseek-v4.1-flash-1214` (DeepSeek V4.1 Flash 1214), salida estructurada JSON Schema, modo razonamiento desactivado.
- Cada respuesta trae `usage.cost` (USD); el workflow lo guarda en `meta.coste_openrouter_usd`, en PostgreSQL y en la hoja *Datos extraídos*.
- Orden de magnitud: **céntimos o fracciones de céntimo por presupuesto** (una conversación de 1 h ≈ 14–20k tokens de entrada + 3–5k de salida; consulta precios vigentes en OpenRouter). El gasto real se ve en https://openrouter.ai/activity.
- Si `OpenRouter` devuelve error 402/401: saldo agotado o API key incorrecta en la credencial.

### Rotar secretos

```bash
NEW_KEY="$(openssl rand -hex 24)"
kubectl -n stt patch secret stt-secrets --type merge -p "{\"stringData\":{\"api-key\":\"$NEW_KEY\"}}"
kubectl -n stt rollout restart deploy/stt-api
# actualizar la credencial "STT API - Presupuestos" en n8n con el nuevo Bearer
```

Igual para `presupuesto-api` / `presupuesto-secrets` / credencial `Presupuesto API - Presupuestos`. Para `HF_TOKEN`, parchea `hf-token` y reinicia el pod.

## Limitaciones conocidas y siguientes pasos

- **Completar presupuesto**: funciona respondiendo al mensaje del Excel/resumen (el ID se extrae de `reply_to_message`), no hace falta dictar el ID. Las partidas sin catálogo ni precio explícito seguirán pendientes; para calcularlas automáticamente hay que importarlas al catálogo o dictar su precio.
- **Plantilla Excel de la empresa**: ya se usa la plantilla real `PlantillaPresupuestoEGS.xlsx` (hoja `TOTAL CDS` con logo, capítulos, partidas, subtotales y total con fórmulas) y se añaden las hojas `Pendiente de revisar` y `Datos extraídos`. La plantilla está en `presupuesto-api/app/plantillas/` (también se puede sobrescribir en `/data/plantilla/`). El total de la hoja de la empresa es sin IVA (`(+IVA)`, como el original); el resumen de Telegram muestra el IVA y el total con IVA.
- **Lista de precios real**: el catálogo ya se puede importar desde los Excel históricos de la empresa (formato Presto/CYPE). El matching es heurístico por palabras clave; las partidas sin coincidencia suficiente quedan en «Pendiente de revisar» para que las revises.
- **Matching**: heurística de texto (sin embeddings). Se puede mejorar con `pgvector` (ya disponible en PostgreSQL) cuando el catálogo sea grande.
- **Identificación de roles**: `SPEAKER_00/01` son anónimos; la IA infiere empresario/cliente por contenido y marca dudoso si no está claro. Un enrollment de voz del empresario (embedding) sería el siguiente paso para identificarlo automáticamente.
- **Rendimiento CPU**: audios de 1 h tardan bastante; si se queda corto, baja `MODEL_NAME` o, más adelante, añade un worker GPU opcional.
- **Cálculo de superficies a partir de texto**: la IA da la cantidad calculada y explica la operación en `medicion`; `presupuesto-api` no recalcula áreas desde texto libre. Las medidas dudosas se marcan para revisión.

## Tests

```bash
# presupuesto-api (necesita fastapi, pydantic, openpyxl, pytest)
cd apps/presupuestos/presupuesto-api && python -m pytest -q tests

# stt-api (solo pytest; no necesita torch/whisperx)
cd ../stt-api && python -m pytest -q tests
```
