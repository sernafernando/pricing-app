"""Verifier probes of PR #2626 (incident 11/12), kept as regression tests: the restore never loses an edit made after
the apply, a repeated apply never leaves a period without sales, a manual fix follows its document across empresa
labels, one document is never stored twice under two labels, and two salesmen with the same name never merge. Invented
data, the world of `test_operaciones_vivo_postgres`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.venta_fuera_pdf import VentaFueraGbpRespaldo, VentaFueraLineaOverride, VentaFueraOperacion
from app.scripts import cargar_ventas_fuera_gbp as script
from app.services.ventas_fuera_gbp import vigencia
from app.services.ventas_fuera_gbp.vendedores import con_vendedor
from tests.scripts.test_cargar_ventas_fuera_gbp_postgres import _contadas, _pdf
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_gbp.test_operaciones_vivo_postgres import (
    NB,
    STUBS,
    TABLAS_VIVO,
    VENDEDOR,
    _doc,
    _run,
    sesion,
)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_probe_2626", TABLAS_VIVO, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    yield from sesion(engine)


@pytest.fixture(autouse=True)
def vivo_apagado(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", False)


def _con_ajuste(engine: Engine, numero: int, *, empresa: str = "GRUPO GAUSS SRL") -> None:
    """A GBP document, its PDF operation under `empresa` and a manual cost fix (id 40, 1000) on the PDF line."""
    _doc(engine, [{"item": NB}], numero=numero)
    _pdf(engine, 80, numero, empresa=empresa)
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (id, empresa, tipo, letra, punto_venta, numero, renglon,"
        " costo_unitario, articulo, cantidad, precio, estado) VALUES (40, :e, 'Fc', 'A', 3, :n, 1, 1000, 'Notebook',"
        " 1, 100000, 'aplicado')",
        e=empresa,
        n=numero,
    )


def _ajuste(db: Session) -> tuple[str, str, Decimal]:
    db.expire_all()
    override = db.get(VentaFueraLineaOverride, 40)
    return override.origen, override.empresa, override.costo_unitario


def test_s6_an_edit_made_after_the_apply_is_never_silently_reverted(engine: Engine, db: Session, capsys) -> None:
    """S6 (verifier): the apply carries fix 40 onto the GBP line (same row, same id); an edit of it afterwards is not
    in the backup. The restore lists it and refuses; with `--descartar-ajustes-gbp` it saves the edited row in the
    backup first and puts the fix back as it was before the apply."""
    _con_ajuste(engine, 8100)
    respaldo_id = script.aplicar(db, *_rango())
    assert _ajuste(db)[0] == "gbp"
    _run(engine, "UPDATE ventas_fuera_linea_overrides SET costo_unitario = 2000, updated_at = now() WHERE id = 40")

    with pytest.raises(SystemExit, match="--descartar-ajustes-gbp"):
        script.restaurar(db)
    db.rollback()
    assert "Fc A 0003-00008100 renglón 1 (id 40)" in capsys.readouterr().out
    assert _ajuste(db) == ("gbp", "GRUPO GAUSS SRL", Decimal("2000"))  # nothing restored

    script.restaurar(db, descartar_ajustes_gbp=True)

    assert _ajuste(db) == ("pdf", "GRUPO GAUSS SRL", Decimal("1000"))
    guardados = db.get(VentaFueraGbpRespaldo, respaldo_id).datos["ajustes_gbp_descartados"]
    assert [(o["id"], Decimal(o["costo_unitario"])) for o in guardados] == [(40, Decimal("2000"))]


def test_s6_a_carried_fix_deleted_after_the_apply_is_listed_too(engine: Engine, db: Session, capsys) -> None:
    """S6 (verifier): deleting the carried fix is a change after the apply too; the restore would bring it back."""
    _con_ajuste(engine, 8200)
    respaldo_id = script.aplicar(db, *_rango())
    _run(engine, "DELETE FROM ventas_fuera_linea_overrides WHERE id = 40")

    with pytest.raises(SystemExit, match="--descartar-ajustes-gbp"):
        script.restaurar(db)
    db.rollback()
    assert "borrado después de aplicar: Fc A 0003-00008200 renglón 1 (id 40)" in capsys.readouterr().out

    script.restaurar(db, descartar_ajustes_gbp=True)

    assert _ajuste(db) == ("pdf", "GRUPO GAUSS SRL", Decimal("1000"))
    assert db.get(VentaFueraGbpRespaldo, respaldo_id).datos["ajustes_gbp_borrados"] == [40]


def test_s6_double_apply_then_restore_never_leaves_the_board_empty(engine: Engine, db: Session) -> None:
    """S6 (verifier): a second `--aplicar` while one is applied and not restored is refused (its backup would hold the
    GBP state, and the marker, min of the open backups, would outlive the restore). One restore gives back the board
    as it was before the first apply, and no marker is left."""
    _doc(engine, [{"item": NB}], numero=8300)
    _pdf(engine, 83, 8300)
    _pdf(engine, 84, 8301)
    antes = _contadas(db)
    assert antes == [("pdf", 8300), ("pdf", 8301)]

    script.aplicar(db, *_rango())
    with pytest.raises(SystemExit, match="already applied"):
        script.aplicar(db, *_rango())
    db.rollback()
    assert len(db.scalars(select(VentaFueraGbpRespaldo)).all()) == 1

    script.restaurar(db)

    assert _contadas(db) == antes != []
    assert vigencia.gbp_desde(db) is None


def test_s2_a_manual_fix_follows_its_document_across_empresa_labels(engine: Engine, db: Session) -> None:
    """S2: the identity has no empresa; a fix of the PDF line under another label moves onto the GBP line."""
    _con_ajuste(engine, 8400, empresa="PASTORIZA EJEMPLO")

    script.aplicar(db, *_rango())

    assert _ajuste(db) == ("gbp", "GRUPO GAUSS SRL", Decimal("1000"))
    script.restaurar(db)
    assert _ajuste(db) == ("pdf", "PASTORIZA EJEMPLO", Decimal("1000"))


def test_s1_the_database_refuses_one_document_under_two_labels_with_the_same_origen(engine: Engine) -> None:
    """S1: owner, "document identity (tipo + pto vta + número) is THE key; empresa label must never split a document"."""
    _pdf(engine, 85, 8500, empresa="GRUPO GAUSS SRL")

    with pytest.raises(IntegrityError, match="uq_ventas_fuera_operaciones_doc"):
        _pdf(engine, 86, 8500, empresa="PASTORIZA EJEMPLO")


def test_two_salesmen_with_the_same_name_never_merge(engine: Engine, db: Session) -> None:
    """Verifier advisory: the seller a sale counts under is the GBP salesman (`sm_id`); two salesmen GBP names alike
    stay two sellers (the label carries the id), one named uniquely keeps its plain name."""
    _run(engine, "INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, 991, 'Carla Ejemplo Vendedora')")
    _run(engine, "INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, 992, 'Bruno Unico Ejemplo')")
    _doc(engine, [{"item": NB}], numero=8600)
    _doc(engine, [{"item": NB}], numero=8601, sm=991)
    _doc(engine, [{"item": NB}], numero=8602, sm=992)
    script.aplicar(db, *_rango())

    op = VentaFueraOperacion.__table__
    desde, vendedor = con_vendedor(op, op)
    vendedores = sorted(set(db.scalars(select(vendedor).select_from(desde).where(op.c.origen == "gbp"))))

    assert vendedores == [
        "Bruno Unico Ejemplo",
        f"Carla Ejemplo Vendedora ({VENDEDOR})",
        "Carla Ejemplo Vendedora (991)",
    ]


def _rango() -> tuple[date, date]:
    from tests.services.ventas_fuera_gbp.test_operaciones_vivo_postgres import DESDE, HASTA

    return DESDE, HASTA
