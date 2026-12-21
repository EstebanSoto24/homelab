# stt-api — Transcripción de audio con separación de hablantes (CPU)

Microservicio FastAPI que convierte un audio (nota de voz de Telegram, conversación grabada, etc.) en una transcripción con **turnos etiquetados por hablante** (`SPEAKER_00`, `SPEAKER_01`...). Corre **100 % en CPU** en el servidor Debian (`server-debian`), sin GPU y sin enviar el audio a terceros.

- **Modelo ASR:** WhisperX 3.8.6 (`faster-whisper` + CTranslate2) con `large-v3-turbo` en `int8` por defecto (configurable a `large-v3`, `medium`, `small`...).
- **Alineación:** wav2vec2 (torchaudio `VOXPOPULI_ASR_BASE_10K_ES` para español) para timestamps precisos.
- **Diarización:** `pyannote/speaker-diarization-community-1` (requiere `HF_TOKEN` y aceptar las condiciones del modelo en Hugging Face).
- **VAD:** Silero.
- **Cola:** un único worker secuencial en segundo plano; los trabajos se consultan por `job_id` (así n8n no bloquea peticiones largas).
- **Almacenamiento:** `/data` (PVC `stt-data`, 20 GiB cuota ZFS): modelos descargados, audios temporales y resultados.

```
apps/presupuestos/stt-api/
├── Dockerfile              # imagen CPU-only (torch CPU + ffmpeg + whisperx)
├── requirements.txt
├── app/
│   ├── main.py             # FastAPI: /health, /v1/jobs...
│   ├── config.py           # variables de entorno
│   ├── pipeline.py         # WhisperX: ASR + alineación + diarización
│   ├── jobs.py             # worker secuencial + retención
│   ├── storage.py          # estado de trabajos en SQLite
│   └── postprocess.py      # turnos, transcript, SRT (funciones puras)
├── tests/test_postprocess.py
├── k8s/                    # manifiestos Kustomize (ArgoCD apunta aquí)
└── README.md
```

## API

Autenticación: `Authorization: Bearer <API_KEY>` en todos los endpoints `/v1/*`. `/health` y `/` son públicos (para probes de k8s).

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/health` | Estado, modelo, si hay `HF_TOKEN`, cola y modelos cargados |
| POST | `/v1/jobs` | Sube audio (multipart) y encola la transcripción → `202 {job_id, status:"queued"}` |
| GET | `/v1/jobs/{job_id}` | Estado (`queued`/`running`/`done`/`error`), `stage`, `progress` y resultado |
| GET | `/v1/jobs?limit=20` | Últimos trabajos |

### Crear un trabajo

```bash
curl -sS -X POST "http://stt-api.stt.svc.cluster.local:8000/v1/jobs" \
  -H "Authorization: Bearer $STT_API_KEY" \
  -F "file=@conversacion.ogg" \
  -F "language=es" \
  -F "diarize=true" \
  -F "min_speakers=2" \
  -F "max_speakers=3"
```

Campos del formulario:

| Campo | Tipo | Por defecto | Notas |
|---|---|---|---|
| `file` | archivo | — | `.ogg/.oga/.opus/.mp3/.m4a/.wav/.flac/.aac/.amr/.webm/.mp4/.mkv/.3gp...` |
| `language` | texto | `es` | Código ISO (`es`, `en`, `fr`...) |
| `diarize` | bool | `true` | `false` para notas de una sola persona (no requiere HF token) |
| `num_speakers` | entero | — | Nº exacto de hablantes (si se indica, ignora min/max) |
| `min_speakers` / `max_speakers` | entero | — | Rango para pyannote. Para empresario+cliente: `2`/`2` o `2`/`3` |

### Consultar el trabajo

```bash
curl -sS "http://stt-api.stt.svc.cluster.local:8000/v1/jobs/$JOB_ID" \
  -H "Authorization: Bearer $STT_API_KEY"
