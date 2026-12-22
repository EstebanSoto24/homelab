import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.calc import calcular_presupuesto  # noqa: E402
from app.excel_builder import construir_excel  # noqa: E402
from app.schemas import GenerarPresupuestoRequest  # noqa: E402

CATALOGO = [
    {"id": 1, "descripcion": "Demolición de alicatado existente en paredes", "unidad": "m2", "precio_unitario": 12.5, "capitulo": "Demoliciones"},
    {"id": 2, "descripcion": "Solado de gres porcelánico 60x60 cm", "unidad": "m2", "precio_unitario": 34.0, "capitulo": "Solados"},
    {"id": 3, "descripcion": "Tabique de pladur 10 cm con doble placa", "unidad": "m2", "precio_unitario": 28.4, "capitulo": "Albañilería"},
    {"id": 4, "descripcion": "Pintura plástica lisa en paredes y techos", "unidad": "m2", "precio_unitario": 8.5, "capitulo": "Pintura"},
    {"id": 5, "descripcion": "Punto de luz empotrado con cableado y mecanismo", "unidad": "ud", "precio_unitario": 42.0, "capitulo": "Electricidad"},
]

EXTRAIDO = {
    "cliente": {"nombre": "María López", "telefono": "600 111 222", "direccion_obra": "C/ Mayor 5, 2ºB", "poblacion": "Valencia"},
    "tipo_obra": "reforma",
    "descripcion_obra": "Reforma integral de baño y cambio de suelo del pasillo",
    "ubicacion": "Valencia",
    "estancias": ["baño", "pasillo"],
    "partidas": [
        {"descripcion": "Demolición de alicatado existente", "capitulo": "Demoliciones", "unidad": "m2", "cantidad": 20, "medicion": "paredes 2,5 x 2,4", "calidad_material": None, "notas": None, "quien_lo_pide": "empresario", "confianza": 0.9},
        {"descripcion": "Solado de gres porcelánico", "capitulo": "Solados", "unidad": "m2", "cantidad": "10,5", "medicion": "3 x 3,5", "calidad_material": "60x60 antideslizante", "notas": None, "quien_lo_pide": "cliente", "confianza": 0.85},
        {"descripcion": "Pintura plástica lisa en paredes", "capitulo": "Pintura", "unidad": "m2", "cantidad": 40, "medicion": None, "calidad_material": "blanco mate", "notas": None, "quien_lo_pide": "cliente", "confianza": 0.4},
        {"descripcion": "Instalación de aerotermia con fancoils", "capitulo": "Climatización", "unidad": "ud", "cantidad": 1, "medicion": None, "calidad_material": None, "notas": None, "quien_lo_pide": "cliente", "confianza": 0.9},
        {"descripcion": "Tabique de pladur 10 cm", "capitulo": "Albañilería", "unidad": "m2", "cantidad": None, "medicion": "sin medir", "calidad_material": None, "notas": None, "quien_lo_pide": "dudoso", "confianza": 0.9},
        {"descripcion": "Punto de luz empotrado", "capitulo": "Electricidad", "unidad": "m2", "cantidad": 3, "medicion": None, "calidad_material": None, "notas": None, "quien_lo_pide": "empresario", "confianza": 0.9},
    ],
    "condiciones": ["El cliente retira muebles antes del inicio", "Acceso por ascensor de 8:00 a 15:00"],
    "plazo_estimado": "3 semanas",
    "dudas": ["¿Se cambia la bañera por plato de ducha?", "¿Se incluye la mampara?"],
    "avisos": ["La medida del pasillo no queda clara en la conversación."],
    "resumen": "El cliente quiere reformar el baño y cambiar el suelo del pasillo.",
}

OPCIONES = {
    "iva_pct": 21.0,
    "gastos_generales_pct": 13.0,
    "beneficio_pct": 6.0,
    "match_threshold": 0.50,
    "empresa": {"nombre": "Construcciones Ejemplo S.L.", "cif": "B12345678", "direccion": "C/ Obra 1", "telefono": "960 000 000", "email": "info@ejemplo.es", "web": "ejemplo.es"},
    "notas": "Precio sujeto a medición en obra.",
}

FECHA = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def _calcular():
    return calcular_presupuesto(
        EXTRAIDO, CATALOGO, OPCIONES,
        presupuesto_id="PRES-20261221-ABC123", fecha=FECHA,
        meta={"modelo": "deepseek/deepseek-v4.1-flash-1214", "coste_openrouter_usd": 0.0123, "transcripcion_job_id": "job123"},
    )


def test_schema_tolerante():
    req = GenerarPresupuestoRequest(
        presupuesto={**EXTRAIDO, "partidas": [{**EXTRAIDO["partidas"][1], "confianza": 85}]},
        opciones={"iva_pct": "21", "gastos_generales_pct": "13,5"},
        meta={"coste_openrouter_usd": 0.01},
    )
    assert req.presupuesto.partidas[0].cantidad == 10.5
    assert req.presupuesto.partidas[0].confianza == 0.85
    assert req.opciones.iva_pct == 21.0
    assert req.opciones.gastos_generales_pct == 13.5


