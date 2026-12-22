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
        # Formato Presto/CYPE (plantillas de la empresa): cabecera "Resumen"
        "resumen",
    }:
        return "descripcion"
    if "capitulo" in n:
        return "capitulo"
    # Formato Presto/CYPE: "nat" indica si la fila es Capítulo o Partida
    # (algún histórico trae la cabecera escrita como "tan").
    if n in {"nat", "naturaleza", "tan"}:
        return "nat"
    if "precio" in n and "total" in n:
        return "total"
    if "precio" in n or n in {
        "pu", "p u", "precio ud", "precio u", "precio unidad", "precio unit",
        "precio unitario", "precio unitario eur", "precio unit eur", "precio unitario euros",
        # Presto/CYPE: PrPres = precio unitario, ImpPres = importe de la línea.
        "prpres",
    }:
        return "precio"
    if "importe" in n or n in {"total", "total linea", "total partida", "total euros", "imppres"}:
        return "total"
    if "cantidad" in n or "medicion" in n or n in {"cant", "cant.", "medidas", "canpres"}:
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

    # Algunos Excel Presto traen la columna "nat" con la cabecera mal escrita
    # (p. ej. "tan"); si falta, la localizamos por los valores Capítulo/Partida.
    if "nat" not in mapping:
        ancho = max((len(r) for r in rows[: header_idx + 1]), default=0)
        for col in range(ancho):
            vals = {norm_text(_cell(r, col)) for r in rows[header_idx + 1: header_idx + 60]}
            if "capitulo" in vals and "partida" in vals:
                mapping["nat"] = col
                break

    stats["encabezados"].append({"hoja": ws.title, "fila": header_idx + 1, "columnas": dict(mapping)})
    if "nat" in mapping:
        return _parse_sheet_presto(rows, header_idx, mapping, filename, stats)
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


def _resumen_desde_largo(texto: str, max_len: int = 140) -> str:
    """Si la partida no trae 'Resumen' (p. ej. Losa_caseta 1.01), usa la primera frase
    de la descripción larga como nombre de catálogo."""
    limpio = re.sub(r"\s+", " ", texto or "").strip()
    if not limpio:
        return ""
    primera = re.split(r"(?<=[.!?])\s+", limpio, maxsplit=1)[0].strip()
    if len(primera) > max_len:
        primera = primera[:max_len].rstrip()
    return primera


def _parse_sheet_presto(
    rows: list[tuple[Any, ...]],
    header_idx: int,
    mapping: dict[str, int],
    filename: str,
    stats: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Parser del formato de presupuestos Presto/CYPE usado por la empresa.

    Cabecera: Código | nat | Ud. | Resumen | CanPres | PrPres | ImpPres | TotPres
      - nat == 'Capítulo': la fila abre un capítulo (texto en 'Resumen').
      - nat == 'Partida' : fila de partida (código, unidad, resumen, cantidad,
        precio unitario y importe). El precio también se puede derivar de
        Importe / Cantidad si PrPres viene vacío o a 0.
      - La fila siguiente a la partida (sin nat) suele traer la descripción
        larga; se ignora para el nombre del catálogo pero sirve de respaldo si
        'Resumen' está vacío.
      - Las filas de subtotal de capítulo (E1/E2... y SUMA en TotPres), TOTAL
        PRESUPUESTO y los bloques de ESPECIFICACIONES/Excluido se descartan.
    """
    col_desc = mapping["descripcion"]
    col_nat = mapping["nat"]
    col_uni = mapping.get("unidad")
    col_cant = mapping.get("cantidad")
    col_precio = mapping.get("precio")
    col_total = mapping.get("total")

    crudas: list[dict[str, Any]] = []
    current_chapter: str | None = None
    current: dict[str, Any] | None = None
    empty_run = 0

    for row in rows[header_idx + 1:]:
        if all(c is None or str(c).strip() == "" for c in row):
            empty_run += 1
            if empty_run >= EMPTY_ROWS_STOP:
                break
            continue
        empty_run = 0

        nat = norm_text(_cell(row, col_nat))
        desc = _clean_desc(_cell(row, col_desc))
        desc_norm = norm_text(desc)
        a_txt = _clean_desc(_cell(row, 0))
        a_norm = norm_text(a_txt)

        # Fin del presupuesto: total y bloques legales de la plantilla.
        for tn in (a_norm, desc_norm):
            if (
                tn.startswith("total presupuesto")
                or tn.startswith("especificaciones")
                or tn.startswith("excluido en el presupuesto")
            ):
                current = None
                return _agregar_items_presto(crudas, stats, filename)

        if nat == "capitulo":
            current_chapter = desc[:120] if desc else current_chapter
            current = None
            continue

        if nat == "partida":
            price = parse_number(_cell(row, col_precio)) if col_precio is not None else None
            total_val = parse_number(_cell(row, col_total)) if col_total is not None else None
            qty_val = parse_number(_cell(row, col_cant)) if col_cant is not None else None
            if (price is None or price <= 0) and total_val and qty_val and qty_val > 0:
                price = total_val / qty_val
            unidad = norm_unit(_cell(row, col_uni)) if col_uni is not None else None
            current = {
                "codigo": _clean_desc(_cell(row, 0)),
                "descripcion": desc,
                "descripcion_larga": "",
                "unidad": unidad,
                "capitulo": current_chapter,
                "precio": price,
                "cantidad": qty_val,
            }
            crudas.append(current)
            continue

        # Filas de subtotal de capítulo: D='E1' (o C='E6') y/o importe en TotPres (H).
        unit_raw = _clean_desc(_cell(row, col_uni)) if col_uni is not None else ""
        h_raw = row[7] if len(row) > 7 else None
        if re.fullmatch(r"E\d+", desc.strip()) or re.fullmatch(r"E\d+", unit_raw.strip()) or h_raw not in (None, ""):
            current = None
            continue

        # Fila de descripción larga (o desglose de medición: D='Salón', CanPres=20.4).
        if current is not None and desc:
            numeric_present = any(
                _cell(row, c) not in (None, "")
                for c in (col_cant, col_precio, col_total)
                if c is not None
            )
            if not numeric_present and desc_norm and not _is_summary(desc_norm):
                if len(desc) > len(current["descripcion_larga"]):
                    current["descripcion_larga"] = desc

    return _agregar_items_presto(crudas, stats, filename)


def _agregar_items_presto(
    crudas: list[dict[str, Any]], stats: dict[str, Any], filename: str
) -> dict[str, dict[str, Any]]:
    agg: dict[str, dict[str, Any]] = {}
    for item in crudas:
        desc = (item.get("descripcion") or "").strip()
        if not desc:
            desc = _resumen_desde_largo(item.get("descripcion_larga") or "")
        price = item.get("precio")
        if not desc or price is None or price <= 0:
            stats["omitidas"] += 1
            continue
        desc_norm = norm_text(desc)
        if len(desc_norm) < 3 or _is_summary(desc_norm):
            stats["omitidas"] += 1
            continue
        unidad = item.get("unidad")
        capitulo = item.get("capitulo")
        key = f"{desc_norm}|{unidad or ''}"
        price_r = round(float(price), 4)
        if key in agg:
            cur = agg[key]
            cur["precio_unitario"] = price_r          # el último precio visto manda
            cur["precio_min"] = min(cur["precio_min"], price_r)
            cur["precio_max"] = max(cur["precio_max"], price_r)
            cur["apariciones"] += 1
            if not cur.get("capitulo") and capitulo:
                cur["capitulo"] = capitulo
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
