"""Cálculo determinista de un presupuesto a partir de la extracción IA y el catálogo.

Reglas:
  - La IA nunca calcula precios: aquí se empareja cada partida con el catálogo,
    se multiplica cantidad x precio unitario y se suman capítulos con Decimal.
  - Una partida solo entra en los totales si tiene coincidencia en catálogo,
    cantidad > 0 y unidad compatible. Si no, queda en "pendiente de revisar".
  - Si la IA marca poca confianza (o "dudoso"), la partida se calcula pero se
    marca `requiere_revision=True` y se lista también en pendientes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from .matching import mejor_coincidencia, preparar_catalogo
from .normalize import money, norm_unit, parse_number

CONFIANZA_MINIMA = 0.60

_ESTADOS = {
    "calculada": "Calculada",
    "sin_precio": "Sin precio en catálogo",
    "sin_cantidad": "Falta cantidad",
    "revisar_unidad": "Unidad incompatible",
}


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


def _linea_base(numero: int, partida: dict[str, Any], capitulo: str) -> dict[str, Any]:
    return {
        "numero": numero,
        "capitulo": capitulo,
        "descripcion": str(partida.get("descripcion") or "").strip(),
        "unidad": None,
        "cantidad": None,
        "precio_unitario": None,
        "precio_manual": False,
        "importe": None,
        "estado": "sin_precio",
        "requiere_revision": True,
        "motivos": [],
        "confianza": partida.get("confianza"),
        "quien_lo_pide": partida.get("quien_lo_pide"),
        "medicion": partida.get("medicion"),
        "calidad_material": partida.get("calidad_material"),
        "notas": partida.get("notas"),
        "coincidencia": None,
    }


def calcular_presupuesto(
    extraido: dict[str, Any],
    catalogo: list[dict[str, Any]],
    opciones: dict[str, Any],
    *,
    presupuesto_id: str,
    fecha: datetime | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fecha = fecha or datetime.now(timezone.utc)
    fecha_iso = fecha.isoformat()
    fecha_corta = fecha.strftime("%d/%m/%Y")

    iva_pct = float(opciones.get("iva_pct", 21.0) or 0.0)
    gg_pct = float(opciones.get("gastos_generales_pct", 0.0) or 0.0)
    beneficio_pct = float(opciones.get("beneficio_pct", 0.0) or 0.0)
    umbral = float(opciones.get("match_threshold", 0.50) or 0.50)

    catalogo_prep = preparar_catalogo(catalogo)
    partidas = list(extraido.get("partidas") or [])

    lineas: list[dict[str, Any]] = []
    capitulos: dict[str, list[dict[str, Any]]] = {}
    numero = 0

    for partida in partidas:
        numero += 1
        descripcion = str(partida.get("descripcion") or "").strip()
        unidad_pidada = norm_unit(partida.get("unidad")) if partida.get("unidad") else None
        cantidad = parse_number(partida.get("cantidad"))
        if cantidad is not None and cantidad <= 0:
            cantidad = None
        precio_manual = parse_number(partida.get("precio_unitario"))
        if precio_manual is not None and precio_manual <= 0:
            precio_manual = None

        match, best_score = mejor_coincidencia(descripcion, unidad_pidada, catalogo_prep, umbral)

        capitulo = (partida.get("capitulo") or (match or {}).get("capitulo") or "Sin capítulo").strip()
        linea = _linea_base(numero, partida, capitulo)
        motivos: list[str] = []

        if match is not None:
            linea["coincidencia"] = {
                "id": match.get("id"),
                "descripcion": match.get("descripcion"),
                "unidad": match.get("unidad"),
                "precio_unitario": float(match.get("precio_unitario") or 0.0),
                "capitulo": match.get("capitulo"),
                "score": round(float(match.get("score", best_score)), 3),
            }
        unidad_cat = norm_unit(match.get("unidad")) if match and match.get("unidad") else None

        if precio_manual is not None:
            # Precio indicado explícitamente por el usuario en un audio de "completar":
            # no lo calcula la IA; se usa como precio provisional y se marca para revisión.
            linea["precio_unitario"] = round(precio_manual, 2)
            linea["precio_manual"] = True
            linea["unidad"] = unidad_pidada or unidad_cat
            if cantidad is None:
                linea["estado"] = "sin_cantidad"
                linea["cantidad"] = None
                motivos.append(
                    f"Precio manual indicado ({round(precio_manual, 2)} €), pero falta la cantidad/medición."
                )
            else:
                linea["estado"] = "calculada"
                linea["cantidad"] = round(cantidad, 3)
                importe = money(_dec(round(cantidad, 3)) * _dec(round(precio_manual, 4)))
                linea["importe"] = float(importe)
                linea["requiere_revision"] = True
                motivos.append(
                    f"Precio unitario indicado manualmente en el audio ({round(precio_manual, 2)} €); "
                    "verificar antes de enviar al cliente."
                )
        elif match is not None:
            unidad_final = unidad_pidada or unidad_cat
            linea["unidad"] = unidad_final
            precio = float(match.get("precio_unitario") or 0.0)
            linea["precio_unitario"] = round(precio, 2)

            if cantidad is None:
                linea["estado"] = "sin_cantidad"
                linea["cantidad"] = None
                motivos.append("La partida está en catálogo pero falta la cantidad/medición.")
            elif unidad_pidada and unidad_cat and unidad_pidada != unidad_cat:
                linea["estado"] = "revisar_unidad"
                linea["cantidad"] = round(cantidad, 3)
                motivos.append(
                    f"Unidad indicada '{unidad_pidada}' distinta a la del catálogo '{unidad_cat}'; "
                    "no se incluye en el total hasta confirmar."
                )
            else:
                linea["estado"] = "calculada"
                linea["cantidad"] = round(cantidad, 3)
                importe = money(_dec(round(cantidad, 3)) * _dec(round(precio, 4)))
                linea["importe"] = float(importe)
                linea["requiere_revision"] = False
        else:
            linea["unidad"] = unidad_pidada
            linea["cantidad"] = round(cantidad, 3) if cantidad is not None else None
            linea["estado"] = "sin_precio"
            if best_score > 0:
                motivos.append(
                    f"Sin coincidencia suficiente en el catálogo (mejor parecido {best_score:.2f}, "
                    f"umbral {umbral:.2f}). Se debe añadir la partida y su precio."
                )
            else:
                motivos.append("Sin coincidencia en el catálogo. Se debe añadir la partida y su precio.")

        # Avisos de calidad/confianza (no excluyen del total si ya era calculable)
        confianza = parse_number(partida.get("confianza"))
        if confianza is not None and confianza > 1.0:
            confianza = confianza / 100.0 if confianza <= 100.0 else None
        linea["confianza"] = confianza
        if confianza is not None and confianza < CONFIANZA_MINIMA:
            motivos.append(f"Confianza baja de la IA ({confianza:.2f}); conviene verificar la partida/medida.")
            linea["requiere_revision"] = True
        if str(partida.get("quien_lo_pide") or "").lower() == "dudoso":
            motivos.append("No está claro si lo pide el cliente o lo propone el empresario.")
            linea["requiere_revision"] = True
        if linea["estado"] != "calculada":
            linea["requiere_revision"] = True

        linea["motivos"] = motivos
        lineas.append(linea)
        capitulos.setdefault(capitulo, []).append(linea)

    # --- Totales (solo líneas en estado 'calculada') ---
    subtotal = Decimal("0.00")
    for linea in lineas:
        if linea["estado"] == "calculada" and linea["importe"] is not None:
            subtotal += _dec(linea["importe"])
    subtotal = money(subtotal)
    gastos_generales = money(subtotal * _dec(gg_pct) / Decimal("100"))
    base_previa = subtotal + gastos_generales
    beneficio = money(base_previa * _dec(beneficio_pct) / Decimal("100"))
    base_imponible = money(base_previa + beneficio)
    iva = money(base_imponible * _dec(iva_pct) / Decimal("100"))
    total = money(base_imponible + iva)

    pendientes = [
        linea for linea in lineas
        if linea["estado"] != "calculada" or linea["requiere_revision"]
    ]
    resumen = {
        "moneda": "EUR",
        "fecha": fecha_corta,
        "partidas_total": len(lineas),
        "partidas_calculadas": sum(1 for l in lineas if l["estado"] == "calculada"),
        "partidas_pendientes": sum(1 for l in lineas if l["estado"] != "calculada"),
        "partidas_con_revision": sum(1 for l in lineas if l["requiere_revision"]),
        "subtotal": float(subtotal),
        "gastos_generales": float(gastos_generales),
        "beneficio": float(beneficio),
        "base_imponible": float(base_imponible),
        "iva": float(iva),
        "total": float(total),
        "iva_pct": iva_pct,
        "gastos_generales_pct": gg_pct,
        "beneficio_pct": beneficio_pct,
        "dudas": len(extraido.get("dudas") or []),
        "avisos": len(extraido.get("avisos") or []),
    }

    return {
        "presupuesto_id": presupuesto_id,
        "fecha": fecha_iso,
        "fecha_corta": fecha_corta,
        "cliente": extraido.get("cliente") or {},
        "tipo_obra": extraido.get("tipo_obra"),
        "descripcion_obra": extraido.get("descripcion_obra"),
        "ubicacion": extraido.get("ubicacion"),
        "estancias": extraido.get("estancias") or [],
        "condiciones": extraido.get("condiciones") or [],
        "plazo_estimado": extraido.get("plazo_estimado"),
        "dudas": extraido.get("dudas") or [],
        "avisos": extraido.get("avisos") or [],
        "resumen_ia": extraido.get("resumen"),
        "capitulos": [
            {"nombre": nombre, "lineas": [l["numero"] for l in ls]}
            for nombre, ls in capitulos.items()
        ],
        "lineas": lineas,
        "lineas_pendientes": [l["numero"] for l in pendientes],
        "resumen": resumen,
        "opciones": {
            "iva_pct": iva_pct,
            "gastos_generales_pct": gg_pct,
            "beneficio_pct": beneficio_pct,
            "notas": opciones.get("notas"),
            "empresa": opciones.get("empresa") or {},
        },
        "meta": meta or {},
    }
