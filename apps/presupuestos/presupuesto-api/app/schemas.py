"""Modelos Pydantic de entrada/salida de presupuesto-api.

El contrato principal es `PresupuestoExtraido`: el JSON que devuelve DeepSeek
(vía OpenRouter) tras analizar la transcripción de la conversación.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .normalize import parse_number


def _to_str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _to_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        out = []
        for item in value:
            if item is None:
                continue
            s = str(item).strip()
            if s:
                out.append(s)
        return out
    return [str(value)]


def _to_confianza(value: Any) -> float | None:
    f = parse_number(value)
    if f is None:
        return None
    if 1.0 < f <= 100.0:
        f = f / 100.0
    return max(0.0, min(1.0, f))


def _to_precio(value: Any) -> float | None:
    f = parse_number(value)
    if f is None or f <= 0:
        return None
    return f


class Cliente(BaseModel):
    model_config = ConfigDict(extra="ignore")

    nombre: str | None = None
    telefono: str | None = None
    direccion_obra: str | None = None
    poblacion: str | None = None

    @field_validator("nombre", "telefono", "direccion_obra", "poblacion", mode="before")
    @classmethod
    def _str_fields(cls, v: Any) -> str | None:
        return _to_str_or_none(v)


class Partida(BaseModel):
    model_config = ConfigDict(extra="ignore")

    descripcion: str
    capitulo: str | None = None
    unidad: str | None = None
    cantidad: float | None = None
    # Precio unitario indicado explícitamente por el usuario en el audio (solo modo completar).
    # Nunca lo calcula la IA; si viene informado, presupuesto-api lo usa como precio manual
    # provisional y marca la línea como "requiere_revision".
    precio_unitario: float | None = None
    medicion: str | None = None
    calidad_material: str | None = None
    notas: str | None = None
    quien_lo_pide: str | None = None
    confianza: float | None = None

    @field_validator("descripcion", mode="before")
    @classmethod
    def _descripcion(cls, v: Any) -> str:
        s = _to_str_or_none(v)
        if not s:
            raise ValueError("La partida necesita una descripción")
        return s

    @field_validator("capitulo", "unidad", "medicion", "calidad_material", "notas", "quien_lo_pide", mode="before")
    @classmethod
    def _str_fields(cls, v: Any) -> str | None:
        return _to_str_or_none(v)

    @field_validator("cantidad", mode="before")
    @classmethod
    def _cantidad(cls, v: Any) -> float | None:
        if v is None:
            return None
        return parse_number(v)

    @field_validator("precio_unitario", mode="before")
    @classmethod
    def _precio_unitario(cls, v: Any) -> float | None:
        return _to_precio(v)

    @field_validator("confianza", mode="before")
    @classmethod
    def _confianza(cls, v: Any) -> float | None:
        return _to_confianza(v)


class PresupuestoExtraido(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cliente: Cliente = Field(default_factory=Cliente)
    tipo_obra: str | None = None
    descripcion_obra: str | None = None
    ubicacion: str | None = None
    estancias: list[str] = Field(default_factory=list)
    partidas: list[Partida] = Field(default_factory=list)
    condiciones: list[str] = Field(default_factory=list)
    plazo_estimado: str | None = None
    dudas: list[str] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)
    resumen: str | None = None

    @field_validator("cliente", mode="before")
    @classmethod
    def _cliente(cls, v: Any) -> Any:
        return v if v is not None else {}

    @field_validator("tipo_obra", "descripcion_obra", "ubicacion", "plazo_estimado", "resumen", mode="before")
    @classmethod
    def _str_fields(cls, v: Any) -> str | None:
        return _to_str_or_none(v)

    @field_validator("estancias", "condiciones", "dudas", "avisos", mode="before")
    @classmethod
    def _list_fields(cls, v: Any) -> list[str]:
        return _to_str_list(v)

    @field_validator("partidas", mode="before")
    @classmethod
    def _partidas(cls, v: Any) -> Any:
        if v is None:
            return []
        if isinstance(v, dict):
            return [v]
        return v


class Empresa(BaseModel):
    model_config = ConfigDict(extra="ignore")

    nombre: str | None = None
    cif: str | None = None
    direccion: str | None = None
    poblacion: str | None = None
    telefono: str | None = None
    email: str | None = None
    web: str | None = None


def _pct(value: Any) -> float | None:
    f = parse_number(value)
    if f is None:
        return None
    return max(0.0, min(100.0, f))


class OpcionesGeneracion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    iva_pct: float | None = None
    gastos_generales_pct: float | None = None
    beneficio_pct: float | None = None
    empresa: Empresa | None = None
    notas: str | None = None

    @field_validator("iva_pct", "gastos_generales_pct", "beneficio_pct", mode="before")
    @classmethod
    def _pcts(cls, v: Any) -> float | None:
        return _pct(v)

    @field_validator("empresa", mode="before")
    @classmethod
    def _empresa(cls, v: Any) -> Any:
        return {} if v is None else v

    @field_validator("notas", mode="before")
    @classmethod
    def _notas(cls, v: Any) -> str | None:
        return _to_str_or_none(v)


class GenerarPresupuestoRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    presupuesto: PresupuestoExtraido
    opciones: OpcionesGeneracion = Field(default_factory=OpcionesGeneracion)
    meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("opciones", mode="before")
    @classmethod
    def _opciones(cls, v: Any) -> Any:
        return {} if v is None else v

    @field_validator("meta", mode="before")
    @classmethod
    def _meta(cls, v: Any) -> dict[str, Any]:
        return v if isinstance(v, dict) else {}


class ActualizacionPartida(BaseModel):
    """Cambios que aporta un audio nuevo sobre una partida existente.

    Los campos en `None` significan "no cambiar": la API conserva el valor previo.
    El nombre del campo `numero` es el número de línea del presupuesto existente (1..N).
    """

    model_config = ConfigDict(extra="ignore")

    numero: int = Field(ge=1)
    descripcion: str | None = None
    capitulo: str | None = None
    unidad: str | None = None
    cantidad: float | None = None
    precio_unitario: float | None = None
    medicion: str | None = None
    calidad_material: str | None = None
    notas: str | None = None
    quien_lo_pide: str | None = None
    confianza: float | None = None
    explicacion: str | None = None

    @field_validator("descripcion", "capitulo", "unidad", "medicion", "calidad_material",
                     "notas", "quien_lo_pide", "explicacion", mode="before")
    @classmethod
    def _str_fields(cls, v: Any) -> str | None:
        return _to_str_or_none(v)

    @field_validator("cantidad", mode="before")
    @classmethod
    def _cantidad(cls, v: Any) -> float | None:
        if v is None:
            return None
        return parse_number(v)

    @field_validator("precio_unitario", mode="before")
    @classmethod
    def _precio_unitario(cls, v: Any) -> float | None:
        return _to_precio(v)

    @field_validator("confianza", mode="before")
    @classmethod
    def _confianza(cls, v: Any) -> float | None:
        return _to_confianza(v)


class CompletarPresupuestoRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    actualizaciones: list[ActualizacionPartida] = Field(default_factory=list)
    partidas_nuevas: list[Partida] = Field(default_factory=list)
    dudas_resueltas: list[int] = Field(default_factory=list)
    dudas_nuevas: list[str] = Field(default_factory=list)
    avisos_nuevos: list[str] = Field(default_factory=list)
    resumen_actualizacion: str | None = None
    opciones: OpcionesGeneracion = Field(default_factory=OpcionesGeneracion)
    meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("actualizaciones", "partidas_nuevas", mode="before")
    @classmethod
    def _lists_partidas(cls, v: Any) -> Any:
        if v is None:
            return []
        if isinstance(v, dict):
            return [v]
        return v

    @field_validator("dudas_resueltas", mode="before")
    @classmethod
    def _dudas_resueltas(cls, v: Any) -> list[int]:
        if v is None:
            return []
        if not isinstance(v, (list, tuple, set)):
            v = [v]
        out: list[int] = []
        for item in v:
            n = parse_number(item)
            if n is not None and float(n).is_integer() and n >= 1:
                out.append(int(n))
        return out

    @field_validator("dudas_nuevas", "avisos_nuevos", mode="before")
    @classmethod
    def _list_fields(cls, v: Any) -> list[str]:
        return _to_str_list(v)

    @field_validator("resumen_actualizacion", mode="before")
    @classmethod
    def _resumen(cls, v: Any) -> str | None:
        return _to_str_or_none(v)

    @field_validator("opciones", mode="before")
    @classmethod
    def _opciones(cls, v: Any) -> Any:
        return {} if v is None else v

    @field_validator("meta", mode="before")
    @classmethod
    def _meta(cls, v: Any) -> dict[str, Any]:
        return v if isinstance(v, dict) else {}


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    estado: Literal["borrador", "aprobado", "editado", "rechazado"] = "aprobado"
    comentario: str | None = None

    @field_validator("comentario", mode="before")
    @classmethod
    def _comentario(cls, v: Any) -> str | None:
        return _to_str_or_none(v)
