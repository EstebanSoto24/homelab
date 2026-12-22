import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.matching import buscar_candidatos, mejor_coincidencia, preparar_catalogo, similitud  # noqa: E402

CATALOGO = [
    {"id": 1, "descripcion": "Demolición de alicatado existente en paredes", "unidad": "m2", "precio_unitario": 12.5, "capitulo": "Demoliciones"},
    {"id": 2, "descripcion": "Solado de gres porcelánico 60x60 cm", "unidad": "m2", "precio_unitario": 34.0, "capitulo": "Solados"},
    {"id": 3, "descripcion": "Tabique de pladur 10 cm con doble placa", "unidad": "m2", "precio_unitario": 28.4, "capitulo": "Albañilería"},
    {"id": 4, "descripcion": "Pintura plástica lisa en paredes y techos", "unidad": "m2", "precio_unitario": 8.5, "capitulo": "Pintura"},
    {"id": 5, "descripcion": "Punto de luz empotrado con cableado y mecanismo", "unidad": "ud", "precio_unitario": 42.0, "capitulo": "Electricidad"},
]


def _prep():
    return preparar_catalogo(CATALOGO)


def test_similitud_partida_parecida_y_sin_relacion():
    cat = _prep()
    s_ok = similitud("Demolición de alicatado existente", "m2", cat[0])
    assert s_ok >= 0.60, s_ok
    s_solado = similitud("Solado de gres porcelánico", "m2", cat[1])
    assert s_solado >= 0.60, s_solado
    s_no = similitud("Cambiar la caldera de gas por aerotermia", "ud", cat[0])
    assert s_no == 0.0, s_no


def test_mejor_coincidencia_respeta_umbral():
    cat = _prep()
    match, score = mejor_coincidencia("Tabique de pladur 10 cm", "m2", cat, umbral=0.5)
    assert match is not None and match["id"] == 3
    assert score >= 0.5
    assert "_norm" not in match and "_tokens" not in match

    match2, score2 = mejor_coincidencia("Instalación de aerotermia con fancoils", "ud", cat, umbral=0.5)
    assert match2 is None
    assert score2 < 0.5


def test_unidad_distinta_penaliza():
    cat = _prep()
    s_misma = similitud("Punto de luz empotrado", "ud", cat[4])
    s_otra = similitud("Punto de luz empotrado", "m2", cat[4])
    assert s_misma > s_otra


def test_buscar_candidatos_ordenados():
    res = buscar_candidatos("pintura de paredes", "m2", _prep(), limit=3)
    assert res
    assert res[0]["id"] == 4
    assert res[0]["score"] >= res[-1]["score"]
    assert all(not k.startswith("_") for k in res[0])


CATALOGO_EGS = [
    {"id": 10, "descripcion": "DEMOLICIÓN", "unidad": "m3", "precio_unitario": 134.0, "capitulo": "ACTUACIONES PREVIAS"},
    {"id": 11, "descripcion": "ALICATADOS", "unidad": "m2", "precio_unitario": 29.34, "capitulo": "REVESTIMIENTOS"},
    {"id": 12, "descripcion": "SOLERÍA", "unidad": "m2", "precio_unitario": 33.54, "capitulo": "REVESTIMIENTOS"},
    {"id": 13, "descripcion": "PINTURA", "unidad": "m2", "precio_unitario": 6.2, "capitulo": "REVESTIMIENTOS"},
    {"id": 14, "descripcion": "PUNTO LUZ SENCILLO", "unidad": "ud", "precio_unitario": 28.55, "capitulo": "INSTALACIONES ELÉCTRICAS"},
]


def test_matching_catalogo_egs_nombres_cortos():
    cat = preparar_catalogo(CATALOGO_EGS)

    m, s = mejor_coincidencia("Alicatado de paredes con azulejo 30x60 cm", "m2", cat, 0.5)
    assert m and m["id"] == 11 and s >= 0.8
    # "Solado" (de la IA) debe casar con "SOLERÍA" (nombre del catálogo)
    m, s = mejor_coincidencia("Solado de gres porcelánico 60x60 cm", "m2", cat, 0.5)
    assert m and m["id"] == 12 and s >= 0.8
    m, s = mejor_coincidencia("Pintura plástica lisa en paredes y techos", "m2", cat, 0.5)
    assert m and m["id"] == 13

    # El núcleo manda: una demolición de alicatado no debe casar con ALICATADOS
    m, s = mejor_coincidencia("Demolición de alicatado existente en paredes", "m2", cat, 0.5)
    assert m is None or m["id"] == 10  # DEMOLICIÓN (y con unidad m2 quedaría revisar_unidad)
    m, s = mejor_coincidencia("Punto de agua fría y caliente para lavabo", "ud", cat, 0.5)
    assert m is None  # no debe casar con PUNTO LUZ SENCILLO
