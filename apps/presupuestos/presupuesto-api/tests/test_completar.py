from datetime import datetime, timezone
from pathlib import Path
import sys

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.calc import calcular_presupuesto  # noqa: E402
from app.complete import aplicar_completado  # noqa: E402
from app.excel_builder import construir_excel  # noqa: E402
from app.schemas import CompletarPresupuestoRequest  # noqa: E402

CATALOGO = [
    {"id": 1, "descripcion": "Tabique de pladur 10 cm con doble placa", "unidad": "m2", "precio_unitario": 28.4, "capitulo": "Albañilería"},
    {"id": 2, "descripcion": "Punto de luz empotrado con cableado y mecanismo", "unidad": "ud", "precio_unitario": 42.0, "capitulo": "Electricidad"},
    {"id": 3, "descripcion": "Demolición de alicatado existente en paredes", "unidad": "m2", "precio_unitario": 12.5, "capitulo": "Demoliciones"},
]

EXTRAIDO = {
    "cliente": {"nombre": "María López"},
    "tipo_obra": "reforma",
    "partidas": [
        {"descripcion": "Tabique de pladur 10 cm", "capitulo": "Albañilería", "unidad": "m2", "cantidad": None, "confianza": 0.9},
        {"descripcion": "Punto de luz sobre espejo", "capitulo": "Electricidad", "unidad": "m2", "cantidad": 3, "confianza": 0.9},
        {"descripcion": "Protección de pasillos con cartón", "capitulo": "Varios", "unidad": "global", "cantidad": None, "confianza": 0.8},
    ],
    "dudas": ["¿Cuántos m2 de pladur?", "¿Se incluye mampara?", "¿Cuántos puntos de luz?"],
    "avisos": ["Aviso previo"],
}

OPCIONES = {"iva_pct": 21.0, "gastos_generales_pct": 0.0, "beneficio_pct": 0.0, "match_threshold": 0.5}
FECHA = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def _lineas(res):
    return {l["numero"]: l for l in res["lineas"]}


def test_schema_completar_tolerante():
    req = CompletarPresupuestoRequest(
        actualizaciones=[
            {"numero": "1", "cantidad": "12,5", "confianza": 85, "precio_unitario": "450,50"},
        ],
        partidas_nuevas=[{"descripcion": "Mampara de cristal", "unidad": "ud", "cantidad": 1, "precio_unitario": "420"}],
        dudas_resueltas=["1", "3"],
        dudas_nuevas="¿Se pinta el techo?",
        meta=None,
        opciones=None,
    )
    assert req.actualizaciones[0].cantidad == 12.5
    assert req.actualizaciones[0].confianza == 0.85
    assert req.actualizaciones[0].precio_unitario == 450.5
    assert req.partidas_nuevas[0].precio_unitario == 420.0
    assert req.dudas_resueltas == [1, 3]
    assert req.dudas_nuevas == ["¿Se pinta el techo?"]
    assert req.meta == {}


def test_aplicar_completado_actualiza_partidas_dudas_y_avisos():
    nuevo, cambios = aplicar_completado(
        EXTRAIDO,
        actualizaciones=[
            {"numero": 1, "cantidad": 12.5, "medicion": "5 x 2,5", "confianza": 0.95, "explicacion": "medida dictada"},
            {"numero": 2, "unidad": "ud", "confianza": 0.9},
        ],
        partidas_nuevas=[{"descripcion": "Mampara de cristal templado", "capitulo": "Baño", "unidad": "ud", "cantidad": 1, "precio_unitario": 420.0}],
        dudas_resueltas=[1, 3],
        dudas_nuevas=["¿Se pinta el techo?"],
        avisos_nuevos=["Aviso previo", "Aviso nuevo"],
    )
    assert len(nuevo["partidas"]) == 4
    assert nuevo["partidas"][0]["cantidad"] == 12.5
    assert nuevo["partidas"][0]["medicion"] == "5 x 2,5"
    assert nuevo["partidas"][1]["unidad"] == "ud"
    assert nuevo["partidas"][3]["descripcion"] == "Mampara de cristal templado"
    assert nuevo["dudas"] == ["¿Se incluye mampara?", "¿Se pinta el techo?"]
    assert nuevo["avisos"] == ["Aviso previo", "Aviso nuevo"]
    assert cambios["actualizaciones_aplicadas"] == 2
    assert cambios["partidas_nuevas_anadidas"] == 1
    assert cambios["dudas_resueltas"] == [1, 3]
    assert cambios["dudas_nuevas"] == 1
    assert cambios["avisos_nuevos"] == 1
    # No modifica la entrada original
    assert EXTRAIDO["partidas"][0]["cantidad"] is None
    assert EXTRAIDO["dudas"] == ["¿Cuántos m2 de pladur?", "¿Se incluye mampara?", "¿Cuántos puntos de luz?"]


def test_aplicar_completado_numero_inexistente():
    try:
        aplicar_completado(EXTRAIDO, actualizaciones=[{"numero": 99, "cantidad": 2}])
    except ValueError as exc:
        assert "inexistente" in str(exc)
    else:
        raise AssertionError("Debía lanzar ValueError")


