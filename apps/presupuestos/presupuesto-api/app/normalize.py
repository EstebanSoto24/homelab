"""Utilidades puras de normalización: texto, unidades y números en formato español."""
from __future__ import annotations

import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

# ---------------------------------------------------------------------------
# Texto
# ---------------------------------------------------------------------------
_WS_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def norm_text(value: Any) -> str:
    """minúsculas, sin acentos, solo [a-z0-9] separados por un espacio."""
    if value is None:
        return ""
    s = strip_accents(str(value)).lower()
    s = s.replace("ª", "a").replace("º", "o").replace("€", " ")
    s = _NON_ALNUM_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


# ---------------------------------------------------------------------------
# Unidades
# ---------------------------------------------------------------------------
_UNIT_ALIASES: dict[str, str] = {
    # superficie
    "m2": "m2", "m 2": "m2", "m^2": "m2", "mt2": "m2", "mts2": "m2",
    "metro cuadrado": "m2", "metros cuadrados": "m2", "metro2": "m2", "metros2": "m2",
    # volumen
    "m3": "m3", "m 3": "m3", "m^3": "m3", "mt3": "m3", "mts3": "m3",
    "metro cubico": "m3", "metros cubicos": "m3", "metro3": "m3", "metros3": "m3",
    # lineal
    "ml": "ml", "m l": "ml", "m lineal": "ml", "m lineales": "ml",
    "metro lineal": "ml", "metros lineales": "ml", "m lineales": "ml",
    # unidad
    "ud": "ud", "uds": "ud", "u": "ud", "un": "ud", "unid": "ud",
    "unidad": "ud", "unidades": "ud", "pza": "ud", "pzas": "ud",
    "pieza": "ud", "piezas": "ud", "ud.": "ud",
    # peso / tiempo / otros
    "kg": "kg", "kilo": "kg", "kilos": "kg", "kilogramo": "kg", "kilogramos": "kg",
    "h": "h", "hora": "h", "horas": "h",
    "l": "l", "lt": "l", "lts": "l", "litro": "l", "litros": "l",
    "global": "global", "gl": "global", "pa": "global", "partida alzada": "global",
    "punto": "punto", "puntos": "punto", "pto": "punto", "ptos": "punto",
    "mes": "mes", "meses": "mes", "dia": "dia", "dias": "dia",
}


def norm_unit(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().lower().rstrip(".")
    if not raw:
        return None
    if raw in _UNIT_ALIASES:
        return _UNIT_ALIASES[raw]
    n = norm_text(raw)
    if not n:
        return None
    return _UNIT_ALIASES.get(n, n)


# ---------------------------------------------------------------------------
# Números (acepta "1.234,56 €", "12,5 m2", "1,234.56", etc.)
# ---------------------------------------------------------------------------
_NUM_RE = re.compile(r"[-+]?\d[\d.,']*")


def parse_number(value: Any) -> float | None:
    """Convierte un valor a float. Devuelve None si no es un número válido."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            f = float(value)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    s = str(value).strip()
    if not s:
        return None
    s = s.replace("\u00a0", " ").replace(" ", "").replace("€", "").replace("eur", "").replace("EUR", "")
    negative = s.startswith("(") and s.endswith(")")
    if negative:
        s = s[1:-1]
    m = _NUM_RE.search(s)
    if not m:
        return None
    num = m.group(0).replace("'", "")
    # Quitar signos repetidos raros
    sign = ""
    if num[0] in "+-":
        sign, num = num[0], num[1:]
    if "," in num and "." in num:
        if num.rfind(",") > num.rfind("."):
            # 1.234,56 -> español
            num = num.replace(".", "").replace(",", ".")
        else:
            # 1,234.56 -> inglés
            num = num.replace(",", "")
    elif "," in num:
        # 12,5 / 1.234,56 ya cubierto; varias comas -> miles
        if num.count(",") > 1:
            num = num.replace(",", "")
        else:
            num = num.replace(",", ".")
    elif num.count(".") > 1:
        num = num.replace(".", "")
    else:
        # Un único punto: si es 1.234 (3 decimales exactos) se interpreta como miles
        if re.fullmatch(r"\d{1,3}\.\d{3}", num):
            num = num.replace(".", "")
    try:
        f = float(sign + num)
    except ValueError:
        return None
    if negative:
        f = -f
    return f if math.isfinite(f) else None


def money(value: Any) -> Decimal:
    """Redondea a 2 decimales (ROUND_HALF_UP) usando Decimal."""
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        d = Decimal("0")
    return d.quantize(Decimal("0.01"), rounding="ROUND_HALF_UP")


def format_eur(value: Any) -> str:
    """1234.5 -> '1.234,50 €' (formato español)."""
    try:
        amount = money(value)
    except Exception:
        amount = Decimal("0")
    formatted = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{formatted} €"