def test_calculo_totales_y_estados():
    res = _calcular()
    lineas = {l["numero"]: l for l in res["lineas"]}

    # 1: alicatado 20 m2 x 12,5 = 250 -> calculada
    assert lineas[1]["estado"] == "calculada"
    assert lineas[1]["importe"] == 250.0
    # 2: solado 10,5 x 34 = 357 -> calculada (cantidad string "10,5")
    assert lineas[2]["estado"] == "calculada"
    assert lineas[2]["importe"] == 357.0
    # 3: pintura calculada pero con confianza baja -> requiere revisión (entra en total provisional)
    assert lineas[3]["estado"] == "calculada"
    assert lineas[3]["importe"] == 340.0
    assert lineas[3]["requiere_revision"] is True
    assert any("Confianza baja" in m for m in lineas[3]["motivos"])
    # 4: aerotermia sin catálogo -> sin_precio, fuera del total
    assert lineas[4]["estado"] == "sin_precio"
    assert lineas[4]["importe"] is None
    # 5: pladur sin cantidad -> sin_cantidad
    assert lineas[5]["estado"] == "sin_cantidad"
    assert lineas[5]["precio_unitario"] == 28.4
    # 6: punto de luz con unidad m2 frente a ud en catálogo -> revisar_unidad
    assert lineas[6]["estado"] == "revisar_unidad"

    resumen = res["resumen"]
    subtotal = 250.0 + 357.0 + 340.0
    gg = round(subtotal * 0.13, 2)
    benef = round((subtotal + gg) * 0.06, 2)
    base = round(subtotal + gg + benef, 2)
    iva = round(base * 0.21, 2)
    total = round(base + iva, 2)
    assert resumen["subtotal"] == subtotal
    assert resumen["gastos_generales"] == gg
    assert resumen["beneficio"] == benef
    assert resumen["base_imponible"] == base
    assert resumen["iva"] == iva
    assert resumen["total"] == total
    assert resumen["partidas_total"] == 6
    assert resumen["partidas_calculadas"] == 3
    assert resumen["partidas_pendientes"] == 3
    # pendientes: 3 (revisión), 4, 5, 6
    assert res["lineas_pendientes"] == [3, 4, 5, 6]
    # capítulos en orden de aparición
    assert [c["nombre"] for c in res["capitulos"]] == ["Demoliciones", "Solados", "Pintura", "Climatización", "Albañilería", "Electricidad"]


def test_excel_generado(tmp_path):
    res = _calcular()
    out = tmp_path / "presupuesto.xlsx"
    construir_excel(res, out)
    assert out.is_file() and out.stat().st_size > 5000

    wb = load_workbook(out, data_only=False)
    assert wb.sheetnames == ["TOTAL CDS", "Pendiente de revisar", "Datos extraídos"]
    ws = wb["TOTAL CDS"]

    values = [c.value for row in ws.iter_rows() for c in row if c.value is not None]
    flat = "\n".join(str(v) for v in values)
    assert "Presupuesto N.º: PRES-20261221-ABC123" in flat
    assert "21/12/2026" in flat
    assert "María López" in flat
    assert "Construcciones Ejemplo S.L." in flat
    assert "DEMOLICIONES" in flat
    assert "TOTAL PRESUPUESTO" in flat

    # Cabecera de la plantilla de la empresa y logo incrustado
    assert "CIF/NIF: B12345678" in str(ws["A2"].value)
    assert "REFORMA INTEGRAL" in str(ws["D5"].value)  # título de la obra en D5
    from zipfile import ZipFile

    with ZipFile(out) as zf:
        assert any(n.startswith("xl/media/") for n in zf.namelist())

    # Fórmulas de partida, subtotales por capítulo y total
    formulas = [str(c.value) for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert any(f.startswith("=ROUND(E") and "*F" in f for f in formulas)
    assert any("SUM(G" in f for f in formulas)
    total_cell = next(c for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("TOTAL PRESUPUESTO"))
    total_formula = ws.cell(row=total_cell.row, column=7).value
    assert isinstance(total_formula, str) and total_formula.startswith("=ROUND(")
    assert ws.cell(row=total_cell.row, column=8).value == "(+IVA)"

    # Solo las partidas calculadas van a la hoja de la empresa; las pendientes van a su hoja
    assert "Instalación de aerotermia" not in flat
    assert "No están incluidas" in flat or "NO están incluidas" in flat

    ws_pend = wb["Pendiente de revisar"]
    pend_txt = "\n".join(str(c.value) for row in ws_pend.iter_rows() for c in row if c.value is not None)
    assert "Instalación de aerotermia" in pend_txt
    assert "DUDAS PARA EL CLIENTE" in pend_txt
    assert "¿Se cambia la bañera por plato de ducha?" in pend_txt

    # JSON serializable (lo que devuelve la API)
    json.dumps(res, ensure_ascii=False)


def test_presupuesto_vacio_no_falla(tmp_path):
    res = calcular_presupuesto(
        {"cliente": {}, "partidas": [], "dudas": ["Sin datos"], "avisos": []},
        [], {}, presupuesto_id="PRES-20261221-000000", fecha=FECHA,
    )
    assert res["resumen"]["total"] == 0.0
    out = tmp_path / "vacio.xlsx"
    construir_excel(res, out)
    assert out.is_file()
    wb = load_workbook(out)
    assert wb.sheetnames[0] == "TOTAL CDS"
    ws = wb["TOTAL CDS"]
    flat = "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
    assert "No hay partidas con precio en catálogo" in flat


def test_excel_fallback_interno_sin_plantilla(tmp_path, monkeypatch):
    import app.excel_builder as eb

    monkeypatch.setattr(eb, "_ruta_recurso", lambda nombre: None)
    res = _calcular()
    out = tmp_path / "respaldo.xlsx"
    eb.construir_excel(res, out)
    wb = load_workbook(out)
    assert wb.sheetnames == ["Presupuesto", "Pendiente de revisar", "Datos extraídos"]
