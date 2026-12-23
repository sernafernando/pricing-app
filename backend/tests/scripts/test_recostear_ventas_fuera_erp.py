"""vpf-costo-d-erp: the recompute command reports by default and only writes with --aplicar and a backup."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.scripts import recostear_ventas_fuera_erp as script
from app.services import costo_d
from app.services.ventas_fuera_pdf.costo_erp import Recosteo


def _cambio(antes: str, despues: str, precio: str, item_id=701) -> Recosteo:
    return Recosteo(1, date(2026, 10, 5), item_id, Decimal("1"), Decimal(precio), Decimal(antes), Decimal(despues))


class _Sesion(SimpleNamespace):
    """A session with no Costo D version loaded: `costo_d.Factores` reads none, every date takes the default 6.5%."""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, *_args, **_kwargs):
        return SimpleNamespace(all=lambda: [])


def test_the_impact_table_counts_lines_costo_d_and_negative_margins() -> None:
    texto = script.resumen(
        [_cambio("1000", "900", "1050"), _cambio("7", "0", "10", item_id=None)], costo_d.Factores(_Sesion())
    )

    assert texto.splitlines() == [
        "lineas que cambian: 2 (con producto, se encolan en sell_dirty: 1)",
        "Costo D: 1,072.46 -> 958.50 (-113.96)",
        "lineas con margen negativo: 1 -> 0",
    ]


def test_aplicar_without_backup_is_refused_before_touching_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(script, "SessionLocal", lambda: pytest.fail("no session without --backup"))

    with pytest.raises(SystemExit):
        script.main(["--aplicar"])


def test_aplicar_backs_up_the_same_changes_it_writes_in_one_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path, capsys: pytest.CaptureFixture
) -> None:
    llamadas = []
    cambios = [_cambio("1000", "900", "1050")]

    def recostear(db, desde, hasta, aplicar=False, respaldo=None):
        llamadas.append(aplicar)
        respaldo(cambios)
        return cambios

    monkeypatch.setattr(script, "SessionLocal", _Sesion)
    monkeypatch.setattr(script, "recostear", recostear)
    backup = tmp_path / "backup.json"

    script.main(["--aplicar", "--backup", str(backup)])

    assert llamadas == [True]
    assert json.loads(backup.read_text()) == [{"id": 1, "precio_costo": "1000"}]
    assert "written: 1 lines" in capsys.readouterr().out


def test_an_existing_backup_file_is_never_overwritten(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(script, "SessionLocal", lambda: pytest.fail("no session over an existing backup"))
    backup = tmp_path / "backup.json"
    backup.write_text("previous")

    with pytest.raises(SystemExit):
        script.main(["--aplicar", "--backup", str(backup)])

    assert backup.read_text() == "previous"


def test_by_default_it_is_a_dry_run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    llamadas = []

    monkeypatch.setattr(script, "SessionLocal", _Sesion)
    monkeypatch.setattr(
        script,
        "recostear",
        lambda db, desde, hasta, aplicar=False, respaldo=None: (
            llamadas.append(aplicar) or [_cambio("1000", "900", "1050")]
        ),
    )

    script.main(["--desde", "2026-11-01"])

    assert llamadas == [False]
    assert "dry run: nothing written" in capsys.readouterr().out


def test_descuentos_recomputes_only_the_discount_items_lines_and_reports_them_per_item(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """#2483 follow-up (owner 09/12: a Tienda Nube discount "no tiene costo"): `--descuentos` narrows the dry run to
    the `DESCUENTOS_SIN_COSTO` items' lines, whose old placeholder cost (negative on a -1 discount) becomes 0."""
    pedidos = []

    def recostear(db, desde, hasta, aplicar=False, respaldo=None, *, items=None):
        pedidos.append((aplicar, items))
        return [_cambio("-797.86", "0", "-40000", item_id=2954), _cambio("-30.00", "0", "-900", item_id=2954)]

    monkeypatch.setattr(script, "SessionLocal", _Sesion)
    monkeypatch.setattr(script, "recostear", recostear)

    script.main(["--descuentos"])

    assert pedidos == [(False, [2954, 2956, 3082, 4708, 4709])]
    salida = capsys.readouterr().out.splitlines()
    assert "item 2954: 2 lineas, precio_costo -827.86 -> 0.00" in salida
    assert "dry run: nothing written" in salida


