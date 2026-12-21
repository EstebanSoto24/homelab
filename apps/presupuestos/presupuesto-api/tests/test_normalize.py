import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.normalize import format_eur, money, norm_text, norm_unit, parse_number  # noqa: E402


def test_norm_text():
    assert norm_text("  Solado de Gres Porcelánico 60x60  ") == "solado de gres porcelanico 60x60"
    assert norm_text("Demolición / Alicatado (m²)") == "demolicion alicatado m2"
    assert norm_text(None) == ""


def test_norm_unit():
    assert norm_unit("M²") == "m2"
    assert norm_unit("m2") == "m2"
    assert norm_unit("Metros cuadrados") == "m2"
    assert norm_unit("UD.") == "ud"
    assert norm_unit("uds") == "ud"
    assert norm_unit("ml") == "ml"
    assert norm_unit("Metro lineal") == "ml"
    assert norm_unit("m3") == "m3"
    assert norm_unit("") is None
    assert norm_unit(None) is None


def test_parse_number_spanish_and_english():
    assert parse_number("1.234,56") == 1234.56
    assert parse_number("1.234,56 €") == 1234.56
    assert parse_number("12,5") == 12.5
    assert parse_number("12,5 m2") == 12.5
    assert parse_number("1,234.56") == 1234.56
    assert parse_number("1.234") == 1234
    assert parse_number("0.5") == 0.5
    assert parse_number("1.234.567") == 1234567
    assert parse_number("(12,50)") == -12.5
    assert parse_number(42) == 42.0
    assert parse_number("abc") is None
    assert parse_number(None) is None
    assert parse_number(True) is None


def test_money_and_format():
    assert str(money(1234.5)) == "1234.50"
    assert str(money("10.005")) == "10.01"
    assert format_eur(1234.5) == "1.234,50 €"
    assert format_eur(0) == "0,00 €"
