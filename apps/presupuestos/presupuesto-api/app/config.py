"""Configuración de presupuesto-api (variables de entorno)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SERVICE_NAME = "presupuesto-api"
SERVICE_VERSION = "0.1.1"


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw.replace(",", "."))


@dataclass(frozen=True)
class Settings:
    service_name: str = SERVICE_NAME
    version: str = SERVICE_VERSION
    # --- HTTP ---
    api_key: str = ""
    # --- Datos ---
    data_dir: Path = Path("/data")
    database_url: str = ""
    # --- Cálculo ---
    iva_pct: float = 21.0
    gastos_generales_pct: float = 0.0
    beneficio_pct: float = 0.0
    match_threshold: float = 0.50
    # --- Cabecera del presupuesto (configurable por entorno) ---
    empresa_nombre: str = "Empresa de Construcciones"
    empresa_cif: str = ""
    empresa_direccion: str = ""
    empresa_poblacion: str = ""
    empresa_telefono: str = ""
    empresa_email: str = ""
    empresa_web: str = ""
    # --- Límites de importación ---
    max_import_mb: int = 20

    @property
    def salidas_dir(self) -> Path:
        return self.data_dir / "salidas"

    @property
    def entrada_dir(self) -> Path:
        return self.data_dir / "entrada"

    @property
    def plantilla_dir(self) -> Path:
        return self.data_dir / "plantilla"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.salidas_dir, self.entrada_dir, self.plantilla_dir):
            path.mkdir(parents=True, exist_ok=True)


def _build_settings() -> Settings:
    return Settings(
        api_key=os.getenv("API_KEY", ""),
        data_dir=Path(os.getenv("DATA_DIR", "/data")).resolve(),
        database_url=os.getenv("DATABASE_URL", ""),
        iva_pct=_env_float("IVA_PCT", 21.0),
        gastos_generales_pct=_env_float("GG_PCT", 0.0),
        beneficio_pct=_env_float("BENEFICIO_PCT", 0.0),
        match_threshold=_env_float("MATCH_THRESHOLD", 0.50),
        empresa_nombre=os.getenv("EMPRESA_NOMBRE", "Empresa de Construcciones"),
        empresa_cif=os.getenv("EMPRESA_CIF", ""),
        empresa_direccion=os.getenv("EMPRESA_DIRECCION", ""),
        empresa_poblacion=os.getenv("EMPRESA_POBLACION", ""),
        empresa_telefono=os.getenv("EMPRESA_TELEFONO", ""),
        empresa_email=os.getenv("EMPRESA_EMAIL", ""),
        empresa_web=os.getenv("EMPRESA_WEB", ""),
        max_import_mb=int(os.getenv("MAX_IMPORT_MB", "20")),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return _build_settings()
