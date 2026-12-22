"""Generación del Excel del presupuesto con openpyxl.

Hojas:
  1. Plantilla de la empresa ("TOTAL CDS") -> documento para el cliente con el
     formato real de Instalaciones y Obras EGS (logo, cabecera, capítulos,
     partidas, subtotales por capítulo y total con fórmulas).
  2. "Pendiente de revisar" -> partidas sin precio/cantidad/unidad, avisos de
     confianza, dudas y avisos IA.
  3. "Datos extraídos"      -> trazabilidad: extracción IA y metadatos.

La hoja principal se genera rellenando `app/plantillas/PlantillaPresupuestoEGS.xlsx`
(se puede sobrescribir con una copia en /data/plantilla/). Si la plantilla no
estuviera disponible, se usa el diseño interno de respaldo (3 hojas).
"""
from __future__ import annotations

import logging
import math
import re
from copy import copy
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .normalize import norm_text

logger = logging.getLogger(__name__)

PLANTILLA_NOMBRE = "PlantillaPresupuestoEGS.xlsx"
PLANTILLAS_DIR = Path(__file__).resolve().parent / "plantillas"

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
        "poblacion": str(e.get("poblacion") or ""),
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
    headers = ["Nº", "Capítulo", "Descripción", "Unidad", "Cantidad", "Precio unitario", "Estado",
               "Motivos / qué falta", "Coincidencia / origen del precio"]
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
        if linea.get("precio_manual"):
            manual_txt = "Precio unitario indicado manualmente en el audio"
            match_txt = f"{manual_txt}\n· Catálogo: {match_txt}" if match else manual_txt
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
        ("Revisión", meta.get("revision", resultado.get("revision", 1))),
        ("Fecha de generación", resultado.get("fecha")),
        ("Última actualización", meta.get("fecha_ultima_actualizacion")),
        ("Modelo IA", meta.get("modelo")),
        ("Coste OpenRouter acumulado (USD)", meta.get("coste_openrouter_usd")),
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

    completaciones = meta.get("completaciones") or []
    if completaciones:
        row += 2
        _section(ws, row, 10, "HISTORIAL DE ACTUALIZACIONES (audio de «completar presupuesto»)")
        row += 1
        for ev in completaciones:
            rev = ev.get("revision", "—")
            fecha = ev.get("fecha") or "—"
            resumen = ev.get("resumen") or "Sin resumen"
            detalle = (
                f"Rev. {rev} · {fecha} · {ev.get('actualizaciones_aplicadas', 0)} actualizaciones · "
                f"{ev.get('partidas_nuevas', 0)} partidas nuevas · "
                f"{ev.get('dudas_nuevas', 0)} dudas nuevas — {resumen}"
            )
            _merge(ws, row, 1, row, 10, detalle, font=FONT_BASE, align=ALIGN_LEFT_TOP, border=_BORDER)
            ws.row_dimensions[row].height = max(17, 13.5 * math.ceil(len(str(detalle)) / 150) + 4)
            row += 1

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.orientation = "landscape"


# ---------------------------------------------------------------------------
# Plantilla real de la empresa (Instalaciones y Obras EGS — "TOTAL CDS")
# ---------------------------------------------------------------------------
def _ruta_recurso(nombre: str) -> Path | None:
    """Busca un recurso de plantilla en /data/plantilla (si existe) o en el paquete."""
    try:
        from .config import get_settings

        personalizada = get_settings().plantilla_dir / nombre
        if personalizada.is_file():
            return personalizada
    except Exception:
        pass
    empaquetada = PLANTILLAS_DIR / nombre
    return empaquetada if empaquetada.is_file() else None


def _estilos_fila(ws, fila: int, ncols: int = 8) -> list[Any]:
    return [copy(ws.cell(row=fila, column=c)._style) for c in range(1, ncols + 1)]


def _aplicar_estilos(ws, fila: int, estilos: list[Any]) -> None:
    for col, estilo in enumerate(estilos, start=1):
        ws.cell(row=fila, column=col)._style = copy(estilo)


