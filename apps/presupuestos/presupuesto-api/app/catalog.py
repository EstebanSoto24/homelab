"""Lectura heurística de presupuestos históricos en Excel para construir el catálogo.

No existe un formato único de Excel entre empresas (ni siquiera entre presupuestos
de la misma empresa), así que este parser busca la fila de cabecera por palabras
clave (Descripción/Concepto/Partida, Unidad, Cantidad, Precio, Importe) y extrae
las filas con descripción + precio unitario. Las filas de texto sin números se
interpretan como títulos de capítulo y se asignan a las partidas siguientes hasta
el próximo capítulo.
"""
from __future__ import annotations

import re
from io import BytesIO
from typing import Any

from openpyxl import load_workbook

from .normalize import norm_text, norm_unit, parse_number

MAX_ROWS_PER_SHEET = 8000
EMPTY_ROWS_STOP = 20

_SUMMARY_WORDS = {
    "total", "subtotal", "total iva", "iva", "base imponible", "suma",
    "total presupuesto", "total oferta", "total general", "importe total",
    "total anterior", "total capitulo", "total partida", "total euros",
}


def _classify_header(cell: Any) -> str | None:
    n = norm_text(cell)
    if not n:
        return None
    # 'descripcion' primero: "unidad de obra" es una descripción, no una unidad.
    if "descrip" in n or n in {
        "concepto", "concepto partida", "partida", "trabajo", "unidad de obra",
        "unidad obra", "material", "materiales", "resumen partida", "descripcion partida",
    }:
        return "descripcion"
    if "capitulo" in n:
        return "capitulo"
    if "precio" in n and "total" in n:
        return "total"
    if "precio" in n or n in {
        "pu", "p u", "precio ud", "precio u", "precio unidad", "precio unit",
        "precio unitario", "precio unitario eur", "precio unit eur", "precio unitario euros",
    }:
        return "precio"
    if "importe" in n or n in {"total", "total linea", "total partida", "total euros"}:
        return "total"
    if "cantidad" in n or "medicion" in n or n in {"cant", "cant.", "medidas"}:
        return "cantidad"
    if n in {"unidad", "unidades", "ud", "uds", "u", "unidades medida"} or n.startswith("unidad "):
        return "unidad"
    return None


def _detect_header(rows: list[tuple[Any, ...]]) -> tuple[int | None, dict[str, int]]:
    for idx, row in enumerate(rows[:80]):
        mapping: dict[str, int] = {}
        for col, cell in enumerate(row):
            field = _classify_header(cell)
            if field and field not in mapping:
                mapping[field] = col
        if "descripcion" in mapping and ("precio" in mapping or ("total" in mapping and "cantidad" in mapping)):
            return idx, mapping
    return None, {}


def _cell(row: tuple[Any, ...], col: int | None) -> Any:
    if col is None or col >= len(row):
        return None
    return row[col]


