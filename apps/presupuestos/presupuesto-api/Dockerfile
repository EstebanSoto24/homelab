# presupuesto-api: catálogo histórico + cálculo determinista + generación de Excel.
# Servicio ligero (sin modelos de IA): openpyxl + psycopg + FastAPI.
FROM python:3.12-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

RUN useradd --uid 10000 --create-home --home-dir /home/app --shell /usr/sbin/nologin app

COPY app /app/app

RUN mkdir -p /data && chown -R 10000:10000 /data /app
USER 10000:10000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--timeout-keep-alive", "65"]
