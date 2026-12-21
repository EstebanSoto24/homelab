#!/usr/bin/env python3
"""Genera ejemplos/catalogo_demo.xlsx con partidas y precios ORIENTATIVOS de demo.

Uso (desde la carpeta presupuesto-api):
    python scripts/crear_catalogo_demo.py

Sirve para probar la importación de catálogo y el flujo completo antes de cargar
los presupuestos históricos reales de la empresa. Los precios son inventados.
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

FILAS = [
    ("DEMOLICIONES", None, None, None, None),
    ("Demolición de alicatado existente en paredes", "m2", 12.50, "Empresa demo", "Precio orientativo"),
    ("Demolición de solado existente", "m2", 9.80, "Empresa demo", "Precio orientativo"),
    ("Demolición de tabique de ladrillo hueco", "m2", 18.00, "Empresa demo", "Precio orientativo"),
    ("Retirada de bañera y sanitarios", "ud", 85.00, "Empresa demo", "Precio orientativo"),
    ("Gestión de residuos de obra (contenedor 5 m3)", "ud", 180.00, "Empresa demo", "Precio orientativo"),
    ("ALBAÑILERÍA", None, None, None, None),
    ("Tabique de pladur 10 cm con doble placa", "m2", 28.40, "Empresa demo", "Precio orientativo"),
    ("Falso techo de pladur registrable en baño", "m2", 32.00, "Empresa demo", "Precio orientativo"),
    ("Impermeabilización de suelo de baño con lámina", "m2", 26.50, "Empresa demo", "Precio orientativo"),
    ("Formación de pendientes en plato de ducha", "m2", 22.00, "Empresa demo", "Precio orientativo"),
    ("SOLADOS Y ALICATADOS", None, None, None, None),
    ("Solado de gres porcelánico 60x60 cm", "m2", 34.00, "Empresa demo", "Precio orientativo"),
    ("Alicatado de paredes con azulejo 30x60 cm", "m2", 30.50, "Empresa demo", "Precio orientativo"),
    ("Rodapié de gres a juego", "ml", 9.20, "Empresa demo", "Precio orientativo"),
    ("FONTANERÍA", None, None, None, None),
    ("Punto de agua fría y caliente para lavabo", "ud", 65.00, "Empresa demo", "Precio orientativo"),
    ("Punto de desagüe para ducha", "ud", 75.00, "Empresa demo", "Precio orientativo"),
    ("Colocación de plato de ducha de resina 120x70", "ud", 190.00, "Empresa demo", "Precio orientativo"),
    ("Colocación de mampara de ducha abatible", "ud", 240.00, "Empresa demo", "Precio orientativo"),
    ("Colocación de inodoro y lavabo", "ud", 120.00, "Empresa demo", "Precio orientativo"),
    ("ELECTRICIDAD", None, None, None, None),
    ("Punto de luz empotrado con cableado y mecanismo", "ud", 42.00, "Empresa demo", "Precio orientativo"),
    ("Punto de enchufe empotrado 16A", "ud", 38.00, "Empresa demo", "Precio orientativo"),
    ("PINTURA", None, None, None, None),
    ("Pintura plástica lisa en paredes y techos", "m2", 8.50, "Empresa demo", "Precio orientativo"),
    ("VARIOS", None, None, None, None),
    ("Limpieza final de obra", "ud", 120.00, "Empresa demo", "Precio orientativo"),
]


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "ejemplos" / "catalogo_demo.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "Catalogo demo"
    ws["A1"] = "CATÁLOGO DEMO - PRECIOS ORIENTATIVOS (NO SON PRECIOS REALES)"
    ws["A1"].font = Font(bold=True, size=12)
    ws["A2"] = "Generado por scripts/crear_catalogo_demo.py para probar presupuesto-api."
    ws.append([])
    ws.append(["Nº", "Descripción", "Ud.", "Precio unitario", "Proveedor", "Notas"])
    for c in ws[4]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3864")
    n = 0
    for desc, ud, precio, prov, notas in FILAS:
        if ud is None:
            ws.append([None, desc, None, None, None, None])
            ws.cell(row=ws.max_row, column=2).font = Font(bold=True, color="1F3864")
        else:
            n += 1
            ws.append([n, desc, ud, precio, prov, notas])
    for col, width in {"A": 6, "B": 56, "C": 8, "D": 16, "E": 16, "F": 22}.items():
        ws.column_dimensions[col].width = width
    wb.properties.creator = "presupuesto-api (demo)"
    wb.save(out)
    print(f"Generado: {out}")


if __name__ == "__main__":
    main()