def _clean_desc(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _is_summary(desc_norm: str) -> bool:
    return desc_norm in _SUMMARY_WORDS or desc_norm.startswith("total ") or desc_norm.startswith("subtotal")


def _parse_sheet(ws: Any, filename: str, stats: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows: list[tuple[Any, ...]] = []
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i >= MAX_ROWS_PER_SHEET:
            stats["avisos"].append(f"Hoja '{ws.title}': truncada a {MAX_ROWS_PER_SHEET} filas.")
            break
        rows.append(row)

    header_idx, mapping = _detect_header(rows)
    if header_idx is None:
        if any(any(c is not None and str(c).strip() for c in r) for r in rows[:20]):
            stats["avisos"].append(f"Hoja '{ws.title}': no se encontró una cabecera con Descripción + Precio/Importe.")
        return {}

    stats["encabezados"].append({"hoja": ws.title, "fila": header_idx + 1, "columnas": dict(mapping)})
    col_desc = mapping["descripcion"]
    col_cap = mapping.get("capitulo")
    col_uni = mapping.get("unidad")
    col_cant = mapping.get("cantidad")
    col_precio = mapping.get("precio")
    col_total = mapping.get("total")

    agg: dict[str, dict[str, Any]] = {}
    current_chapter: str | None = None
    empty_run = 0

    for row in rows[header_idx + 1:]:
        if all(c is None or str(c).strip() == "" for c in row):
            empty_run += 1
            if empty_run >= EMPTY_ROWS_STOP:
                break
            continue
        empty_run = 0

        desc = _clean_desc(_cell(row, col_desc))
        if not desc:
            continue
        desc_norm = norm_text(desc)
        if len(desc_norm) < 3 or _is_summary(desc_norm):
            continue

        precio_raw = _cell(row, col_precio)
        total_raw = _cell(row, col_total)
        cant_raw = _cell(row, col_cant)

        price = parse_number(precio_raw) if precio_raw is not None else None
        total_val = parse_number(total_raw) if total_raw is not None else None
        qty_val = parse_number(cant_raw) if cant_raw is not None else None
        # Si no hay precio unitario pero sí importe y cantidad, lo derivamos.
        if (price is None or price <= 0) and total_val and qty_val and qty_val > 0:
            price = total_val / qty_val

        capitulo_fila = _cell(row, col_cap)
        capitulo_fila = _clean_desc(capitulo_fila) if capitulo_fila not in (None, "") else None

        if price is None or price <= 0:
            # Fila sin precio: si no tiene ningún número, la tratamos como título de capítulo.
            has_numbers = any(v is not None for v in (parse_number(precio_raw), total_val, qty_val))
            if not has_numbers and col_cap is None:
                current_chapter = desc[:120]
            else:
                stats["omitidas"] += 1
            continue

        unidad = norm_unit(_cell(row, col_uni)) if col_uni is not None else None
        capitulo = capitulo_fila or current_chapter
        key = f"{desc_norm}|{unidad or ''}"
        price_r = round(float(price), 4)

        if key in agg:
            item = agg[key]
            item["precio_unitario"] = price_r          # el último precio visto manda
            item["precio_min"] = min(item["precio_min"], price_r)
            item["precio_max"] = max(item["precio_max"], price_r)
            item["apariciones"] += 1
            if not item.get("capitulo") and capitulo:
                item["capitulo"] = capitulo
        else:
            agg[key] = {
                "descripcion": desc,
                "descripcion_norm": desc_norm,
                "unidad": unidad,
                "capitulo": capitulo,
                "precio_unitario": price_r,
                "precio_min": price_r,
                "precio_max": price_r,
                "apariciones": 1,
                "origen": filename,
            }
    return agg


def parse_catalogo_excel(content: bytes, filename: str = "catalogo.xlsx") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extrae partidas con precio unitario de un Excel de presupuesto histórico.

    Devuelve (items_agregados, estadisticas). No toca base de datos ni disco.
    """
    stats: dict[str, Any] = {
        "archivo": filename,
        "hojas": [],
        "encabezados": [],
        "importadas": 0,
        "omitidas": 0,
        "avisos": [],
    }
    try:
        wb = load_workbook(BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:
        stats["avisos"].append(f"No se pudo abrir el Excel: {type(exc).__name__}: {exc}")
        return [], stats

    aggregated: dict[str, dict[str, Any]] = {}
    try:
        for ws in wb.worksheets:
            stats["hojas"].append(ws.title)
            sheet_items = _parse_sheet(ws, filename, stats)
            for key, item in sheet_items.items():
                if key in aggregated:
                    cur = aggregated[key]
                    cur["precio_unitario"] = item["precio_unitario"]
                    cur["precio_min"] = min(cur["precio_min"], item["precio_min"])
                    cur["precio_max"] = max(cur["precio_max"], item["precio_max"])
                    cur["apariciones"] += item["apariciones"]
                    if not cur.get("capitulo") and item.get("capitulo"):
                        cur["capitulo"] = item["capitulo"]
                else:
                    aggregated[key] = item
    finally:
        wb.close()

    items = list(aggregated.values())
    stats["importadas"] = len(items)
    return items, stats
