"""Lógica de completado incremental de un presupuesto existente.

La IA de n8n, cuando el empresario responde a un presupuesto con un audio nuevo,
devuelve actualizaciones referidas al número de partida existente (1..N), partidas
nuevas opcionales y cambios en dudas/avisos. Aquí se aplican de forma determinista
sobre la extracción previa; después se recalcula todo con el catálogo actual y se
regenera el mismo Excel manteniendo el ID del presupuesto.
"""
from __future__ import annotations

import copy
from typing import Any

_CAMPOS_PARTIDA = (
    "descripcion",
    "capitulo",
    "unidad",
    "cantidad",
    "precio_unitario",
    "medicion",
    "calidad_material",
    "notas",
    "quien_lo_pide",
    "confianza",
)


def aplicar_completado(
    extraido_previo: dict[str, Any],
    *,
    actualizaciones: list[dict[str, Any]] | None = None,
    partidas_nuevas: list[dict[str, Any]] | None = None,
    dudas_resueltas: list[int] | None = None,
    dudas_nuevas: list[str] | None = None,
    avisos_nuevos: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Aplica actualizaciones a una extracción existente.

    Devuelve `(extraido_nuevo, resumen_cambios)`. No modifica los diccionarios de entrada.
    Lanza `ValueError` si una actualización referencia un número de partida inexistente.
    """
    nuevo = copy.deepcopy(extraido_previo)
    partidas: list[dict[str, Any]] = [dict(p) for p in (nuevo.get("partidas") or [])]
    total_previas = len(partidas)

    cambios: list[dict[str, Any]] = []
    for upd in actualizaciones or []:
        try:
            numero = int(upd.get("numero"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Cada actualización necesita un 'numero' de partida válido") from exc
        if numero < 1 or numero > total_previas:
            raise ValueError(
                f"Número de partida inexistente: {numero} (el presupuesto tiene {total_previas} partidas)"
            )
        partida = partidas[numero - 1]
        campos_aplicados: list[str] = []
        for campo in _CAMPOS_PARTIDA:
            valor = upd.get(campo)
            if valor is None:
                continue
            if isinstance(valor, str):
                valor = valor.strip()
                if not valor:
                    continue
            if campo == "precio_unitario":
                try:
                    valor = float(valor)
                except (TypeError, ValueError):
                    continue
                if valor <= 0:
                    continue
            if campo == "cantidad":
                try:
                    valor = float(valor)
                except (TypeError, ValueError):
                    continue
            if campo == "confianza":
                try:
                    valor = float(valor)
                except (TypeError, ValueError):
                    continue
                if valor > 1.0 and valor <= 100.0:
                    valor = valor / 100.0
                valor = max(0.0, min(1.0, valor))
            if partida.get(campo) != valor:
                partida[campo] = valor
                campos_aplicados.append(campo)
        cambios.append({
            "numero": numero,
            "campos": campos_aplicados,
            "explicacion": upd.get("explicacion"),
        })

    nuevas_descripciones: list[str] = []
    for p in partidas_nuevas or []:
        descripcion = str(p.get("descripcion") or "").strip()
        if not descripcion:
            continue
        nueva = dict(p)
        nueva["descripcion"] = descripcion
        partidas.append(nueva)
        nuevas_descripciones.append(descripcion)

    nuevo["partidas"] = partidas

    # --- Dudas: quitar las resueltas (índices 1-based de la lista previa) y añadir nuevas ---
    dudas_previas = list(nuevo.get("dudas") or [])
    resueltas_set = {
        int(i) for i in (dudas_resueltas or [])
        if isinstance(i, (int, float)) and int(i) == i and 1 <= int(i) <= len(dudas_previas)
    }
    dudas_nuevas_limpias = [str(d).strip() for d in (dudas_nuevas or []) if str(d).strip()]
    nuevo["dudas"] = [
        d for i, d in enumerate(dudas_previas, start=1) if i not in resueltas_set
    ] + dudas_nuevas_limpias

    # --- Avisos: conservar los previos y añadir los nuevos sin duplicados ---
    avisos_previos = [str(a).strip() for a in (nuevo.get("avisos") or []) if str(a).strip()]
    avisos_extra = [str(a).strip() for a in (avisos_nuevos or []) if str(a).strip()]
    vistos: set[str] = set(avisos_previos)
    avisos: list[str] = list(avisos_previos)
    avisos_añadidos = 0
    for aviso in avisos_extra:
        if aviso not in vistos:
            vistos.add(aviso)
            avisos.append(aviso)
            avisos_añadidos += 1
    nuevo["avisos"] = avisos

    resumen_cambios = {
        "actualizaciones_recibidas": len(actualizaciones or []),
        "actualizaciones_aplicadas": sum(1 for c in cambios if c["campos"]),
        "partidas_nuevas_anadidas": len(nuevas_descripciones),
        "partidas_nuevas_descripciones": nuevas_descripciones,
        "dudas_resueltas": sorted(resueltas_set),
        "dudas_nuevas": len(dudas_nuevas_limpias),
        "avisos_nuevos": avisos_añadidos,
        "cambios": cambios,
    }
    return nuevo, resumen_cambios
