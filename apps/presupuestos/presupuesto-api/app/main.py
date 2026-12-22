"""API HTTP de presupuesto-api.

Endpoints (todos con Authorization: Bearer <API_KEY> salvo / y /health):
  GET  /health
  POST /v1/catalogo/importar            (multipart, uno o varios .xlsx históricos)
  GET  /v1/catalogo/buscar?q=&unidad=   (búsqueda difusa para depurar)
  GET  /v1/catalogo                     (listado)
  POST /v1/presupuestos/generar         (JSON extraído por la IA -> cálculo + Excel)
  GET  /v1/presupuestos/{id}            (registro guardado)
  GET  /v1/presupuestos/{id}/excel      (descarga del .xlsx)
  POST /v1/presupuestos/{id}/feedback   (aprobado / editado / rechazado)
"""
from __future__ import annotations

import logging
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from . import db
from .calc import calcular_presupuesto
from .catalog import parse_catalogo_excel
from .config import get_settings
from .excel_builder import construir_excel
from .matching import buscar_candidatos, preparar_catalogo
from .schemas import FeedbackRequest, GenerarPresupuestoRequest

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("presupuesto-api")

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CHUNK = 1024 * 1024


def require_api_key(authorization: str | None = Header(default=None)) -> None:
    expected = get_settings().api_key
    if not expected:
        raise HTTPException(status_code=503, detail="API_KEY no está configurada en el servidor")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Falta la cabecera Authorization: Bearer <token>")
    token = authorization[7:].strip()
    if not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Token de API inválido")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    try:
        db.init_db()
        logger.info("Base de datos inicializada correctamente")
    except Exception as exc:  # la BD puede tardar en estar lista; se reintenta en cada petición
        logger.warning("No se pudo inicializar la base de datos al arrancar: %s: %s", type(exc).__name__, exc)
    yield


app = FastAPI(
    title="presupuesto-api",
    version=get_settings().version,
    description="Catálogo de precios históricos, cálculo determinista y generación de Excel de presupuestos.",
    lifespan=lifespan,
)


def _db_call(fn, *args, **kwargs):
    """Ejecuta una operación de BD traduciendo errores a 503 con mensaje claro."""
    try:
        return fn(*args, **kwargs)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("Error de base de datos en %s", getattr(fn, "__name__", fn))
        raise HTTPException(
            status_code=503,
            detail=f"Base de datos no disponible ({type(exc).__name__}). Revisa DATABASE_URL y el estado de PostgreSQL.",
        ) from exc


def _nuevo_id(fecha: datetime) -> str:
    return f"PRES-{fecha.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"


@app.get("/")
def root() -> dict[str, Any]:
    s = get_settings()
    return {
        "service": s.service_name,
        "version": s.version,
        "description": "Catálogo histórico + cálculo determinista + Excel de presupuestos.",
        "endpoints": [
            "/health", "/v1/catalogo/importar", "/v1/catalogo/buscar", "/v1/catalogo",
            "/v1/presupuestos/generar", "/v1/presupuestos/{id}", "/v1/presupuestos/{id}/excel",
            "/v1/presupuestos/{id}/feedback", "docs: /docs",
        ],
    }


@app.get("/health")
def health() -> dict[str, Any]:
    s = get_settings()
    db_info = db.db_health() if s.database_url else {"ok": False, "error": "DATABASE_URL no configurada"}
    return {
        "status": "ok" if db_info.get("ok") else "degraded",
        "service": s.service_name,
        "version": s.version,
        "db_ok": bool(db_info.get("ok")),
        "db": db_info,
        "iva_pct": s.iva_pct,
        "gastos_generales_pct": s.gastos_generales_pct,
        "beneficio_pct": s.beneficio_pct,
        "match_threshold": s.match_threshold,
    }


