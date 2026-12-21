import sys
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.catalog import parse_catalogo_excel  # noqa: E402


def _wb_bytes(rows_by_sheet: dict[str, list[list]]) -> bytes:
    wb = Workbook()
    first = True
    for name, rows in rows_by_sheet.items():
        ws = wb.active if first else wb.create_sheet(name)
        ws.title = name
        first = False
        for r in rows:
            ws.append(r)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_catalogo_con_capitulos_y_formatos():
    rows = [
        ["PRESUPUESTO REFORMA BAÑO", None, None, None, None, None],
        ["Nº", "Descripción", "Ud.", "Cantidad", "Precio unitario", "Importe"],
        [None, "DEMOLICIONES", None, None, None, None],
        [1, "Demolición de alicatado existente en paredes", "m2", 12.5, "12,50 €", 156.25],
        [2, "Demolición de solado existente", "M²", 4, "9,80", 39.2],
        [None, "ALBAÑILERÍA", None, None, None, None],
        [3, "Tabique de pladur 10 cm con doble placa", "m2", 8, 28.4, 227.2],
        # Fila resumen: no debe importarse
        [None, "TOTAL CAPÍTULO", None, None, None, 422.65],
        # Misma partida repetida: se agrega (apariciones=2)
        [4, "Demolición de alicatado existente en paredes", "m2", 3, 14.0, 42.0],
        [None, None, None, None, None, None],
    ]
    items, stats = parse_catalogo_excel(_wb_bytes({"Presupuesto": rows}), "historico1.xlsx")
    by_desc = {i["descripcion_norm"]: i for i in items}

    assert stats["encabezados"][0]["fila"] == 2
    assert stats["importadas"] == len(items) == 3

    alic = by_desc["demolicion de alicatado existente en paredes"]
    assert alic["unidad"] == "m2"
    assert alic["capitulo"] == "DEMOLICIONES"
    assert alic["precio_unitario"] == 14.0       # último precio visto
    assert alic["precio_min"] == 12.5
    assert alic["precio_max"] == 14.0
    assert alic["apariciones"] == 2

    solado = by_desc["demolicion de solado existente"]
    assert solado["precio_unitario"] == 9.8
    assert solado["unidad"] == "m2"

    pladur = by_desc["tabique de pladur 10 cm con doble placa"]
    assert pladur["capitulo"] == "ALBAÑILERÍA"
    assert pladur["precio_unitario"] == 28.4


def test_parse_catalogo_precio_derivado_de_importe_y_cantidad():
    rows = [
        ["Concepto", "Unidad", "Medición", "Importe total"],
        ["Pintura plástica lisa en paredes", "m2", 100, 850.0],
        ["Rodapié de madera", "ml", 20, "120,00"],
    ]
    items, stats = parse_catalogo_excel(_wb_bytes({"Hoja1": rows}), "historico2.xlsx")
    precios = {i["descripcion_norm"]: i["precio_unitario"] for i in items}
    assert precios["pintura plastica lisa en paredes"] == 8.5
    assert precios["rodapie de madera"] == 6.0
    assert stats["importadas"] == 2


def test_parse_catalogo_sin_cabecera_no_falla():
    rows = [["Hola", "esto", "no es", "un presupuesto"], [1, 2, 3, 4]]
    items, stats = parse_catalogo_excel(_wb_bytes({"Hoja1": rows}), "raro.xlsx")
    assert items == []
    assert stats["importadas"] == 0
    assert stats["avisos"]


def test_parse_catalogo_archivo_corrupto():
    items, stats = parse_catalogo_excel(b"no soy un xlsx", "roto.xlsx")
    assert items == []
    assert stats["avisos"]
