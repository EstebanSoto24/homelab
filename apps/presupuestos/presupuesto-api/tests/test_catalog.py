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


def test_parse_catalogo_formato_presto_egs():
    """Formato real de la empresa: Código | nat | Ud. | Resumen | CanPres | PrPres | ImpPres | TotPres."""
    rows = [
        [None] * 8,
        [None] * 8,
        [None] * 8,
        ["Código", "nat", "Ud.", "Resumen", "CanPres", "PrPres", "ImpPres", "TotPres"],
        ["E1", "Capítulo", "", "ACTUACIONES PREVIAS", None, None, None, None],
        ["1.01", "Partida", "m3", "DEMOLICIÓN", 3, 134, 402, None],
        [None, None, None, "Demolición sin aprovechamiento del material por medios manuales.", None, None, None, None],
        ["1.02", "Partida", "m2", None, 15, 26.54, 398.1, None],
        [None, None, None, "Vaciado de tierras para losa. Incluso limpieza y retirada.", None, None, None, None],
        ["1.03", "Partida", "Ud.", "VENTANA DE PVC", 5, 0.0, 0, None],
        [None, None, None, None, None, None, None, None],
        [None, None, None, "E1", None, None, None, 402],
        ["E2", "Capítulo", "", "REVESTIMIENTOS", None, None, None, None],
        ["2.01", "Partida", "m2", "ALICATADOS", 19.5, 29.34, 572.13, None],
        [None, None, None, "Colocación de alicatado con cemento cola.", None, None, None, None],
        [None, None, None, "E2", None, None, None, 572.13],
        [None, None, None, "TOTAL PRESUPUESTO.............................................................", None, None, 974.13, "(+IVA)"],
        [None] * 8,
        ["ESPECIFICACIONES\n\nEste presupuesto incluye todos los materiales..."] + [None] * 7,
        ["Excluido en el presupuesto\n\nPagos de licencias..."] + [None] * 7,
    ]
    items, stats = parse_catalogo_excel(_wb_bytes({"TOTAL CDS": rows}), "Cocina.xlsx")
    by_desc = {i["descripcion_norm"]: i for i in items}

    assert stats["encabezados"][0]["fila"] == 4
    assert stats["importadas"] == len(items) == 3
    assert stats["omitidas"] == 1  # ventana con precio 0
    assert "demolicion" in by_desc
    assert by_desc["demolicion"]["unidad"] == "m3"
    assert by_desc["demolicion"]["precio_unitario"] == 134.0
    assert by_desc["demolicion"]["capitulo"] == "ACTUACIONES PREVIAS"
    assert by_desc["demolicion"]["origen"] == "Cocina.xlsx"
    # Resumen vacío -> primera frase de la descripción larga
    assert by_desc["vaciado de tierras para losa"]["unidad"] == "m2"
    assert by_desc["vaciado de tierras para losa"]["precio_unitario"] == 26.54
    # Los textos largos y los bloques legales no se confunden con capítulos
    assert by_desc["alicatados"]["capitulo"] == "REVESTIMIENTOS"
    assert by_desc["alicatados"]["precio_unitario"] == 29.34
    assert all("especificaciones" not in k and "excluido" not in k for k in by_desc)


def test_parse_catalogo_presto_con_cabecera_tan():
    """Algunos históricos traen la columna 'nat' escrita como 'tan'."""
    rows = [
        ["Código", "tan", "Ud.", "Resumen", "CanPres", "PrPres", "ImpPres", "TotPres"],
        ["E1", "Capítulo", "", "MURO", None, None, None, None],
        ["1.01", "Partida", "m3", "DEMOLICION", 15, 98.54, 1478.1, None],
        [None, None, None, "Demolición de muro y correa existente.", None, None, None, None],
        [None, None, None, "E1", None, None, None, 1478.1],
        [None, None, None, "TOTAL PRESUPUESTO…", None, None, 1478.1, "(+IVA)"],
    ]
    items, stats = parse_catalogo_excel(_wb_bytes({"TOTAL CDS": rows}), "Muro.xlsx")
    assert len(items) == 1
    assert items[0]["descripcion_norm"] == "demolicion"
    assert items[0]["capitulo"] == "MURO"
    assert items[0]["precio_unitario"] == 98.54
    assert stats["omitidas"] == 0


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