def test_restaurar_writes_the_backup_file_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path, capsys: pytest.CaptureFixture
) -> None:
    backup = tmp_path / "backup.json"
    backup.write_text(json.dumps([{"id": 11, "precio_costo": "-750.00"}]))
    restaurados = []
    monkeypatch.setattr(script, "SessionLocal", _Sesion)
    monkeypatch.setattr(script, "restaurar", lambda db, filas: restaurados.append(filas) or len(filas))
    monkeypatch.setattr(script, "recostear", lambda *a, **k: pytest.fail("--restaurar never recomputes"))

    script.main(["--restaurar", str(backup)])

    assert restaurados == [[{"id": 11, "precio_costo": "-750.00"}]]
    assert f"restored: 1 lines from {backup}" in capsys.readouterr().out


def test_restaurar_takes_no_other_option(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(script, "SessionLocal", lambda: pytest.fail("no session on a refused call"))

    with pytest.raises(SystemExit):
        script.main(["--restaurar", str(tmp_path / "b.json"), "--aplicar", "--backup", str(tmp_path / "c.json")])


def test_restaurar_refuses_a_backup_option_too(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(script, "SessionLocal", lambda: pytest.fail("no session on a refused call"))

    with pytest.raises(SystemExit):
        script.main(["--restaurar", str(tmp_path / "b.json"), "--backup", str(tmp_path / "c.json")])


def test_envios_dry_run_recomputes_only_the_shipping_lines_and_reports_the_carrier_cost(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """Owner 09/12: a TN shipping line costs what the carrier charges (`envios.costear_envios`). `--envios` reports
    the changed lines and their cost before -> after AS IS (no Costo D factor), and how many end unknown (0)."""
    pedidos = []

    def costear_envios(db, operacion_ids=None, desde=None, hasta=None, *, aplicar=False, respaldo=None):
        pedidos.append((desde, hasta, aplicar))
        return [_cambio("5500", "6000", "9000", item_id=2953), _cambio("795.75", "0", "5000", item_id=460)]

    monkeypatch.setattr(script, "SessionLocal", _Sesion)
    monkeypatch.setattr(script, "costear_envios", costear_envios)
    monkeypatch.setattr(script, "recostear", lambda *a, **k: pytest.fail("--envios never runs the ERP recompute"))

    script.main(["--envios", "--desde", "2026-11-01"])

    assert pedidos == [(date(2026, 11, 1), None, False)]
    pedidos.clear()
    capsys.readouterr()
    script.main(["--envios", "--hasta", "2026-11-30"])
    assert pedidos == [(None, date(2026, 11, 30), False)]
    salida = capsys.readouterr().out.splitlines()
    assert salida == [
        "lineas de envio que cambian: 2",
        "costo de envio: 6,295.75 -> 6,000.00 (-295.75)",
        "quedan sin costo (desconocido, 0): 1",
        "dry run: nothing written",
    ]


def test_envios_aplicar_backs_up_the_same_changes_it_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path, capsys: pytest.CaptureFixture
) -> None:
    cambios = [_cambio("5500", "6000", "9000", item_id=2953)]

    def costear_envios(db, operacion_ids=None, desde=None, hasta=None, *, aplicar=False, respaldo=None):
        assert aplicar
        respaldo(cambios)
        return cambios

    monkeypatch.setattr(script, "SessionLocal", _Sesion)
    monkeypatch.setattr(script, "costear_envios", costear_envios)
    backup = tmp_path / "backup.json"

    script.main(["--envios", "--aplicar", "--backup", str(backup)])

    assert json.loads(backup.read_text()) == [{"id": 1, "precio_costo": "5500"}]
    assert "written: 1 lines" in capsys.readouterr().out


def test_envios_and_descuentos_do_not_go_together(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(script, "SessionLocal", lambda: pytest.fail("no session"))

    with pytest.raises(SystemExit):
        script.main(["--envios", "--descuentos"])
