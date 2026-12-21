"""Generación del Excel del presupuesto con openpyxl.

Hojas:
  1. "Presupuesto"          -> documento para el cliente (capítulos, partidas, totales con fórmulas)
  2. "Pendiente de revisar" -> partidas sin precio/cantidad/unidad, avisos de confianza, dudas y avisos IA
  3. "Datos extraídos"      -> trazabilidad: datos de la extracción IA y metadatos (modelo, coste, job STT)

El Excel se genera siempre desde cero con el diseño corporativo configurable por
variables de entorno (EMPRESA_NOMBRE, EMPRESA_CIF, ...). Para usar una plantilla
propia de la empresa en el futuro, se sustituye únicamente este módulo.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ---------------------------------------------------------------------------
# Paleta y estilos
# ---------------------------------------------------------------------------
AZUL = "1F3864"
AZUL_MEDIO = "2F5597"
AZUL_CLARO = "D9E2F3"
AZUL_MUY_CLARO = "EEF3FA"
GRIS = "F2F2F2"
GRIS_OSC = "808080"
AMARILLO = "FFF2CC"
NARANJA = "FCE4D6"
BLANCO = "FFFFFF"

_THIN = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_BORDER_BOTTOM = Border(bottom=Side(style="medium", color=AZUL))

FONT_BASE = Font(name="Calibri", size=10, color="262626")
FONT_SMALL = Font(name="Calibri", size=9, color="595959")
FONT_BOLD = Font(name="Calibri", size=10, bold=True, color="262626")
FONT_TITLE = Font(name="Calibri", size=16, bold=True, color=AZUL)
FONT_SUBTITLE = Font(name="Calibri", size=12, bold=True, color=AZUL)
FONT_SECTION = Font(name="Calibri", size=10, bold=True, color=BLANCO)
FONT_CHAPTER = Font(name="Calibri", size=10, bold=True, color=AZUL)
FONT_TOTAL = Font(name="Calibri", size=11, bold=True, color=AZUL)
FONT_LINK = Font(name="Calibri", size=9, color=AZUL_MEDIO)

FILL_HEADER = PatternFill("solid", fgColor=AZUL)
FILL_SECTION = PatternFill("solid", fgColor=AZUL_MEDIO)
FILL_CHAPTER = PatternFill("solid", fgColor=AZUL_CLARO)
FILL_SOFT = PatternFill("solid", fgColor=AZUL_MUY_CLARO)
FILL_TOTAL = PatternFill("solid", fgColor=AZUL_CLARO)
FILL_WARN = PatternFill("solid", fgColor=AMARILLO)
FILL_PENDING = PatternFill("solid", fgColor=NARANJA)
FILL_GREY = PatternFill("solid", fgColor=GRIS)

EUR_FMT = '#,##0.00" €"'
QTY_FMT = '#,##0.00'
PCT_FMT = '0.00"%"'

ALIGN_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
ALIGN_LEFT_TOP = Alignment(horizontal="left", vertical="top", wrap_text=True)
ALIGN_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
ALIGN_RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=True)

_ESTADOS_TEXTO = {
    "calculada": "Calculada (provisional, revisar)",
    "sin_precio": "Sin precio en catálogo",
    "sin_cantidad": "Falta cantidad / medición",
    "revisar_unidad": "Unidad incompatible",
}


# ---------------------------------------------------------------------------
# Helpers de escritura
# ---------------------------------------------------------------------------
def _cell(ws, row: int, col: int, value: Any = None, *, font=None, fill=None, align=None,
          border=None, number_format: str | None = None):
    c = ws.cell(row=row, column=col)
    c.value = value
    if font is not None:
        c.font = font
    if fill is not None:
        c.fill = fill
    if align is not None:
        c.alignment = align
    if border is not None:
        c.border = border
    if number_format is not None:
        c.number_format = number_format
    return c


def _merge(ws, row1: int, col1: int, row2: int, col2: int, value: Any = None, *, font=None,
           fill=None, align=None, border=None, number_format: str | None = None):
    ws.merge_cells(start_row=row1, start_column=col1, end_row=row2, end_column=col2)
    c = _cell(ws, row1, col1, value, font=font, fill=fill, align=align, border=border, number_format=number_format)
    # Aplicar relleno/borde al resto de celdas combinadas para que se pinte toda la banda
    if fill is not None or border is not None:
        for r in range(row1, row2 + 1):
            for col in range(col1, col2 + 1):
                target = ws.cell(row=r, column=col)
                if fill is not None:
                    target.fill = fill
                if border is not None:
                    target.border = border
    return c


def _section(ws, row: int, ncols: int, title: str) -> None:
    _merge(ws, row, 1, row, ncols, title, font=FONT_SECTION, fill=FILL_SECTION, align=ALIGN_LEFT)


def _empty(value: Any, fallback: str = "—") -> str:
    if value is None:
        return fallback
    s = str(value).strip()
    return s if s else fallback


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _empresa_datos(resultado: dict[str, Any]) -> dict[str, str]:
    e = (resultado.get("opciones") or {}).get("empresa") or {}
    return {
        "nombre": str(e.get("nombre") or "Empresa de Construcciones"),
        "cif": str(e.get("cif") or ""),
        "direccion": str(e.get("direccion") or ""),
        "telefono": str(e.get("telefono") or ""),
        "email": str(e.get("email") or ""),
        "web": str(e.get("web") or ""),
    }


# ---------------------------------------------------------------------------
# Hoja 1: Presupuesto
# ---------------------------------------------------------------------------
def _hoja_presupuesto(ws, resultado: dict[str, Any]) -> None:
    ws.sheet_view.showGridLines = False
    widths = {"A": 6, "B": 62, "C": 10, "D": 12, "E": 16, "F": 17}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w

    empresa = _empresa_datos(resultado)
    cliente = resultado.get("cliente") or {}
    resumen = resultado.get("resumen") or {}
    lineas = resultado.get("lineas") or []
    lineas_por_num = {l["numero"]: l for l in lineas}
    opciones = resultado.get("opciones") or {}

    # --- Cabecera corporativa ---
    _merge(ws, 1, 1, 1, 6, empresa["nombre"], font=FONT_TITLE, align=ALIGN_LEFT)
    ws.row_dimensions[1].height = 24
    contacto = "  ·  ".join(
        p for p in (
            f"CIF: {empresa['cif']}" if empresa["cif"] else "",
            empresa["direccion"],
            f"Tel.: {empresa['telefono']}" if empresa["telefono"] else "",
            empresa["email"],
            empresa["web"],
        ) if p
    )
    _merge(ws, 2, 1, 2, 6, contacto, font=FONT_SMALL, align=ALIGN_LEFT)
    _merge(ws, 3, 1, 3, 6, None, border=None).border = _BORDER_BOTTOM
    ws.row_dimensions[3].height = 6

    # --- Título / número / fecha ---
    _merge(ws, 4, 1, 4, 3, f"PRESUPUESTO Nº {resultado.get('presupuesto_id', '')}", font=FONT_SUBTITLE, align=ALIGN_LEFT)
    _merge(ws, 4, 4, 4, 6, f"Fecha: {resultado.get('fecha_corta', '')}", font=FONT_BOLD, align=ALIGN_RIGHT)
    ws.row_dimensions[4].height = 20

    # --- Datos del cliente y la obra ---
    row = 6
    _section(ws, row, 6, "DATOS DEL CLIENTE Y DE LA OBRA")
    row += 1
    datos = [
        ("Cliente", _empty(cliente.get("nombre"))),
        ("Teléfono", _empty(cliente.get("telefono"))),
        ("Dirección de la obra", _empty(cliente.get("direccion_obra"))),
        ("Población / ubicación", _empty(cliente.get("poblacion") or resultado.get("ubicacion"))),
        ("Tipo de obra", _empty(resultado.get("tipo_obra"))),
        ("Descripción de la obra", _empty(resultado.get("descripcion_obra") or resultado.get("resumen_ia"))),
        ("Estancias", _empty(", ".join(resultado.get("estancias") or []))),
    ]
    for label, value in datos:
        _merge(ws, row, 1, row, 2, label, font=FONT_BOLD, fill=FILL_SOFT, align=ALIGN_LEFT, border=_BORDER)
        _merge(ws, row, 3, row, 6, value, font=FONT_BASE, align=ALIGN_LEFT, border=_BORDER)
        # Altura aproximada para textos largos (col C:F ~ 105 caracteres por línea)
        lines = max(1, math.ceil(len(value) / 105))
        ws.row_dimensions[row].height = max(17, 14 * lines + 4)
        row += 1

    row += 1

    # --- Cabecera de la tabla ---
    headers = ["Nº", "Descripción", "Unidad", "Cantidad", "Precio unit.", "Importe"]
    header_row = row
    for i, h in enumerate(headers, start=1):
        _cell(ws, header_row, i, h, font=Font(name="Calibri", size=10, bold=True, color=BLANCO),
              fill=FILL_HEADER, align=ALIGN_CENTER, border=_BORDER)
    ws.row_dimensions[header_row].height = 22
    row += 1

    item_rows: list[int] = []
    hay_provisionales = False

    for capitulo in resultado.get("capitulos") or []:
        _merge(ws, row, 1, row, 6, str(capitulo.get("nombre") or "Sin capítulo").upper(),
               font=FONT_CHAPTER, fill=FILL_CHAPTER, align=ALIGN_LEFT, border=_BORDER)
        ws.row_dimensions[row].height = 18
        row += 1
        for numero in capitulo.get("lineas") or []:
            linea = lineas_por_num.get(numero)
            if linea is None:
                continue
            descripcion = str(linea.get("descripcion") or "")
            detalles = []
            if linea.get("calidad_material"):
                detalles.append(f"Calidad: {linea['calidad_material']}")
            if linea.get("notas"):
                detalles.append(f"Nota: {linea['notas']}")
            if detalles:
                descripcion = descripcion + "\n" + "\n".join(detalles)
            if linea.get("requiere_revision") and linea.get("estado") == "calculada":
                hay_provisionales = True

            cantidad = _num(linea.get("cantidad"))
            precio = _num(linea.get("precio_unitario"))
            _cell(ws, row, 1, numero, font=FONT_BASE, align=ALIGN_CENTER, border=_BORDER)
            _cell(ws, row, 2, descripcion, font=FONT_BASE,
                  fill=FILL_WARN if linea.get("requiere_revision") else None,
                  align=ALIGN_LEFT_TOP, border=_BORDER)
            _cell(ws, row, 3, linea.get("unidad") or "—", font=FONT_BASE, align=ALIGN_CENTER, border=_BORDER)
            _cell(ws, row, 4, cantidad if cantidad is not None else "—", font=FONT_BASE, align=ALIGN_RIGHT,
                  border=_BORDER, number_format=QTY_FMT if cantidad is not None else None)
            _cell(ws, row, 5, precio if precio is not None else "—", font=FONT_BASE, align=ALIGN_RIGHT,
                  border=_BORDER, number_format=EUR_FMT if precio is not None else None)
            if linea.get("estado") == "calculada" and cantidad is not None and precio is not None:
                formula = f'=IF(OR(D{row}="",E{row}=""),"",ROUND(D{row}*E{row},2))'
                _cell(ws, row, 6, formula, font=FONT_BASE, align=ALIGN_RIGHT, border=_BORDER, number_format=EUR_FMT)
                item_rows.append(row)   # solo las líneas calculadas entran en la fórmula del subtotal
            else:
                _cell(ws, row, 6, "—", font=FONT_BASE, align=ALIGN_CENTER, border=_BORDER)
            lines = max(1, math.ceil(len(descripcion) / 78))
            ws.row_dimensions[row].height = max(17, 13.5 * lines + 4)
            row += 1

    if not lineas:
        _merge(ws, row, 1, row, 6,
               "No se han detectado partidas en la conversación. Revisa la hoja «Pendiente de revisar» y las dudas.",
               font=Font(name="Calibri", size=10, italic=True, color=GRIS_OSC), align=ALIGN_LEFT, border=_BORDER)
        row += 1

    if hay_provisionales:
        _merge(ws, row, 1, row, 6,
               "Las filas sombreadas en amarillo están incluidas en el total de forma provisional y requieren revisión "
               "(confianza baja o rol dudoso). Ver hoja «Pendiente de revisar».",
               font=FONT_SMALL, align=ALIGN_LEFT)
        ws.row_dimensions[row].height = 14
        row += 1

    row += 1

    # --- Totales con fórmulas ---
    subtotal_formula = (
        "=ROUND(SUM(" + ",".join(f"F{r}" for r in item_rows) + "),2)" if item_rows else 0
    )
    gg_pct = float(opciones.get("gastos_generales_pct", resumen.get("gastos_generales_pct", 0.0)) or 0.0)
    benef_pct = float(opciones.get("beneficio_pct", resumen.get("beneficio_pct", 0.0)) or 0.0)
    iva_pct = float(opciones.get("iva_pct", resumen.get("iva_pct", 21.0)) or 0.0)

    def _total_row(label: str, value: Any, *, bold: bool = False, fill=None, font=None) -> int:
        nonlocal row
        f = font or (FONT_TOTAL if bold else FONT_BASE)
        _merge(ws, row, 1, row, 5, label, font=f, fill=fill, align=ALIGN_RIGHT, border=_BORDER)
        _cell(ws, row, 6, value, font=f, fill=fill, align=ALIGN_RIGHT, border=_BORDER, number_format=EUR_FMT)
        ws.row_dimensions[row].height = 18
        r = row
        row += 1
        return r

    r_sub = _total_row("Subtotal", subtotal_formula)
    sumandos = [f"F{r_sub}"]
    if gg_pct > 0:
        r_gg = _total_row(f"Gastos generales ({gg_pct:g} %)",
                          f"=ROUND(F{r_sub}*{gg_pct / 100:.4f},2)")
        sumandos.append(f"F{r_gg}")
    if benef_pct > 0:
        base_previa = "+".join(sumandos)
        r_ben = _total_row(f"Beneficio industrial ({benef_pct:g} %)",
                           f"=ROUND(({base_previa})*{benef_pct / 100:.4f},2)")
        sumandos.append(f"F{r_ben}")
    r_base = _total_row("Base imponible", f"=ROUND({'+'.join(sumandos)},2)", bold=True, fill=FILL_SOFT)
    r_iva = _total_row(f"IVA ({iva_pct:g} %)", f"=ROUND(F{r_base}*{iva_pct / 100:.4f},2)")
    r_tot = _total_row("TOTAL PRESUPUESTO", f"=ROUND(F{r_base}+F{r_iva},2)", bold=True, fill=FILL_TOTAL, font=FONT_TOTAL)
    ws.row_dimensions[r_tot].height = 22

    # Nota de partidas pendientes
    pendientes = len(resultado.get("lineas_pendientes") or [])
    if pendientes:
        _merge(ws, row, 1, row, 6,
               f"⚠ Hay {pendientes} partida(s) pendiente(s) de revisar que NO están incluidas en este total. "
               "Consulta la hoja «Pendiente de revisar».",
               font=Font(name="Calibri", size=9, bold=True, color="C55A11"), align=ALIGN_LEFT)
        ws.row_dimensions[row].height = 18
        row += 1

    # --- Condiciones / notas ---
    row += 1
    _section(ws, row, 6, "CONDICIONES Y OBSERVACIONES")
    row += 1
    notas = []
    if resultado.get("plazo_estimado"):
        notas.append(f"Plazo estimado: {resultado['plazo_estimado']}")
    for cond in resultado.get("condiciones") or []:
        notas.append(f"• {cond}")
    if opciones.get("notas"):
        notas.append(f"• {opciones['notas']}")
    notas.extend([
        "• Presupuesto válido salvo error tipográfico y revisión en obra.",
        "• No incluye trabajos no descritos en este documento.",
        "• Precios en euros; IVA desglosado según normativa vigente.",
    ])
    for nota in notas:
        _merge(ws, row, 1, row, 6, nota, font=FONT_SMALL, align=ALIGN_LEFT)
        row += 1

    if resultado.get("resumen_ia"):
        row += 1
        _merge(ws, row, 1, row, 6, f"Resumen de la conversación: {resultado['resumen_ia']}",
               font=Font(name="Calibri", size=9, italic=True, color=GRIS_OSC), align=ALIGN_LEFT_TOP)
        ws.row_dimensions[row].height = max(16, 12 * math.ceil(len(resultado["resumen_ia"]) / 120) + 4)
        row += 1

    # Impresión: una página de ancho
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.orientation = "portrait"
    ws.print_options.horizontalCentered = True


# ---------------------------------------------------------------------------
# Hoja 2: Pendiente de revisar
# ---------------------------------------------------------------------------
def _hoja_pendientes(ws, resultado: dict[str, Any]) -> None:
    ws.sheet_view.showGridLines = False
    for col, w in {"A": 6, "B": 22, "C": 46, "D": 9, "E": 11, "F": 14, "G": 15, "H": 46, "I": 30}.items():
        ws.column_dimensions[col].width = w

    _merge(ws, 1, 1, 1, 9, "PENDIENTE DE REVISAR", font=FONT_TITLE, align=ALIGN_LEFT)
    ws.row_dimensions[1].height = 24
    _merge(ws, 2, 1, 2, 9,
           "Partidas que NO entran en el total (sin precio, sin cantidad o unidad incompatible) o que entran de forma "
           "provisional (confianza baja / rol dudoso). Revisa cada una antes de enviar el presupuesto al cliente.",
           font=FONT_SMALL, align=ALIGN_LEFT_TOP)
    ws.row_dimensions[2].height = 28

    row = 4
    headers = ["Nº", "Capítulo", "Descripción", "Unidad", "Cantidad", "Precio catálogo", "Estado",
               "Motivos / qué falta", "Coincidencia en catálogo"]
    for i, h in enumerate(headers, start=1):
        _cell(ws, row, i, h, font=Font(name="Calibri", size=10, bold=True, color=BLANCO),
              fill=FILL_HEADER, align=ALIGN_CENTER, border=_BORDER)
    ws.row_dimensions[row].height = 22
    row += 1

    lineas_por_num = {l["numero"]: l for l in (resultado.get("lineas") or [])}
    pendientes = [lineas_por_num[n] for n in (resultado.get("lineas_pendientes") or []) if n in lineas_por_num]
    if not pendientes:
        _merge(ws, row, 1, row, 9, "No hay partidas pendientes de revisión. ✔", font=FONT_BASE,
               align=ALIGN_LEFT, border=_BORDER)
        row += 1
    for linea in pendientes:
        estado = linea.get("estado", "")
        estado_txt = _ESTADOS_TEXTO.get(estado, estado)
        if estado == "calculada" and linea.get("requiere_revision"):
            estado_txt = _ESTADOS_TEXTO["calculada"]
        cantidad = _num(linea.get("cantidad"))
        precio = _num(linea.get("precio_unitario"))
        match = linea.get("coincidencia") or {}
        match_txt = "—"
        if match:
            match_txt = f"{match.get('descripcion')} ({match.get('score')})"
        motivos = "\n".join(f"• {m}" for m in (linea.get("motivos") or [])) or "—"

        fill = FILL_PENDING if estado != "calculada" else FILL_WARN
        _cell(ws, row, 1, linea.get("numero"), font=FONT_BASE, align=ALIGN_CENTER, border=_BORDER)
        _cell(ws, row, 2, linea.get("capitulo") or "Sin capítulo", font=FONT_BASE, align=ALIGN_LEFT_TOP, border=_BORDER)
        desc = str(linea.get("descripcion") or "")
        extras = []
        if linea.get("medicion"):
            extras.append(f"Medición: {linea['medicion']}")
        if linea.get("calidad_material"):
            extras.append(f"Calidad: {linea['calidad_material']}")
        if extras:
            desc += "\n" + "\n".join(extras)
        _cell(ws, row, 3, desc, font=FONT_BASE, align=ALIGN_LEFT_TOP, border=_BORDER)
        _cell(ws, row, 4, linea.get("unidad") or "—", font=FONT_BASE, align=ALIGN_CENTER, border=_BORDER)
        _cell(ws, row, 5, cantidad if cantidad is not None else "—", font=FONT_BASE, align=ALIGN_RIGHT,
              border=_BORDER, number_format=QTY_FMT if cantidad is not None else None)
        _cell(ws, row, 6, precio if precio is not None else "—", font=FONT_BASE, align=ALIGN_RIGHT,
              border=_BORDER, number_format=EUR_FMT if precio is not None else None)
        _cell(ws, row, 7, estado_txt, font=FONT_BOLD, fill=fill, align=ALIGN_CENTER, border=_BORDER)
        _cell(ws, row, 8, motivos, font=FONT_BASE, align=ALIGN_LEFT_TOP, border=_BORDER)
        _cell(ws, row, 9, match_txt, font=FONT_SMALL, align=ALIGN_LEFT_TOP, border=_BORDER)
        lines = max(1, math.ceil(len(desc) / 58), len(motivos.splitlines()))
        ws.row_dimensions[row].height = max(18, 13.5 * lines + 5)
        row += 1

    # --- Dudas ---
    row += 2
    _section(ws, row, 9, "DUDAS PARA EL CLIENTE / EMPRESARIO (generadas por la IA a partir de la conversación)")
    row += 1
    dudas = resultado.get("dudas") or []
    if dudas:
        for i, duda in enumerate(dudas, start=1):
            _merge(ws, row, 1, row, 9, f"{i}. {duda}", font=FONT_BASE, align=ALIGN_LEFT_TOP, border=_BORDER)
            ws.row_dimensions[row].height = max(17, 13.5 * math.ceil(len(str(duda)) / 140) + 4)
            row += 1
    else:
        _merge(ws, row, 1, row, 9, "Sin dudas pendientes.", font=FONT_BASE, align=ALIGN_LEFT, border=_BORDER)
        row += 1

    # --- Avisos ---
    row += 2
    _section(ws, row, 9, "AVISOS DE LA IA / DE LA TRANSCRIPCIÓN (contradicciones, medidas ambiguas, ruido...)")
    row += 1
    avisos = resultado.get("avisos") or []
    if avisos:
        for aviso in avisos:
            _merge(ws, row, 1, row, 9, f"• {aviso}", font=FONT_BASE, align=ALIGN_LEFT_TOP, border=_BORDER)
            ws.row_dimensions[row].height = max(17, 13.5 * math.ceil(len(str(aviso)) / 140) + 4)
            row += 1
    else:
        _merge(ws, row, 1, row, 9, "Sin avisos.", font=FONT_BASE, align=ALIGN_LEFT, border=_BORDER)
        row += 1

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.orientation = "landscape"


# ---------------------------------------------------------------------------
# Hoja 3: Datos extraídos (trazabilidad)
# ---------------------------------------------------------------------------
def _hoja_datos(ws, resultado: dict[str, Any]) -> None:
    ws.sheet_view.showGridLines = False
    for col, w in {"A": 6, "B": 24, "C": 46, "D": 10, "E": 12, "F": 22, "G": 22, "H": 16, "I": 12, "J": 36}.items():
        ws.column_dimensions[col].width = w

    _merge(ws, 1, 1, 1, 10, "DATOS EXTRAÍDOS DE LA CONVERSACIÓN (trazabilidad)", font=FONT_TITLE, align=ALIGN_LEFT)
    ws.row_dimensions[1].height = 24

    row = 3
    _section(ws, row, 10, "PARTIDAS DETECTADAS POR LA IA")
    row += 1
    headers = ["Nº", "Capítulo", "Descripción", "Unidad", "Cantidad", "Medición", "Calidad / material",
               "Quién lo pide", "Confianza", "Notas"]
    for i, h in enumerate(headers, start=1):
        _cell(ws, row, i, h, font=Font(name="Calibri", size=10, bold=True, color=BLANCO),
              fill=FILL_HEADER, align=ALIGN_CENTER, border=_BORDER)
    ws.row_dimensions[row].height = 22
    row += 1
    for linea in resultado.get("lineas") or []:
        cantidad = _num(linea.get("cantidad"))
        conf = _num(linea.get("confianza"))
        vals = [
            linea.get("numero"), linea.get("capitulo") or "—", linea.get("descripcion") or "—",
            linea.get("unidad") or "—", cantidad if cantidad is not None else "—",
            linea.get("medicion") or "—", linea.get("calidad_material") or "—",
            linea.get("quien_lo_pide") or "—", round(conf, 2) if conf is not None else "—",
            linea.get("notas") or "—",
        ]
        for i, v in enumerate(vals, start=1):
            align = ALIGN_CENTER if i in (1, 4, 8, 9) else (ALIGN_RIGHT if i == 5 else ALIGN_LEFT_TOP)
            _cell(ws, row, i, v, font=FONT_BASE, align=align, border=_BORDER,
                  number_format=QTY_FMT if (i == 5 and cantidad is not None) else None)
        row += 1
    if not (resultado.get("lineas") or []):
        _merge(ws, row, 1, row, 10, "Sin partidas detectadas.", font=FONT_BASE, align=ALIGN_LEFT, border=_BORDER)
        row += 1

    row += 2
    _section(ws, row, 10, "METADATOS DEL PROCESO")
    row += 1
    meta = resultado.get("meta") or {}
    meta_rows = [
        ("Presupuesto ID", resultado.get("presupuesto_id")),
        ("Fecha de generación", resultado.get("fecha")),
        ("Modelo IA", meta.get("modelo")),
        ("Coste OpenRouter (USD)", meta.get("coste_openrouter_usd")),
        ("Job de transcripción (stt-api)", meta.get("transcripcion_job_id")),
        ("Duración del audio (s)", meta.get("duracion_audio_s")),
        ("Umbral de coincidencia", (resultado.get("opciones") or {}).get("match_threshold")),
    ]
    for k, v in meta_rows:
        _merge(ws, row, 1, row, 2, k, font=FONT_BOLD, fill=FILL_SOFT, align=ALIGN_LEFT, border=_BORDER)
        _merge(ws, row, 3, row, 10, "—" if v is None else v, font=FONT_BASE, align=ALIGN_LEFT, border=_BORDER)
        row += 1
    if resultado.get("resumen_ia"):
        _merge(ws, row, 1, row, 2, "Resumen IA", font=FONT_BOLD, fill=FILL_SOFT, align=ALIGN_LEFT, border=_BORDER)
        _merge(ws, row, 3, row, 10, resultado["resumen_ia"], font=FONT_BASE, align=ALIGN_LEFT_TOP, border=_BORDER)
        ws.row_dimensions[row].height = max(17, 13.5 * math.ceil(len(resultado["resumen_ia"]) / 150) + 4)
        row += 1

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.orientation = "landscape"


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def construir_excel(resultado: dict[str, Any], output_path: str | Path) -> Path:
    """Genera el libro .xlsx del presupuesto y lo guarda en output_path."""
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Presupuesto"
    _hoja_presupuesto(ws1, resultado)
    _hoja_pendientes(wb.create_sheet("Pendiente de revisar"), resultado)
    _hoja_datos(wb.create_sheet("Datos extraídos"), resultado)

    # Fuerza a Excel/LibreOffice a recalcular las fórmulas al abrir el archivo.
    try:
        wb.calculation.fullCalcOnLoad = True
    except Exception:
        pass
    wb.properties.creator = "presupuesto-api"
    wb.properties.title = f"Presupuesto {resultado.get('presupuesto_id', '')}"
    wb.properties.subject = "Presupuesto de obra"
    wb.active = 0
    wb.save(str(output))
    return output