def _leer_prototipos_plantilla(ws) -> dict[str, Any]:
    """Localiza las filas-tipo de la plantilla Presto (capítulo, partida, subtotal,
    total y textos legales) para reutilizar sus estilos y alturas."""
    protos: dict[str, Any] = {"footers": []}
    for r in range(5, ws.max_row + 1):
        b = norm_text(ws.cell(row=r, column=2).value)
        d_raw = ws.cell(row=r, column=4).value
        c_raw = ws.cell(row=r, column=3).value
        d = norm_text(d_raw)
        c = norm_text(c_raw)
        a_raw = ws.cell(row=r, column=1).value
        a = norm_text(a_raw)

        if "chapter" not in protos and b == "capitulo":
            protos["chapter"] = _estilos_fila(ws, r)
            protos["chapter_height"] = ws.row_dimensions[r].height or 14.25
        elif "item" not in protos and b == "partida":
            protos["item"] = _estilos_fila(ws, r)
            protos["desc"] = _estilos_fila(ws, r + 1)
        elif "subtotal" not in protos and (
            (re.fullmatch(r"e\d+", d) or re.fullmatch(r"e\d+", c))
            and isinstance(ws.cell(row=r, column=8).value, str)
            and str(ws.cell(row=r, column=8).value).startswith("=")
        ):
            protos["subtotal"] = _estilos_fila(ws, r)
            protos["subtotal_height"] = ws.row_dimensions[r].height or 16.5
        elif "total" not in protos and d.startswith("total presupuesto"):
            protos["total"] = _estilos_fila(ws, r)
            protos["total_height"] = ws.row_dimensions[r].height or 15.0

        if a.startswith("especificaciones"):
            protos["footers"].append({
                "texto": str(a_raw),
                "estilo": copy(ws.cell(row=r, column=1)._style),
                "alto": ws.row_dimensions[r].height,
            })
        elif a.startswith("excluido en el presupuesto"):
            protos["footers"].append({
                "texto": str(a_raw),
                "estilo": copy(ws.cell(row=r, column=1)._style),
                "alto": ws.row_dimensions[r].height,
            })

    faltan = [k for k in ("chapter", "item", "desc", "subtotal", "total") if k not in protos]
    if faltan:
        raise ValueError(f"La plantilla no tiene la estructura Presto esperada (faltan: {faltan})")
    return protos


def _bloque_empresa(empresa: dict[str, str]) -> str:
    lineas = [empresa["nombre"]]
    for clave in ("direccion", "poblacion"):
        if empresa.get(clave):
            lineas.append(empresa[clave])
    contacto = []
    if empresa.get("telefono"):
        contacto.append(f"Telf.: {empresa['telefono']}")
    if empresa.get("email"):
        contacto.append(f"@: {empresa['email']}")
    if empresa.get("web"):
        contacto.append(empresa["web"])
    if empresa.get("cif"):
        contacto.append(f"CIF/NIF: {empresa['cif']}")
    return "\n".join(lineas + contacto)


def _bloque_cliente(resultado: dict[str, Any]) -> str:
    cliente = resultado.get("cliente") or {}
    nombre = str(cliente.get("nombre") or "").strip()
    lineas = [f"CLIENTE:{(' ' + nombre) if nombre else ''}"]
    direccion = str(cliente.get("direccion_obra") or "").strip()
    poblacion = str(cliente.get("poblacion") or resultado.get("ubicacion") or "").strip()
    telefono = str(cliente.get("telefono") or "").strip()
    if direccion:
        lineas.append(direccion)
    if poblacion:
        lineas.append(poblacion)
    if telefono:
        lineas.append(f"Telf.: {telefono}")
    return "\n".join(lineas)


def _titulo_obra(resultado: dict[str, Any]) -> str:
    descripcion = str(resultado.get("descripcion_obra") or "").strip()
    if descripcion:
        return descripcion.upper()[:160]
    estancias = [str(e).strip() for e in (resultado.get("estancias") or []) if str(e).strip()]
    if estancias:
        return ", ".join(estancias).upper()[:160]
    tipo = str(resultado.get("tipo_obra") or "").strip().replace("_", " ")
    return tipo.upper()[:160]


def _alto_lineas(texto: str, caracteres_por_linea: int, minimo: float = 15.0) -> float:
    if not texto:
        return minimo
    lineas = sum(max(1, math.ceil(len(t) / caracteres_por_linea)) for t in texto.splitlines()) or 1
    return max(minimo, 12.0 * lineas + 3.0)