```

Mientras procesa: `{"job_id":"...","status":"running","stage":"transcribing","progress":42.5,...}`. Al terminar (`status: "done"`) la respuesta incluye:

- `transcript`: texto legible por turnos, p. ej. `[SPEAKER_00 00:00:03-00:00:18] Buenas, quería pedirte presupuesto...` (es lo que n8n envía a DeepSeek).
- `turns`: lista `{start, end, speaker, text}` (turnos fusionados del mismo hablante).
- `segments`: lista `{start, end, speaker, text}` (segmentos originales, sin palabras).
- `speakers`: `["SPEAKER_00", "SPEAKER_01"]`; `speaker_count`; `diarized`.
- `language`, `audio_duration_s`, `processing_seconds`, `model`, `diarization_model`, `warnings`.
- `srt`: subtítulos SRT.

Si falla: `status: "error"` y `error` con el motivo (p. ej. falta `HF_TOKEN`, error de descarga del modelo, audio vacío).

## Variables de entorno

| Variable | Defecto | Descripción |
|---|---|---|
| `API_KEY` | — (obligatoria) | Token Bearer que usa n8n (Secret `stt-secrets/api-key`) |
| `HF_TOKEN` | vacío | Token de Hugging Face (read) para pyannote (Secret `stt-secrets/hf-token`) |
| `MODEL_NAME` | `large-v3-turbo` | Modelo faster-whisper: `large-v3-turbo` (equilibrio CPU), `large-v3` (más preciso, mucho más lento), `medium`, `small`, `tiny` (solo pruebas) |
| `COMPUTE_TYPE` | `int8` | Cuantización CPU (`int8` recomendado; `float32` más lento y pesado) |
| `LANGUAGE` | `es` | Idioma por defecto si la petición no lo indica |
| `OMP_NUM_THREADS` | `8` | Hilos de CPU para CTranslate2/PyTorch (Ryzen 5 2600: 6C/12T) |
| `ASR_BATCH_SIZE` | `4` | Tamaño de lote de WhisperX (bajar si va justo de RAM) |
| `ASR_BEAM_SIZE` | `2` | Beam search (1–2 más rápido en CPU; 5 más preciso) |
| `ALIGN_ENABLED` | `true` | Alineación wav2vec2; si falla, se continúa sin alinear con un aviso |
| `VAD_METHOD` | `silero` | Detección de voz (Silero se descarga vía torch.hub la primera vez) |
| `DIARIZE_MODEL` | `pyannote/speaker-diarization-community-1` | Modelo de diarización (gated en HF) |
| `INITIAL_PROMPT` | vacío | Texto opcional para sesgar vocabulario (p. ej. términos de obra) |
| `KEEP_MODELS_LOADED` | `false` | `false` libera los modelos de RAM entre trabajos (recomendado con 15 GiB totales); `true` acelera trabajos seguidos |
| `TURN_MERGE_GAP_S` | `1.5` | Hueco máximo entre segmentos del mismo hablante para fusionarlos en un turno |
| `RETENTION_DAYS` | `3` | Días que se conservan resultados y audios temporales (0 = sin limpieza) |
| `MAX_UPLOAD_MB` | `200` | Tamaño máximo de subida |
| `DATA_DIR` | `/data` | Directorio de datos (PVC) |
| `HF_HOME`, `TORCH_HOME`, `XDG_CACHE_HOME` | `/data/models/...` | Cachés de modelos (la imagen ya los fija en `/data/models`) |

## Puesta en marcha (runbook)

La guía conjunta está en [`../README.md`](../README.md). Resumen específico:

### 1. Dataset ZFS (una vez, requiere sudo en el host)

```bash
sudo zfs create -o mountpoint=legacy -o quota=20G -o atime=off polonia/stt-data
zfs list -o name,used,avail,quota,mountpoint polonia/stt-data
```

### 2. Secretos (fuera de Git)

```bash
kubectl create namespace stt --dry-run=client -o yaml | kubectl apply -f -
STT_API_KEY="$(openssl rand -hex 24)"
kubectl -n stt create secret generic stt-secrets \
  --from-literal=api-key="$STT_API_KEY"

# Cuando tengas el token de Hugging Face (read) y hayas aceptado las condiciones en
# https://huggingface.co/pyannote/speaker-diarization-community-1 :
kubectl -n stt patch secret stt-secrets --type merge \
  -p "{\"stringData\":{\"hf-token\":\"hf_XXXXXXXX\"}}"