# ---------------------------------------------------------------------------
# Catálogo
# ---------------------------------------------------------------------------
@app.post("/v1/catalogo/importar", dependencies=[Depends(require_api_key)])
async def importar_catalogo(
    files: list[UploadFile] = File(..., description="Uno o varios Excel (.xlsx) de presupuestos históricos"),
) -> dict[str, Any]:
    s = get_settings()
    max_bytes = s.max_import_mb * 1024 * 1024
    resultados: list[dict[str, Any]] = []
    total_ins = total_act = total_imp = total_omi = 0

    for up in files:
        original = Path(up.filename or "catalogo.xlsx").name
        if not original.lower().endswith((".xlsx", ".xlsm")):
            resultados.append({"archivo": original, "error": "Formato no soportado (se requiere .xlsx/.xlsm)."})
            await up.close()
            continue
        data = await up.read(max_bytes + 1)
        await up.close()
        if len(data) > max_bytes:
            resultados.append({"archivo": original, "error": f"Archivo demasiado grande (máx. {s.max_import_mb} MB)."})
            continue
        if not data:
            resultados.append({"archivo": original, "error": "Archivo vacío."})
            continue

        # Copia de trazabilidad del original en el PVC
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in original)
        dest = s.entrada_dir / f"{stamp}_{safe_name}"
        dest.write_bytes(data)

        items, stats = parse_catalogo_excel(data, original)
        if items:
            counts = _db_call(db.upsert_catalogo, items)
        else:
            counts = {"insertadas": 0, "actualizadas": 0}
        _db_call(
            db.insert_import_log,
            archivo=original,
            importadas=stats.get("importadas", 0),
            omitidas=stats.get("omitidas", 0),
            insertadas=counts["insertadas"],
            actualizadas=counts["actualizadas"],
            detalle={"estadisticas": stats},
        )
        total_ins += counts["insertadas"]
        total_act += counts["actualizadas"]
        total_imp += stats.get("importadas", 0)
        total_omi += stats.get("omitidas", 0)
        resultados.append({
            "archivo": original,
            "copia": str(dest),
            "estadisticas": stats,
            **counts,
        })

    return {
        "archivos": resultados,
        "resumen": {
            "archivos": len(files),
            "partidas_importadas": total_imp,
            "insertadas": total_ins,
            "actualizadas": total_act,
            "lineas_omitidas": total_omi,
        },
    }


@app.get("/v1/catalogo/buscar", dependencies=[Depends(require_api_key)])
def buscar_catalogo(
    q: str = Query(..., min_length=2, description="Descripción de la partida a buscar"),
    unidad: str | None = Query(default=None, description="Unidad (m2, m3, ml, ud...)"),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, Any]:
    catalogo = _db_call(db.fetch_catalogo)
    preparado = preparar_catalogo(catalogo)
    candidatos = buscar_candidatos(q, unidad, preparado, limit=limit)
    return {"query": q, "unidad": unidad, "total_catalogo": len(catalogo), "resultados": candidatos}


@app.get("/v1/catalogo", dependencies=[Depends(require_api_key)])
def listar_catalogo(limit: int = Query(default=200, ge=1, le=2000)) -> dict[str, Any]:
    total = _db_call(db.contar_catalogo)
    items = _db_call(db.fetch_catalogo, limit)
    return {"total": total, "count": len(items), "items": items}