def _fusionar_fila(ws, fila: int, col_ini: int, col_fin: int) -> None:
    try:
        ws.merge_cells(start_row=fila, start_column=col_ini, end_row=fila, end_column=col_fin)
    except Exception:
        pass


def _rellenar_hoja_plantilla(ws, resultado: dict[str, Any]) -> None:
    protos = _leer_prototipos_plantilla(ws)

    # El logo incrustado en la plantilla se conserva al cargar/guardar con openpyxl
    # (requiere Pillow instalado, está en requirements.txt).

    # --- Cabecera (filas 1-5 de la plantilla) ---
    empresa = _empresa_datos(resultado)
    ws["E1"] = (
        f"FECHA:   {resultado.get('fecha_corta', '')}"
        f"                                Presupuesto N.º: {resultado.get('presupuesto_id', '')}"
    )
    ws["A2"] = _bloque_empresa(empresa)
    ws["E2"] = _bloque_cliente(resultado)
    titulo = _titulo_obra(resultado)
    ws["D5"] = titulo
    if titulo:
        ws.row_dimensions[5].height = _alto_lineas(titulo, 45)

    # --- Limpiar el cuerpo de ejemplo de la plantilla (filas 6 en adelante) ---
    for rng in list(ws.merged_cells.ranges):
        if rng.min_row >= 6:
            ws.unmerge_cells(str(rng))
    max_row = ws.max_row
    if max_row >= 6:
        ws.delete_rows(6, max_row - 5)
    for r in [r for r in list(ws.row_dimensions.keys()) if r >= 6]:
        del ws.row_dimensions[r]

    ncols = 8
    row = 6
    lineas = resultado.get("lineas") or []
    lineas_por_num = {l["numero"]: l for l in lineas}
    subtotal_rows: list[int] = []
    hay_provisionales = False
    cap_idx = 0

    for capitulo in resultado.get("capitulos") or []:
        lineas_cap = [
            lineas_por_num[n]
            for n in (capitulo.get("lineas") or [])
            if n in lineas_por_num
        ]
        calculables = [l for l in lineas_cap if l.get("estado") == "calculada"]
        if not calculables:
            continue
        cap_idx += 1

        # Fila de capítulo
        _aplicar_estilos(ws, row, protos["chapter"])
        ws.cell(row=row, column=1, value=f"E{cap_idx}")
        ws.cell(row=row, column=2, value="Capítulo")
        ws.cell(row=row, column=3, value=None)
        ws.cell(row=row, column=4, value=str(capitulo.get("nombre") or "Sin capítulo").upper())
        ws.row_dimensions[row].height = protos.get("chapter_height", 14.25)
        row += 1
        primera_fila = row

        for item_idx, linea in enumerate(calculables, start=1):
            item_row = row
            desc_row = row + 1

            descripcion = str(linea.get("descripcion") or "").strip()
            desc_corta = descripcion.upper() if descripcion else "(SIN DESCRIPCIÓN)"
            cantidad = _num(linea.get("cantidad"))
            precio = _num(linea.get("precio_unitario"))
            cantidad = cantidad if cantidad is not None else 0.0
            precio = precio if precio is not None else 0.0
            requiere = bool(linea.get("requiere_revision"))

            # Fila de partida (principal)
            _aplicar_estilos(ws, item_row, protos["item"])
            ws.cell(row=item_row, column=1, value=f"{cap_idx}.{item_idx:02d}")
            ws.cell(row=item_row, column=2, value="Partida")
            ws.cell(row=item_row, column=3, value=linea.get("unidad") or "")
            ws.cell(row=item_row, column=4, value=desc_corta)
            ws.cell(row=item_row, column=5, value=cantidad)
            ws.cell(row=item_row, column=6, value=precio)
            ws.cell(row=item_row, column=7, value=f"=ROUND(E{item_row}*F{item_row},2)")
            ws.cell(row=item_row, column=8, value=None)
            ws.row_dimensions[item_row].height = _alto_lineas(desc_corta, 45)

            # Fila de descripción / medición / observaciones
            detalles: list[str] = []
            if linea.get("medicion"):
                detalles.append(f"Medición: {linea['medicion']}")
            if linea.get("calidad_material"):
                detalles.append(f"Calidad: {linea['calidad_material']}")
            if linea.get("notas"):
                detalles.append(f"Nota: {linea['notas']}")
            if requiere:
                motivos = [str(m).strip() for m in (linea.get("motivos") or []) if str(m).strip()]
                if motivos:
                    detalles.append("⚠ Revisar: " + "; ".join(motivos))
            desc_larga = "\n".join(detalles)

            _aplicar_estilos(ws, desc_row, protos["desc"])
            ws.cell(row=desc_row, column=4, value=desc_larga or None)
            if desc_larga:
                ws.row_dimensions[desc_row].height = _alto_lineas(desc_larga, 55)
            else:
                ws.row_dimensions[desc_row].height = 6.0

            if requiere:
                hay_provisionales = True
                fill_warn = PatternFill("solid", fgColor=AMARILLO)
                for col in range(1, ncols + 1):
                    ws.cell(row=item_row, column=col).fill = copy(fill_warn)
                ws.cell(row=desc_row, column=4).fill = copy(fill_warn)

            row += 2

        ultima_fila = row - 2

        # Subtotal del capítulo (columna H = TotPres, como en la plantilla)
        _aplicar_estilos(ws, row, protos["subtotal"])
        ws.cell(row=row, column=1, value=None)
        ws.cell(row=row, column=2, value=None)
        ws.cell(row=row, column=3, value=None)
        ws.cell(row=row, column=4, value=f"E{cap_idx}")
        ws.cell(row=row, column=5, value=None)
        ws.cell(row=row, column=6, value=None)
        ws.cell(row=row, column=7, value=None)
        ws.cell(row=row, column=8, value=f"=ROUND(SUM(G{primera_fila}:G{ultima_fila}),2)")
        ws.row_dimensions[row].height = protos.get("subtotal_height", 16.5)
        subtotal_rows.append(row)
        row += 1

    if not subtotal_rows:
        hoy = _hoja_estilo_aviso(ws, row)
        ws.cell(row=row, column=1, value=(
            "No hay partidas con precio en catálogo. Revisa la hoja «Pendiente de revisar» "
            "para ver las partidas detectadas y completar el presupuesto."
        ))
        ws.cell(row=row, column=1).font = Font(name="Calibri", size=9, italic=True, color="595959")
        ws.cell(row=row, column=1).alignment = ALIGN_LEFT
        ws.row_dimensions[row].height = 24
        _fusionar_fila(ws, row, 1, ncols)
        row += 1

    # --- Totales ---
    if subtotal_rows:
        row += 1  # una fila en blanco antes del total, como en la plantilla
        primera_sub, ultima_sub = subtotal_rows[0], subtotal_rows[-1]
        base_expr = f"SUM(H{primera_sub}:H{ultima_sub})"
    else:
        base_expr = "0"

    opciones = resultado.get("opciones") or {}
    resumen = resultado.get("resumen") or {}
    gg_pct = float(opciones.get("gastos_generales_pct", resumen.get("gastos_generales_pct", 0.0)) or 0.0)
    benef_pct = float(opciones.get("beneficio_pct", resumen.get("beneficio_pct", 0.0)) or 0.0)

    def _fila_importe_extra(etiqueta: str, formula: str) -> int:
        nonlocal row
        _aplicar_estilos(ws, row, protos["total"])
        _fusionar_fila(ws, row, 4, 6)
        ws.cell(row=row, column=4, value=etiqueta)
        ws.cell(row=row, column=7, value=formula)
        ws.cell(row=row, column=8, value=None)
        ws.row_dimensions[row].height = protos.get("total_height", 15.0)
        r = row
        row += 1
        return r

    gg_row = ben_row = None
    if subtotal_rows and gg_pct > 0:
        gg_row = _fila_importe_extra(
            f"Gastos generales ({gg_pct:g} %)", f"=ROUND(({base_expr})*{gg_pct / 100:.4f},2)"
        )
    if subtotal_rows and benef_pct > 0:
        base_previa = f"({base_expr})" + (f"+G{gg_row}" if gg_row else "")
        ben_row = _fila_importe_extra(
            f"Beneficio industrial ({benef_pct:g} %)", f"=ROUND(({base_previa})*{benef_pct / 100:.4f},2)"
        )

    if not subtotal_rows:
        total_formula = "=0"
    elif gg_row is None and ben_row is None:
        total_formula = f"=SUM(H{primera_sub}:H{ultima_sub})"
    else:
        extras = "".join(f"+G{r}" for r in (gg_row, ben_row) if r is not None)
        total_formula = f"=ROUND({base_expr}{extras},2)"

    total_row = row
    _aplicar_estilos(ws, total_row, protos["total"])
    _fusionar_fila(ws, total_row, 4, 6)
    ws.cell(row=total_row, column=4, value="TOTAL PRESUPUESTO.............................................................")
    ws.cell(row=total_row, column=7, value=total_formula)
    ws.cell(row=total_row, column=8, value="(+IVA)")
    ws.row_dimensions[total_row].height = protos.get("total_height", 15.0)
    row += 1

    # --- Avisos para el revisor (no forman parte de la plantilla original) ---
    pendientes = [l for l in lineas if l.get("estado") != "calculada"]
    if pendientes:
        _hoja_estilo_aviso(ws, row)
        ws.cell(row=row, column=1, value=(
            f"⚠ Hay {len(pendientes)} partida(s) pendiente(s) de revisar que NO están incluidas en este total. "
            "Consulta la hoja «Pendiente de revisar»."
        ))
        ws.cell(row=row, column=1).font = Font(name="Calibri", size=8, bold=True, color="C55A11")
        ws.cell(row=row, column=1).alignment = ALIGN_LEFT
        ws.row_dimensions[row].height = 16.0
        _fusionar_fila(ws, row, 1, ncols)
        row += 1
    if hay_provisionales:
        _hoja_estilo_aviso(ws, row)
        ws.cell(row=row, column=1, value=(
            "Las filas sombreadas en amarillo están incluidas en el total de forma provisional "
            "(confianza baja o rol dudoso). Revisa la hoja «Pendiente de revisar»."
        ))
        ws.cell(row=row, column=1).font = Font(name="Calibri", size=8, italic=True, color="7F6000")
        ws.cell(row=row, column=1).alignment = ALIGN_LEFT
        ws.cell(row=row, column=1).fill = PatternFill("solid", fgColor=AMARILLO)
        ws.row_dimensions[row].height = 16.0
        _fusionar_fila(ws, row, 1, ncols)
        row += 1

    # --- Bloques legales de la plantilla (ESPECIFICACIONES / Excluido...) ---
    row += 2
    for footer in protos["footers"]:
        for col in range(1, ncols + 1):
            ws.cell(row=row, column=col)._style = copy(footer["estilo"])
        ws.cell(row=row, column=1, value=footer["texto"])
        _fusionar_fila(ws, row, 1, ncols)
        if footer.get("alto"):
            ws.row_dimensions[row].height = footer["alto"]
        row += 1


