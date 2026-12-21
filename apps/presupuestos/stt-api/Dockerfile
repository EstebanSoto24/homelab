# stt-api: transcripción de audio a texto con separación de hablantes (CPU-only).
# WhisperX 3.8.6 (faster-whisper large-v3-turbo int8) + alineación wav2vec2 + pyannote community-1 + ffmpeg.
FROM python:3.12-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OMP_NUM_THREADS=8 \
    MKL_NUM_THREADS=8 \
    HF_HOME=/data/models/huggingface \
    TORCH_HOME=/data/models/torch \
    XDG_CACHE_HOME=/data/models/cache

# ffmpeg: decodificación de audio (telegram OGG/Opus, m4a, mp3, wav...).
# libgomp1: necesario para CTranslate2/PyTorch en CPU.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

# PyTorch CPU (evita arrastrar las librerías CUDA, ~3 GB, que no se usan en este servidor).
# WhisperX 3.8.6 requiere torch~=2.8.0, torchaudio~=2.8.0 y torchvision~=0.23.0.
RUN pip install --index-url https://download.pytorch.org/whl/cpu \
        torch==2.8.0 torchaudio==2.8.0 torchvision==0.23.0

COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

RUN useradd --uid 10000 --create-home --home-dir /home/app --shell /usr/sbin/nologin app

WORKDIR /app
COPY app /app/app

RUN mkdir -p /data && chown -R 10000:10000 /data /app
USER 10000:10000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

# Un solo worker: la inferencia en CPU es secuencial y cada proceso duplicaría los modelos en RAM.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--timeout-keep-alive", "65"]
