"""Persistencia de trabajos de transcripción en SQLite (/data/jobs.db).

La cola vive en memoria (un único worker secuencial); SQLite guarda el estado
para que n8n pueda consultar el progreso y para recuperar trabajos pendientes
si el pod se reinicia.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'queued',
    progress REAL NOT NULL DEFAULT 0,
    filename TEXT,
    params TEXT NOT NULL,
    result_meta TEXT,
    error TEXT,
    created_ts REAL NOT NULL,
    started_ts REAL,
    finished_ts REAL,
    processing_seconds REAL,
    duration_s REAL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_finished ON jobs(finished_ts);
"""

_UPDATABLE_COLUMNS = {
    "status",
    "stage",
    "progress",
    "result_meta",
    "error",
    "started_ts",
    "finished_ts",
    "processing_seconds",
    "duration_s",
}


class JobStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 30000")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(_SCHEMA)

    def create_job(self, job_id: str, filename: str, params: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO jobs (id, status, stage, progress, filename, params, created_ts)
                   VALUES (?, 'queued', 'queued', 0, ?, ?, ?)""",
                (job_id, filename, json.dumps(params, ensure_ascii=False), time.time()),
            )

    def update_job(self, job_id: str, **fields: Any) -> None:
        cols = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in _UPDATABLE_COLUMNS:
                raise ValueError(f"Columna no actualizable: {key}")
            if key == "result_meta" and value is not None:
                value = json.dumps(value, ensure_ascii=False)
            cols.append(f"{key} = ?")
            values.append(value)
        if not cols:
            return
        values.append(job_id)
        with self._conn() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(cols)} WHERE id = ?", values)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_dict(row)

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_ts DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def reset_running_to_queued(self) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'queued', stage = 'queued', progress = 0 WHERE status = 'running'"
            )

    def pending_jobs(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status IN ('queued', 'running') ORDER BY created_ts ASC"
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def count_by_status(self, status: str) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE status = ?", (status,)).fetchone()
        return int(row["n"]) if row else 0

    def old_jobs(self, cutoff_ts: float) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM jobs
                   WHERE status IN ('done', 'error')
                     AND COALESCE(finished_ts, created_ts) < ?""",
                (cutoff_ts,),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def delete_job(self, job_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        for key in ("params", "result_meta"):
            if data.get(key):
                try:
                    data[key] = json.loads(data[key])
                except (TypeError, ValueError):
                    pass
        return data