kubectl -n stt rollout restart deploy/stt-api     # el pod lee el Secret al arrancar
```

Sin `hf-token`, el servicio arranca y transcribe con `diarize=false`, pero los trabajos con `diarize=true` fallan con un error claro. Tras añadir o rotar `hf-token`, reinicia el Deployment para que lo lea.

### 3. Imagen local (sin registro externo)

La imagen se construye en el Debian con Docker rootless y se carga directamente en el containerd de k3s; no se sube a ningún registro.

```bash
cd ~/homelab-gitops
bash apps/presupuestos/scripts/construir-y-cargar-imagenes.sh
# Construye stt-api:0.1.0 y presupuesto-api:0.1.0, las exporta con docker save
# y las importa con: sudo k3s ctr -n k8s.io images import ...
```

- La primera build descarga ~2 GB (PyTorch CPU, WhisperX, ffmpeg) y tarda varios minutos (~1,1 GB de imagen).
- El Deployment usa `image: docker.io/library/stt-api:0.1.0` con `imagePullPolicy: Never`: si la imagen no está cargada en containerd, el pod queda en `ErrImageNeverPull` (no sale a descargar nada).
- Para actualizar: `TAG=0.1.1 bash apps/presupuestos/scripts/construir-y-cargar-imagenes.sh`, cambia `image:` en `k8s/deployment.yaml`, commit/push y sincroniza en ArgoCD.

### 4. Despliegue con ArgoCD

1. Haz commit y push de `apps/presupuestos/stt-api/` y `clusters/homelab/stt-api.yaml` (lo haces tú).
2. Aplica la Application (o créala en la UI de ArgoCD):

```bash
kubectl apply -f clusters/homelab/stt-api.yaml
kubectl -n argocd get applications stt-api
```

3. Sincroniza `stt-api` en ArgoCD (la Application es de sincronización manual).
4. Comprueba:

```bash
kubectl -n stt get pods,pvc,svc
kubectl -n stt logs deploy/stt-api -f
kubectl -n stt port-forward svc/stt-api 8000:8000   # en otra terminal:
curl -s http://127.0.0.1:8000/health
```

### 5. Prueba de humo

```bash
# Desde el pod de n8n o con port-forward:
curl -s -X POST "http://127.0.0.1:8000/v1/jobs" \
  -H "Authorization: Bearer $STT_API_KEY" \
  -F "file=@prueba.ogg" -F "language=es" -F "diarize=true" -F "min_speakers=2" -F "max_speakers=2"
# repetir GET /v1/jobs/<job_id> hasta status=done
```

La **primera** transcripción descarga modelos a `/data/models` (Whisper, alineación, pyannote, Silero). Necesita salida a Internet (Hugging Face y GitHub para Silero). A partir de ahí quedan cacheados en el PVC.

## Rendimiento en CPU (orientativo)

- `large-v3-turbo` int8 + alineación + diarización en un Ryzen 5 2600: cuenta con **decenas de minutos para una conversación de 1 hora**; mide con un audio real de 10–15 min antes de ajustar expectativas.
- Si es demasiado lento: `MODEL_NAME=medium` o `small` (menos precisión en vocabulario técnico/números), `ASR_BEAM_SIZE=1`, o sube `OMP_NUM_THREADS` hasta 10–12 (dejando hilos para k3s).
- Memoria: pico típico ~3–5 GB; límite del pod 6 GiB, con 19,5 GB de swap en el host como colchón. Si hay OOM: `MODEL_NAME=medium` o `ASR_BATCH_SIZE=2`.
- `KEEP_MODELS_LOADED=false` evita mantener los modelos en RAM; el siguiente trabajo los recarga (~10–30 s).

## Solución de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| `La diarización está activada pero no hay HF_TOKEN...` | Falta `hf-token` en `stt-secrets` | Añádelo con `kubectl patch secret` |
| `Error en la diarización con pyannote: ... 401/403/gated` | Token inválido o no has aceptado las condiciones de `pyannote/speaker-diarization-community-1` | Acepta las condiciones en HF con la misma cuenta del token y reinicia el pod |
| `No se pudo alinear...` (warning) | Fallo puntual de descarga del modelo de alineación | El resultado sigue siendo válido con tiempos aproximados; reintenta o precalienta |
| Trabajo eternamente `queued` | Otro trabajo largo en curso (cola secuencial) | Normal; consulta `/health` (`queue_depth`, `jobs_running`) |
| `error` de memoria / pod reiniciado | Pico de RAM > 6 GiB | Baja `MODEL_NAME` a `medium`, `ASR_BATCH_SIZE=2` o amplía el límite |
| `El resultado ya no está disponible (retención)` | Pasaron más de `RETENTION_DAYS` (3) días | Reenvía el audio |
| `No se detecta voz` | Audio silencioso o volumen muy bajo | Prueba con otro audio / revisa volumen |
| Error 415 | Extensión no soportada | Usa `.ogg/.opus/.mp3/.m4a/.wav...` |

Logs: `kubectl -n stt logs deploy/stt-api -f`. Estado: `kubectl -n stt get pods`. Reinicio: `kubectl -n stt rollout restart deploy/stt-api`.

## Notas de privacidad y licencias

- El audio se guarda solo el tiempo necesario para transcribir: el archivo subido se borra al terminar el trabajo; los JSON de resultado se eliminan a los `RETENTION_DAYS` días.
- `pyannote/speaker-diarization-community-1` es un modelo *gated* de Hugging Face (licencia CC-BY-4.0 según WhisperX); revisa sus términos para uso comercial.
- WhisperX (BSD-2), faster-whisper (MIT), Silero VAD (MIT), PyTorch (BSD).

## Tests

```bash
cd apps/presupuestos/stt-api
python3 -m pytest -q tests     # solo necesita pytest (no importa whisperx/torch)
```