def test_recalculo_tras_completar():
    nuevo, _ = aplicar_completado(
        EXTRAIDO,
        actualizaciones=[
            {"numero": 1, "cantidad": 12.5, "confianza": 0.95},
            {"numero": 2, "unidad": "ud", "confianza": 0.95},
            {"numero": 3, "cantidad": 1, "precio_unitario": 450.0, "confianza": 0.9},
        ],
    )
    res = calcular_presupuesto(
        nuevo, CATALOGO, OPCIONES,
        presupuesto_id="PRES-20261222-ABC123", fecha=FECHA,
        meta={"revision": 2, "fecha_ultima_actualizacion": "2026-12-22T13:00:00+00:00"},
    )
    lineas = _lineas(res)
    # 1: ya tiene cantidad -> calculada con precio de catálogo
    assert lineas[1]["estado"] == "calculada"
    assert lineas[1]["precio_unitario"] == 28.4
    assert lineas[1]["importe"] == 355.0
    assert lineas[1]["requiere_revision"] is False
    # 2: unidad corregida a ud -> calculada con precio de catálogo
    assert lineas[2]["estado"] == "calculada"
    assert lineas[2]["precio_unitario"] == 42.0
    assert lineas[2]["importe"] == 126.0
    # 3: sin catálogo pero con precio manual -> calculada provisional
    assert lineas[3]["estado"] == "calculada"
    assert lineas[3]["precio_manual"] is True
    assert lineas[3]["precio_unitario"] == 450.0
    assert lineas[3]["importe"] == 450.0
    assert lineas[3]["requiere_revision"] is True
    assert any("manualmente" in m for m in lineas[3]["motivos"])
    assert 3 in res["lineas_pendientes"]
    assert res["resumen"]["subtotal"] == 931.0
    assert res["resumen"]["total"] == round(931.0 * 1.21, 2)


def test_precio_manual_sin_cantidad_queda_pendiente():
    extraido = {
        "cliente": {},
        "partidas": [
            {"descripcion": "Mampara de cristal templado", "unidad": "ud", "cantidad": None, "precio_unitario": 420.0},
        ],
    }
    res = calcular_presupuesto(extraido, CATALOGO, OPCIONES, presupuesto_id="PRES-20261222-ABC124", fecha=FECHA)
    linea = res["lineas"][0]
    assert linea["estado"] == "sin_cantidad"
    assert linea["precio_unitario"] == 420.0
    assert linea["precio_manual"] is True
    assert linea["importe"] is None
    assert res["resumen"]["total"] == 0.0


def test_excel_completado_muestra_revision_y_precio_manual(tmp_path):
    nuevo, _ = aplicar_completado(
        EXTRAIDO,
        actualizaciones=[
            {"numero": 1, "cantidad": 12.5, "confianza": 0.95},
            {"numero": 3, "cantidad": 1, "precio_unitario": 450.0, "confianza": 0.9},
        ],
        dudas_resueltas=[1],
        dudas_nuevas=["¿Se pinta el techo?"],
    )
    meta = {
        "revision": 2,
        "fecha_ultima_actualizacion": "2026-12-22T13:00:00+00:00",
        "completaciones": [{
            "fecha": "2026-12-22T13:00:00+00:00",
            "revision": 2,
            "actualizaciones_aplicadas": 2,
            "partidas_nuevas": 0,
            "dudas_nuevas": 1,
            "resumen": "Añadidas medidas del pladur y precio de protección.",
        }],
    }
    res = calcular_presupuesto(nuevo, CATALOGO, OPCIONES, presupuesto_id="PRES-20261222-ABC125", fecha=FECHA, meta=meta)
    res["revision"] = 2
    out = tmp_path / "completado.xlsx"
    construir_excel(res, out)

    wb = load_workbook(out)
    assert wb.sheetnames == ["TOTAL CDS", "Pendiente de revisar", "Datos extraídos"]
    datos_txt = "\n".join(str(c.value) for row in wb["Datos extraídos"].iter_rows() for c in row if c.value is not None)
    assert "Revisión" in datos_txt
    assert "Última actualización" in datos_txt
    assert "HISTORIAL DE ACTUALIZACIONES" in datos_txt
    assert "Añadidas medidas del pladur" in datos_txt
    pend_txt = "\n".join(str(c.value) for row in wb["Pendiente de revisar"].iter_rows() for c in row if c.value is not None)
    assert "Precio unitario indicado manualmente en el audio" in pend_txt
    assert "¿Se pinta el techo?" in pend_txt
    assert "¿Se incluye mampara?" in pend_txt


