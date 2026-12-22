"""Acceso a PostgreSQL (base de datos central `postgres.postgre-vyr`).

Tablas (se crean solas al arrancar, idempotente):
  - catalogo_partidas: partidas normalizadas extraídas de presupuestos históricos.
  - importaciones_catalogo: histórico de importaciones.
  - presupuestos_generados: presupuestos creados + feedback.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import get_settings

_DDL = """
CREATE TABLE IF NOT EXISTS catalogo_partidas (
    id BIGSERIAL PRIMARY KEY,
    clave_norm TEXT NOT NULL UNIQUE,
    descripcion TEXT NOT NULL,
    descripcion_norm TEXT NOT NULL,
    unidad TEXT,
    capitulo TEXT,
    precio_unitario NUMERIC(12,4) NOT NULL,
    precio_min NUMERIC(12,4),
    precio_max NUMERIC(12,4),
    num_apariciones INTEGER NOT NULL DEFAULT 1,
    origen TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_catalogo_desc_norm ON catalogo_partidas (descripcion_norm);

CREATE TABLE IF NOT EXISTS importaciones_catalogo (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    archivo TEXT NOT NULL,
    importadas INTEGER NOT NULL DEFAULT 0,
    omitidas INTEGER NOT NULL DEFAULT 0,
    insertadas INTEGER NOT NULL DEFAULT 0,
    actualizadas INTEGER NOT NULL DEFAULT 0,
    detalle JSONB
);

CREATE TABLE IF NOT EXISTS presupuestos_generados (
    id TEXT PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revision INTEGER NOT NULL DEFAULT 1,
    cliente_nombre TEXT,
    tipo_obra TEXT,
    payload JSONB NOT NULL,
    resultado JSONB NOT NULL,
    archivo TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'borrador',
    feedback TEXT,
    coste_openrouter_usd NUMERIC(14,6)
);
CREATE INDEX IF NOT EXISTS idx_presupuestos_created ON presupuestos_generados (created_at DESC);
"""

# Migraciones idempotentes para instalaciones ya creadas con la versión 0.1.1.
_MIGRATIONS = """
ALTER TABLE presupuestos_generados ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE presupuestos_generados ADD COLUMN IF NOT EXISTS revision INTEGER NOT NULL DEFAULT 1;
"""


def _dsn() -> str:
    dsn = get_settings().database_url
    if not dsn:
        raise RuntimeError("DATABASE_URL no está configurada")
    return dsn


@contextmanager
def _conn() -> Iterator[psycopg.Connection]:
    with psycopg.connect(_dsn(), connect_timeout=6, row_factory=dict_row) as conn:
        yield conn


def init_db() -> None:
    with _conn() as conn:
        conn.execute(_DDL)
        conn.execute(_MIGRATIONS)
        conn.commit()


# ---------------------------------------------------------------------------
# Catálogo
# ---------------------------------------------------------------------------
def _float_or_none(v: Any) -> float | None:
    return float(v) if v is not None else None


def _row_catalogo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "descripcion": row["descripcion"],
        "descripcion_norm": row["descripcion_norm"],
        "unidad": row["unidad"],
        "capitulo": row["capitulo"],
        "precio_unitario": float(row["precio_unitario"]) if row["precio_unitario"] is not None else 0.0,
        "precio_min": _float_or_none(row.get("precio_min")),
        "precio_max": _float_or_none(row.get("precio_max")),
        "num_apariciones": row.get("num_apariciones", 1),
        "origen": row.get("origen"),
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


def upsert_catalogo(items: list[dict[str, Any]]) -> dict[str, int]:
    """Inserta o actualiza partidas del catálogo. El último precio importado manda."""
    inserted = updated = 0
    sql = """
        INSERT INTO catalogo_partidas
            (clave_norm, descripcion, descripcion_norm, unidad, capitulo,
             precio_unitario, precio_min, precio_max, num_apariciones, origen)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (clave_norm) DO UPDATE SET
            descripcion = EXCLUDED.descripcion,
            unidad = COALESCE(EXCLUDED.unidad, catalogo_partidas.unidad),
            capitulo = COALESCE(EXCLUDED.capitulo, catalogo_partidas.capitulo),
            precio_unitario = EXCLUDED.precio_unitario,
            precio_min = LEAST(COALESCE(catalogo_partidas.precio_min, EXCLUDED.precio_min), EXCLUDED.precio_min),
            precio_max = GREATEST(COALESCE(catalogo_partidas.precio_max, EXCLUDED.precio_max), EXCLUDED.precio_max),
            num_apariciones = catalogo_partidas.num_apariciones + EXCLUDED.num_apariciones,
            origen = EXCLUDED.origen,
            updated_at = now()
        RETURNING (xmax = 0) AS inserted
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            for item in items:
                desc_norm = item["descripcion_norm"]
                unidad = item.get("unidad")
                clave = f"{desc_norm}|{unidad or ''}"
                cur.execute(
                    sql,
                    (
                        clave,
                        item["descripcion"],
                        desc_norm,
                        unidad,
                        item.get("capitulo"),
                        item["precio_unitario"],
                        item.get("precio_min", item["precio_unitario"]),
                        item.get("precio_max", item["precio_unitario"]),
                        int(item.get("apariciones", 1)),
                        item.get("origen"),
                    ),
                )
                row = cur.fetchone()
                if row and row.get("inserted"):
                    inserted += 1
                else:
                    updated += 1
        conn.commit()
    return {"insertadas": inserted, "actualizadas": updated}


def fetch_catalogo(limit: int | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM catalogo_partidas ORDER BY descripcion ASC"
    params: tuple[Any, ...] = ()
    if limit is not None:
        sql += " LIMIT %s"
        params = (int(limit),)
    with _conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_catalogo(r) for r in rows]


def contar_catalogo() -> int:
    with _conn() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM catalogo_partidas").fetchone()
    return int(row["n"]) if row else 0


def insert_import_log(
    *, archivo: str, importadas: int, omitidas: int, insertadas: int, actualizadas: int, detalle: dict[str, Any]
) -> int:
    with _conn() as conn:
        row = conn.execute(
            """INSERT INTO importaciones_catalogo
               (archivo, importadas, omitidas, insertadas, actualizadas, detalle)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
            (archivo, importadas, omitidas, insertadas, actualizadas, Jsonb(detalle)),
        ).fetchone()
        conn.commit()
    return int(row["id"])


# ---------------------------------------------------------------------------
# Presupuestos generados
# ---------------------------------------------------------------------------
def insert_presupuesto(
    *,
    presupuesto_id: str,
    cliente_nombre: str | None,
    tipo_obra: str | None,
    payload: dict[str, Any],
    resultado: dict[str, Any],
    archivo: str,
    coste_openrouter_usd: float | None = None,
) -> None:
    with _conn() as conn:
        conn.execute(
            """INSERT INTO presupuestos_generados
               (id, cliente_nombre, tipo_obra, payload, resultado, archivo, estado, coste_openrouter_usd)
               VALUES (%s, %s, %s, %s, %s, %s, 'borrador', %s)""",
            (
                presupuesto_id,
                cliente_nombre,
                tipo_obra,
                Jsonb(payload),
                Jsonb(resultado),
                archivo,
                coste_openrouter_usd,
            ),
        )
        conn.commit()


def _row_presupuesto(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        "revision": int(row.get("revision") or 1),
        "cliente_nombre": row.get("cliente_nombre"),
        "tipo_obra": row.get("tipo_obra"),
        "estado": row.get("estado"),
        "feedback": row.get("feedback"),
        "archivo": row.get("archivo"),
        "coste_openrouter_usd": float(row["coste_openrouter_usd"]) if row.get("coste_openrouter_usd") is not None else None,
        "payload": row.get("payload"),
        "resultado": row.get("resultado"),
    }


def get_presupuesto(presupuesto_id: str) -> dict[str, Any] | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM presupuestos_generados WHERE id = %s", (presupuesto_id,)).fetchone()
    return _row_presupuesto(row) if row else None


def update_presupuesto(
    *,
    presupuesto_id: str,
    cliente_nombre: str | None,
    tipo_obra: str | None,
    payload: dict[str, Any],
    resultado: dict[str, Any],
    archivo: str,
    coste_openrouter_usd: float | None = None,
) -> dict[str, Any] | None:
    """Actualiza un presupuesto existente (completar) conservando id, estado y feedback."""
    with _conn() as conn:
        row = conn.execute(
            """UPDATE presupuestos_generados
               SET cliente_nombre = %s,
                   tipo_obra = %s,
                   payload = %s,
                   resultado = %s,
                   archivo = %s,
                   coste_openrouter_usd = %s,
                   updated_at = now(),
                   revision = revision + 1
               WHERE id = %s
               RETURNING *""",
            (
                cliente_nombre,
                tipo_obra,
                Jsonb(payload),
                Jsonb(resultado),
                archivo,
                coste_openrouter_usd,
                presupuesto_id,
            ),
        ).fetchone()
        conn.commit()
    return _row_presupuesto(row) if row else None


def update_feedback(presupuesto_id: str, estado: str, comentario: str | None) -> dict[str, Any] | None:
    with _conn() as conn:
        row = conn.execute(
            """UPDATE presupuestos_generados SET estado = %s, feedback = COALESCE(%s, feedback)
               WHERE id = %s RETURNING *""",
            (estado, comentario, presupuesto_id),
        ).fetchone()
        conn.commit()
    return _row_presupuesto(row) if row else None


# ---------------------------------------------------------------------------
# Salud
# ---------------------------------------------------------------------------
def db_health() -> dict[str, Any]:
    try:
        with _conn() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM catalogo_partidas").fetchone()
            last = conn.execute(
                "SELECT archivo, created_at, importadas FROM importaciones_catalogo ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return {
            "ok": True,
            "catalogo_partidas": int(row["n"]) if row else 0,
            "ultima_importacion": (
                {"archivo": last["archivo"], "fecha": last["created_at"].isoformat(), "importadas": last["importadas"]}
                if last else None
            ),
        }
    except Exception as exc:  # noqa: BLE001 - health nunca debe lanzar
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
