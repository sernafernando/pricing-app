"""Verifier A1 after #2626: the load itself sets a fix's `estado` (`overrides.aplicar_en_carga` re-applies a 'revisar'
fix whose line still matches, or flags one 'revisar'); that is not a manual edit and must not block `--restaurar`. A
round trip with no edits is exact, and a real edit after the apply is still caught. Invented data, the world of
`test_operaciones_vivo_postgres`."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.venta_fuera_pdf import VentaFueraLineaOverride
from app.scripts import cargar_ventas_fuera_gbp as script
from tests.scripts.test_cargar_ventas_fuera_gbp_postgres import _pdf
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_gbp.test_operaciones_vivo_postgres import (
    DESDE,
    HASTA,
    NB,
    STUBS,
    TABLAS_VIVO,
    _doc,
    _run,
    sesion,
)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_restaurar_estado", TABLAS_VIVO, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    yield from sesion(engine)


@pytest.fixture(autouse=True)
def vivo_apagado(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", False)


def _ajuste_revisar(engine: Engine, numero: int) -> None:
    """A GBP document, its PDF operation and a fix (id 40, cost 1000) left 'revisar' on the PDF line, which still
    matches the GBP line: the load re-applies it ('aplicado')."""
    _doc(engine, [{"item": NB}], numero=numero)
    _pdf(engine, 90, numero)
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (id, empresa, tipo, letra, punto_venta, numero, renglon,"
        " costo_unitario, articulo, cantidad, precio, estado) VALUES (40, 'GRUPO GAUSS SRL', 'Fc', 'A', 3, :n, 1,"
        " 1000, 'Notebook', 1, 100000, 'revisar')",
        n=numero,
    )


def _foto(db: Session) -> dict[str, list[dict[str, Any]]]:
    """Every row of the operations, their lines and the fixes, in id order."""
    db.expire_all()
    return {
        tabla: [dict(fila) for fila in db.execute(text(f"SELECT * FROM {tabla} ORDER BY id")).mappings()]
        for tabla in ("ventas_fuera_operaciones", "ventas_fuera_operacion_lineas", "ventas_fuera_linea_overrides")
    }


def test_a_revisar_fix_the_load_reapplies_does_not_block_the_restore(engine: Engine, db: Session) -> None:
    """A1: the estado the load wrote ('revisar' -> 'aplicado') is the load's, not an edit."""
    _ajuste_revisar(engine, 9100)
    script.aplicar(db, DESDE, HASTA)
    db.expire_all()
    override = db.get(VentaFueraLineaOverride, 40)
    assert (override.origen, override.estado) == ("gbp", "aplicado")

    script.restaurar(db)

    db.expire_all()
    override = db.get(VentaFueraLineaOverride, 40)
    assert (override.origen, override.estado, override.costo_unitario) == ("pdf", "revisar", Decimal("1000"))


def test_a_round_trip_with_no_edits_is_exact(engine: Engine, db: Session) -> None:
    """aplicar -> restaurar with nobody touching anything gives back every operation, line and fix as before."""
    _ajuste_revisar(engine, 9200)
    _pdf(engine, 91, 9201)  # a PDF document GBP does not hold
    antes = _foto(db)

    script.aplicar(db, DESDE, HASTA)
    script.restaurar(db)

    assert _foto(db) == antes


def test_a_real_edit_after_the_apply_is_still_caught(engine: Engine, db: Session, capsys) -> None:
    """The A1 fix ignores only the load's estado: a cost typed on the carried fix still blocks the restore."""
    _ajuste_revisar(engine, 9300)
    script.aplicar(db, DESDE, HASTA)
    _run(engine, "UPDATE ventas_fuera_linea_overrides SET costo_unitario = 2500 WHERE id = 40")

    with pytest.raises(SystemExit, match="--descartar-ajustes-gbp"):
        script.restaurar(db)
    db.rollback()
    assert "editado después de aplicar: Fc A 0003-00009300 renglón 1 (id 40)" in capsys.readouterr().out