def _hoja_estilo_aviso(ws, fila: int) -> None:
    """Prepara una fila nueva para un aviso (sin restos de estilos previos)."""
    for col in range(1, 9):
        ws.cell(row=fila, column=col).value = None


def _construir_excel_con_plantilla(resultado: dict[str, Any], output: Path, plantilla: Path) -> Path:
    wb = load_workbook(str(plantilla))
    ws = wb[wb.sheetnames[0]]
    _rellenar_hoja_plantilla(ws, resultado)
    _hoja_pendientes(wb.create_sheet("Pendiente de revisar"), resultado)
    _hoja_datos(wb.create_sheet("Datos extraídos"), resultado)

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


def _construir_excel_interno(resultado: dict[str, Any], output: Path) -> Path:
    """Diseño interno de respaldo (3 hojas propias) si no hay plantilla."""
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


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def construir_excel(resultado: dict[str, Any], output_path: str | Path) -> Path:
    """Genera el libro .xlsx del presupuesto y lo guarda en output_path.

    Usa la plantilla corporativa (PlantillaPresupuestoEGS.xlsx) como hoja
    principal y añade las hojas de revisión y trazabilidad. Si la plantilla no
    está disponible o no se puede procesar, recurre al diseño interno.
    """
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    plantilla = _ruta_recurso(PLANTILLA_NOMBRE)
    if plantilla is not None:
        try:
            return _construir_excel_con_plantilla(resultado, output, plantilla)
        except Exception as exc:  # noqa: BLE001
            logger.exception("No se pudo generar el Excel con la plantilla %s: %s", plantilla, exc)
    return _construir_excel_interno(resultado, output)