# ---------------------------------------------------------------------------
# Presupuestos
# ---------------------------------------------------------------------------
@app.post("/v1/presupuestos/generar", dependencies=[Depends(require_api_key)])
def generar_presupuesto(req: GenerarPresupuestoRequest) -> dict[str, Any]:
    s = get_settings()
    ahora = datetime.now(timezone.utc)
    presupuesto_id = _nuevo_id(ahora)

    # Opciones: petición > configuración del servidor > valores por defecto
    op_req = req.opciones
    iva_pct = op_req.iva_pct if op_req.iva_pct is not None else s.iva_pct
    gg_pct = op_req.gastos_generales_pct if op_req.gastos_generales_pct is not None else s.gastos_generales_pct
    benef_pct = op_req.beneficio_pct if op_req.beneficio_pct is not None else s.beneficio_pct

    empresa = {
        "nombre": s.empresa_nombre,
        "cif": s.empresa_cif,
        "direccion": s.empresa_direccion,
        "poblacion": s.empresa_poblacion,
        "telefono": s.empresa_telefono,
        "email": s.empresa_email,
        "web": s.empresa_web,
    }
    if op_req.empresa is not None:
        for k, v in op_req.empresa.model_dump().items():
            if v not in (None, ""):
                empresa[k] = v

    opciones_calc = {
        "iva_pct": iva_pct,
        "gastos_generales_pct": gg_pct,
        "beneficio_pct": benef_pct,
        "match_threshold": s.match_threshold,
        "empresa": empresa,
        "notas": op_req.notas,
    }
    extraido = req.presupuesto.model_dump()
    meta: dict[str, Any] = dict(req.meta or {})
    meta.setdefault("modelo", meta.get("modelo"))
    meta["servicio"] = {"nombre": s.service_name, "version": s.version}

    catalogo = _db_call(db.fetch_catalogo)
    resultado = calcular_presupuesto(
        extraido,
        catalogo,
        opciones_calc,
        presupuesto_id=presupuesto_id,
        fecha=ahora,
        meta=meta,
    )
    resultado["opciones"]["match_threshold"] = s.match_threshold

    archivo_path = s.salidas_dir / f"{presupuesto_id}.xlsx"
    try:
        construir_excel(resultado, archivo_path)
    except Exception as exc:
        logger.exception("Error generando el Excel del presupuesto %s", presupuesto_id)
        archivo_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"No se pudo generar el Excel: {type(exc).__name__}: {exc}") from exc

    coste = meta.get("coste_openrouter_usd")
    try:
        coste_f = float(coste) if coste is not None else None
    except (TypeError, ValueError):
        coste_f = None

    payload = {
        "presupuesto": extraido,
        "opciones": req.opciones.model_dump(),
        "meta": meta,
    }
    try:
        _db_call(
            db.insert_presupuesto,
            presupuesto_id=presupuesto_id,
            cliente_nombre=(extraido.get("cliente") or {}).get("nombre"),
            tipo_obra=extraido.get("tipo_obra"),
            payload=payload,
            resultado=resultado,
            archivo=str(archivo_path),
            coste_openrouter_usd=coste_f,
        )
    except HTTPException:
        archivo_path.unlink(missing_ok=True)
        raise

    resultado["archivo_url"] = f"/v1/presupuestos/{presupuesto_id}/excel"
    resultado["estado"] = "borrador"
    logger.info(
        "Presupuesto %s generado: %s partidas (%s calculadas, %s pendientes), total %s €, catálogo %s partidas",
        presupuesto_id,
        resultado["resumen"]["partidas_total"],
        resultado["resumen"]["partidas_calculadas"],
        resultado["resumen"]["partidas_pendientes"],
        resultado["resumen"]["total"],
        len(catalogo),
    )
    return resultado


@app.get("/v1/presupuestos/{presupuesto_id}", dependencies=[Depends(require_api_key)])
def obtener_presupuesto(presupuesto_id: str) -> dict[str, Any]:
    row = _db_call(db.get_presupuesto, presupuesto_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Presupuesto no encontrado")
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "estado": row["estado"],
        "feedback": row["feedback"],
        "coste_openrouter_usd": row["coste_openrouter_usd"],
        "archivo_url": f"/v1/presupuestos/{row['id']}/excel",
        "payload": row["payload"],
        "resultado": row["resultado"],
    }


@app.get("/v1/presupuestos/{presupuesto_id}/excel", dependencies=[Depends(require_api_key)])
def descargar_excel(presupuesto_id: str) -> FileResponse:
    row = _db_call(db.get_presupuesto, presupuesto_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Presupuesto no encontrado")
    archivo = Path(row["archivo"])
    if not archivo.is_file():
        raise HTTPException(status_code=404, detail="El archivo Excel ya no está disponible en disco")
    return FileResponse(
        path=str(archivo),
        media_type=XLSX_MIME,
        filename=f"presupuesto_{presupuesto_id}.xlsx",
    )


@app.post("/v1/presupuestos/{presupuesto_id}/feedback", dependencies=[Depends(require_api_key)])
def enviar_feedback(presupuesto_id: str, req: FeedbackRequest) -> JSONResponse:
    row = _db_call(db.update_feedback, presupuesto_id, req.estado, req.comentario)
    if row is None:
        raise HTTPException(status_code=404, detail="Presupuesto no encontrado")
    return JSONResponse({
        "id": row["id"],
        "estado": row["estado"],
        "feedback": row["feedback"],
        "ok": True,
    })
