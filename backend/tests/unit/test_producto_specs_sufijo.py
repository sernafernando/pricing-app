"""What the end of a notebook variant's code says (abm-variantes S2, S4): RAM, disk and Windows, never guessed."""

import pytest

from app.services.producto_specs.familias import leer_sufijo

HOME = {"so_nombre": "Windows", "so_edicion": "Home"}
PRO = {"so_nombre": "Windows", "so_edicion": "Pro"}


@pytest.mark.parametrize(
    ("sufijo", "dice"),
    [
        ("WH", HOME),
        ("WP", PRO),
        ("16", {"ram_gb": 16}),
        ("40WP", {"ram_gb": 40, **PRO}),
        ("1T", {"disco_gb": 1024}),
        ("1twh", {"disco_gb": 1024, **HOME}),
        ("321T", {"ram_gb": 32, "disco_gb": 1024}),
        ("641TWP", {"ram_gb": 64, "disco_gb": 1024, **PRO}),
        ("512G", {"disco_gb": 512}),
        ("512WH", {"disco_gb": 512, **HOME}),
        ("16512GWH", {"ram_gb": 16, "disco_gb": 512, **HOME}),
    ],
)
def test_a_known_suffix_names_only_what_it_says(sufijo, dice):
    assert leer_sufijo(sufijo) == dice


@pytest.mark.parametrize("sufijo", ["", "8", "OB", "ADP", "2T", "W", "WH1T", "16-WH", "1TX", "128"])
def test_an_unknown_suffix_is_not_guessed(sufijo):
    assert leer_sufijo(sufijo) is None
