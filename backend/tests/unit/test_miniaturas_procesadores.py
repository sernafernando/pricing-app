"""Which processor data contradict each other, so that an image never carries another processor's logo."""

import pytest

from app.services.miniaturas.procesadores import archivo_de_fabrica, contradiccion


@pytest.mark.parametrize(
    ("marca", "linea", "modelo", "dice"),
    [
        ("Intel", "Ryzen 3", "7330U", "Intel con Ryzen 3"),
        ("AMD", "Core i5", "4050", "AMD con Core i5"),
        ("Apple", "Ryzen 7", "5700U", "Apple con Ryzen 7"),
        ("Intel", "Core i5", "120U", "Core i5 con modelo 120U"),
        ("Intel", "Core i7", "240H", "Core i7 con modelo 240H"),
        ("Intel", "Core i5", "225U", "Core i5 con modelo 225U"),
        ("Intel", "Core 5", "225U", "Core 5 con modelo 225U"),
        ("Intel", "Core 7", "258V", "Core 7 con modelo 258V"),
        ("Intel", "Core Ultra 5", "120U", "Core Ultra 5 con modelo 120U"),
        ("Intel", "Core i3", "N355", "Core i3 con modelo N355"),
        ("Intel", "Core 3", "N305", "Core 3 con modelo N305"),
        ("AMD", "Ryzen 9", "370HX", "Ryzen 9 con modelo 370HX"),
        ("AMD", "Ryzen 7", "350", "Ryzen 7 con modelo 350"),
        ("AMD", "Ryzen 5", "13420H", "Ryzen 5 con modelo 13420H"),
    ],
)
def test_contradictions(marca, linea, modelo, dice):
    assert contradiccion(marca, linea, modelo) == dice


@pytest.mark.parametrize(
    ("marca", "linea", "modelo"),
    [
        ("AMD", "Ryzen 5", "230"),
        ("AMD", "Ryzen 7", "155"),
        ("AMD", "Ryzen 7", "8845HS"),
        ("AMD", "Ryzen 9", "9955HX"),
        ("AMD", "Ryzen AI 9", "370HX"),
        ("Intel", "Core i5", "10210U"),
        ("Intel", "Core i5", "4050"),
        ("Intel", "Core i3", "1005G1"),
        ("Intel", "Core i3", "N305"),
        ("Intel", "Core i9", "13980HX"),
        ("Intel", "Core 3", "N355"),
        ("Intel", "Core 3", "100U"),
        ("Intel", "Core 5", "210H"),
        ("Intel", "Core 7", "150U"),
        ("Intel", "Core 7", "350"),
        ("Intel", "Core Ultra 5", "225U"),
        ("Intel", "Core Ultra 9", "275HX"),
        ("Intel", "Core Ultra 7", "270HX"),
        ("Intel", "Celeron", "N4500"),
        ("Apple", "A18", "A18 Pro"),
        ("AMD", "A9", "9425"),
        ("AMD", "A10", "9600P"),
        ("Intel", "m3", "8100Y"),
        ("Qualcomm", "Snapdragon X Elite", None),
        (None, "Ryzen 5", None),
        ("Intel", None, "N100"),
        ("AMD", "Something new", "1"),
    ],
)
def test_what_is_right_or_unknown_is_not_a_contradiction(marca, linea, modelo):
    assert contradiccion(marca, linea, modelo) is None


def test_the_file_of_a_line():
    nombres = {linea: archivo_de_fabrica(linea) for linea in ("Core Ultra 5", "Ryzen  AI Max+", "../../x")}
    assert nombres == {
        "Core Ultra 5": "fabrica/core-ultra-5.png",
        "Ryzen  AI Max+": "fabrica/ryzen-ai-max-plus.png",
        "../../x": "fabrica/x.png",
    }
