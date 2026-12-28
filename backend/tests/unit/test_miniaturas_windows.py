"""The Windows version an image writes: the one the product's GBP title says, or none."""

import pytest

from app.services.producto_specs.normalize import windows_version


@pytest.mark.parametrize(
    ("titulo", "version"),
    [
        ('NB HP 250 G8 I5 8GB 15" W10H', "10"),
        ("NB HP 250 W10 PRO", "10"),
        ("NB HP 250 W11P 1Y (3377-WP)", "11"),
        ("NB HP 250 WINDOWS 11 HOME", "11"),
        ("NB HP 250 WIN 10", "10"),
        ("NB LENOVO V15 FHD WH (7425)", None),
        ("NB HP 250 W10P UPGRADE W11P", None),
        ("NB HP 250 FDOS", None),
        ("CARGADOR W100", None),
        (None, None),
    ],
)
def test_windows_version(titulo, version):
    assert windows_version(titulo) == version