def test_endpoint_completar_actualiza_mismo_presupuesto(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main_mod
    from app.config import Settings

    app_settings = Settings(
        api_key="test-key",
        data_dir=tmp_path,
        database_url="postgresql://fake",
        empresa_nombre="INSTALACIONES Y OBRAS EGS",
        empresa_cif="J11968609",
    )
    app_settings.ensure_dirs()
    monkeypatch.setattr(main_mod, "get_settings", lambda: app_settings)

    extraido = {
        "cliente": {"nombre": "María López"},
        "tipo_obra": "reforma",
        "partidas": [
            {"descripcion": "Tabique de pladur 10 cm", "capitulo": "Albañilería", "unidad": "m2", "cantidad": None, "confianza": 0.9},
            {"descripcion": "Protección de pasillos con cartón", "capitulo": "Varios", "unidad": "global", "cantidad": None, "confianza": 0.8},
        ],
        "dudas": ["¿Cuántos m2 de pladur?"],
        "avisos": [],
        "estancias": ["baño"],
        "condiciones": [],
    }
    pid = "PRES-20261222-ABC999"
    payload_prev = {
        "presupuesto": extraido,
        "opciones": {"iva_pct": 21.0, "gastos_generales_pct": 0.0, "beneficio_pct": 0.0, "empresa": None, "notas": None},
        "meta": {"modelo": "deepseek/deepseek-v4.1-flash-1214", "coste_openrouter_usd": 0.01, "transcripcion_job_id": "job1"},
    }
    resultado_prev = calcular_presupuesto(
        extraido, CATALOGO,
        {"iva_pct": 21.0, "gastos_generales_pct": 0.0, "beneficio_pct": 0.0, "match_threshold": 0.5,
         "empresa": {"nombre": "INSTALACIONES Y OBRAS EGS"}, "notas": None},
        presupuesto_id=pid, fecha=FECHA, meta=payload_prev["meta"],
    )
    resultado_prev["opciones"]["match_threshold"] = 0.5
    resultado_prev["revision"] = 1
    archivo = tmp_path / "salidas" / f"{pid}.xlsx"
    construir_excel(resultado_prev, archivo)
    assert archivo.is_file()

    row = {
        "id": pid,
        "created_at": FECHA.isoformat(),
        "updated_at": FECHA.isoformat(),
        "revision": 1,
        "cliente_nombre": "María López",
        "tipo_obra": "reforma",
        "estado": "borrador",
        "feedback": None,
        "archivo": str(archivo),
        "coste_openrouter_usd": 0.01,
        "payload": payload_prev,
        "resultado": resultado_prev,
    }
    capturado = {}

    monkeypatch.setattr(main_mod.db, "get_presupuesto", lambda _pid: row if _pid == pid else None)
    monkeypatch.setattr(main_mod.db, "fetch_catalogo", lambda: CATALOGO)

    def _fake_update(**kwargs):
        capturado.update(kwargs)
        return {**row, "revision": 2, "resultado": kwargs["resultado"], "payload": kwargs["payload"],
                "archivo": kwargs["archivo"], "coste_openrouter_usd": kwargs["coste_openrouter_usd"]}

    monkeypatch.setattr(main_mod.db, "update_presupuesto", _fake_update)

    client = TestClient(main_mod.app)
    headers = {"Authorization": "Bearer test-key"}
    resp = client.post(
        f"/v1/presupuestos/{pid}/completar",
        headers=headers,
        json={
            "actualizaciones": [
                {"numero": 1, "cantidad": 10, "medicion": "5 x 2", "confianza": 0.95, "explicacion": "medida dictada"},
                {"numero": 2, "cantidad": 1, "precio_unitario": 100, "confianza": 0.9},
            ],
            "partidas_nuevas": [],
            "dudas_resueltas": [1],
            "dudas_nuevas": [],
            "avisos_nuevos": [],
            "resumen_actualizacion": "Completadas las dos partidas.",
            "meta": {"transcripcion_job_id": "job2", "modelo": "deepseek/deepseek-v4.1-flash-1214",
                     "coste_openrouter_usd": 0.002, "proveedor_openrouter": "Morph", "chat_id": 42},
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["presupuesto_id"] == pid
    assert data["revision"] == 2
    lineas = {l["numero"]: l for l in data["lineas"]}
    assert lineas[1]["estado"] == "calculada" and lineas[1]["importe"] == 284.0
    assert lineas[2]["estado"] == "calculada" and lineas[2]["precio_manual"] is True
    assert data["resumen"]["total"] == round((284.0 + 100.0) * 1.21, 2)
    assert data["actualizacion"]["actualizaciones_aplicadas"] == 2
    assert data["dudas"] == []
    assert data["archivo_url"] == f"/v1/presupuestos/{pid}/excel"

    assert capturado["presupuesto_id"] == pid
    assert capturado["coste_openrouter_usd"] == 0.012
    assert capturado["payload"]["meta"]["revision"] == 2
    assert capturado["payload"]["meta"]["completaciones"][0]["transcripcion_job_id"] == "job2"
    assert len(capturado["payload"]["presupuesto"]["partidas"]) == 2

    wb = load_workbook(archivo)
    datos_txt = "\n".join(str(c.value) for r in wb["Datos extraídos"].iter_rows() for c in r if c.value is not None)
    assert "Revisión" in datos_txt
    assert "Completadas las dos partidas." in datos_txt
    assert not list((tmp_path / "salidas").glob("*.tmp.xlsx"))
    assert not list((tmp_path / "salidas").glob("*.bak"))
