"""Emparejamiento difuso entre partidas detectadas por la IA y el catálogo histórico.

Heurística determinista y sin dependencias externas:
  - normaliza texto (sin acentos, minúsculas) y unidades
  - puntúa solapamiento de tokens (ponderado), cobertura, similitud de secuencia
    y coincidencia de unidad
  - devuelve la mejor coincidencia si supera el umbral configurado

Se puede sustituir/mejorar más adelante con embeddings (pgvector) sin cambiar
el contrato de la API.
"""
from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from .normalize import norm_text, norm_unit

STOPWORDS = {
    "de", "del", "la", "el", "los", "las", "un", "una", "unos", "unas", "y", "o",
    "u", "e", "en", "con", "sin", "para", "por", "a", "al", "se", "que", "su",
    "sus", "lo", "le", "les", "como", "mas", "más", "sobre", "entre", "mediante",
    "tipo", "zona", "hacer", "realizar", "nuevo", "nueva", "nuevos", "nuevas",
}

# Peso de cada componente del score (suman 1.0 sin el ajuste de unidad)
W_CONTAINMENT = 0.65
W_COVERAGE = 0.10
W_SEQUENCE = 0.20
W_SUBSTRING = 0.05
UNIT_BONUS = 0.05
UNIT_PENALTY = 0.05
MIN_SHARED_TOKENS = 1


def _stem(word: str) -> str:
    """Plural simple español: paredes->pared, azulejos->azulejo, puertas->puerta."""
    if len(word) > 4 and word.endswith("es") and not word.endswith("ses"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text: Any) -> set[str]:
    n = norm_text(text)
    if not n:
        return set()
    out: set[str] = set()
    for raw in n.split():
        if raw in STOPWORDS or len(raw) <= 1:
            continue
        out.add(_stem(raw))
    return out


def preparar_catalogo(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Añade campos internos de búsqueda (_norm, _tokens) a las filas del catálogo."""
    prepared: list[dict[str, Any]] = []
    for item in items:
        copy = dict(item)
        copy["_norm"] = norm_text(copy.get("descripcion"))
        copy["_tokens"] = tokenize(copy.get("descripcion"))
        copy["unidad"] = norm_unit(copy.get("unidad")) if copy.get("unidad") else copy.get("unidad")
        prepared.append(copy)
    return prepared


def _public(item: dict[str, Any]) -> dict[str, Any]:
    """Quita los campos internos (_norm, _tokens) antes de devolverlo por la API."""
    return {k: v for k, v in item.items() if not k.startswith("_")}


def similitud(descripcion: Any, unidad: Any, item: dict[str, Any]) -> float:
    """Score 0..1 entre una partida detectada y una fila del catálogo preparada."""
    q_norm = norm_text(descripcion)
    c_norm = item.get("_norm") or norm_text(item.get("descripcion"))
    if not q_norm or not c_norm:
        return 0.0
    if q_norm == c_norm:
        return 1.0

    q_tokens = tokenize(descripcion)
    c_tokens = item.get("_tokens") or tokenize(item.get("descripcion"))
    inter = q_tokens & c_tokens
    if len(inter) < MIN_SHARED_TOKENS:
        return 0.0

    containment = len(inter) / len(q_tokens) if q_tokens else 0.0
    coverage = len(inter) / len(c_tokens) if c_tokens else 0.0
    seq = SequenceMatcher(None, q_norm, c_norm).ratio()
    substring = 1.0 if (len(q_norm) >= 8 and (q_norm in c_norm or c_norm in q_norm)) else 0.0

    score = (
        W_CONTAINMENT * containment
        + W_COVERAGE * coverage
        + W_SEQUENCE * seq
        + W_SUBSTRING * substring
    )

    q_unit = norm_unit(unidad) if unidad else None
    c_unit = norm_unit(item.get("unidad")) if item.get("unidad") else None
    if q_unit and c_unit:
        score += UNIT_BONUS if q_unit == c_unit else -UNIT_PENALTY

    return round(max(0.0, min(1.0, score)), 4)


def buscar_candidatos(
    descripcion: Any,
    unidad: Any,
    catalogo_preparado: list[dict[str, Any]],
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Devuelve hasta `limit` candidatos ordenados por score descendente."""
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in catalogo_preparado:
        s = similitud(descripcion, unidad, item)
        if s > 0:
            scored.append((s, item))
    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("descripcion", ""))))
    return [{**_public(item), "score": s} for s, item in scored[: max(1, limit)]]


def mejor_coincidencia(
    descripcion: Any,
    unidad: Any,
    catalogo_preparado: list[dict[str, Any]],
    umbral: float = 0.50,
) -> tuple[dict[str, Any] | None, float]:
    """Devuelve (item_con_score, score) de la mejor coincidencia si >= umbral; si no (None, mejor_score)."""
    best_item: dict[str, Any] | None = None
    best_score = 0.0
    for item in catalogo_preparado:
        s = similitud(descripcion, unidad, item)
        if s > best_score:
            best_score, best_item = s, item
    if best_item is not None and best_score >= umbral:
        return {**_public(best_item), "score": round(best_score, 4)}, round(best_score, 4)
    return None, round(best_score, 4)
