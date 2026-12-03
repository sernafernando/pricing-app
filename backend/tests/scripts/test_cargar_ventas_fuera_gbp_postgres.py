"""Backfill of the live ventas por fuera (`app/scripts/cargar_ventas_fuera_gbp.py`, live-GBP slice 3, owner
L0212-gbp-9 e). Dry-run by default: nothing is written. `--aplicar` backs up the PDF operations of the range, loads the
GBP documents and retires the PDF operations GBP does not hold (owner a: VENDEDOR TN is not por fuera), with the
live load off; `--restaurar` undoes it from the backup table. Invented data, the world of `test_operaciones_vivo_postgres`."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.venta_fuera_pdf import VentaFueraGbpRespaldo, VentaFueraLineaOverride, VentaFueraOperacion
from app.scripts import cargar_ventas_fuera_gbp as script
from app.services.ventas_fuera_gbp import operaciones as vivo
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_gbp.test_operaciones_vivo_postgres import (
    DESDE,
    HASTA,
    MOUSE,
    NB,
    NB_ARS,
    STUBS,
    TABLAS_VIVO,
    _doc,
    _run,
    sesion,
)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_vivo_backfill", TABLAS_VIVO, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    yield from sesion(engine)


@pytest.fixture
def vivo_apagado(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", False)


def _pdf_tn(engine: Engine) -> None:
    """A PDF operation of VENDEDOR TN in October: the PDF counted it, the por fuera scope does not."""
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (1, 'GRUPO GAUSS SRL', '2026-10-01', '2026-10-31', 1, 0, '[]')",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (500, 1, 'GRUPO GAUSS SRL',"
        " 'VENDEDOR TN', 'Cliente TN', 'Fc', 'B', 3, 9001, '2026-10-07', 1210, 0, 1000, 0)",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (id, operacion_id, renglon, articulo, cantidad, moneda, precio,"
        " precio_costo, precio_costo_pp) VALUES (900, 500, 1, 'Algo', 1, 'ARS', 1000, 400, 0)",
    )


def _origenes(db: Session) -> list[tuple[str, str]]:
    db.expire_all()
    return sorted((op.origen, op.vendedor) for op in db.scalars(select(VentaFueraOperacion)))


def test_the_dry_run_compares_with_the_board_and_writes_nothing(engine: Engine, db: Session, capsys) -> None:
    _pdf_tn(engine)
    _doc(engine, [{"item": NB, "qty": "2", "precio": "30000"}, {"item": None, "precio": "500", "desc": "Servicio"}])

    plan = vivo.planificar(db, DESDE, HASTA)
    comparacion = script.comparar(db, plan, DESDE, HASTA)
    script.imprimir(db, plan, DESDE, HASTA)

    tablero, en_vivo = (
        comparacion.tablero[("2026-10", "VENDEDOR TN")],
        comparacion.vivo[("2026-10", "Carla Ejemplo Vendedora")],
    )
    assert (tablero.documentos, tablero.venta_sin_iva, tablero.costo_d) == (1, Decimal("1000"), Decimal("426.000"))
    assert (en_vivo.documentos, en_vivo.unidades, en_vivo.venta_sin_iva) == (1, Decimal("3"), Decimal("60500"))
    assert en_vivo.costo_d == 2 * NB_ARS * Decimal("1.065")
    assert (tablero.total_gauss, en_vivo.total_gauss) == (Decimal("574.000"), Decimal("60000") - en_vivo.costo_d)
    salida = capsys.readouterr().out
    assert "PDF operations to retire (outside the por fuera scope): 1, 1,000.00 sin IVA" in salida
    assert _origenes(db) == [("pdf", "VENDEDOR TN")]


def test_apply_backs_up_in_a_table_loads_and_retires_and_restore_undoes_it(
    engine: Engine, db: Session, vivo_apagado: None
) -> None:
    """Verify FAIL-1: the backup is a row of `ventas_fuera_gbp_respaldos` written in the apply's own transaction (it
    is also the marker that lets the worker take over PDF operations); `--restaurar` finds it with no file, removes
    every GBP operation from the backup's start (also the ones the worker loaded after it) and marks it restored."""
    _pdf_tn(engine)
    _doc(engine, [{"item": NB}])

    respaldo_id = script.aplicar(db, DESDE, HASTA)

    assert _origenes(db) == [("gbp", "Carla Ejemplo Vendedora")]
    respaldo = db.get(VentaFueraGbpRespaldo, respaldo_id)
    assert respaldo.aplicado_at is not None and respaldo.restaurado_at is None
    assert [op["vendedor"] for op in respaldo.datos["operaciones"]] == ["VENDEDOR TN"]
    _doc(engine, [{"item": NB}], dia=datetime(2026, 11, 3, 9))
    vivo.aplicar(db, vivo.planificar(db, HASTA, HASTA.replace(month=11, day=5)), HASTA, HASTA.replace(month=11, day=5))
    db.commit()

    script.restaurar(db)

    assert _origenes(db) == [("pdf", "VENDEDOR TN")]
    db.expire_all()
    (op,) = db.scalars(select(VentaFueraOperacion)).all()
    assert (op.id, [ln.id for ln in op.lineas], op.lineas[0].precio_costo) == (500, [900], Decimal("400.00"))
    assert db.get(VentaFueraGbpRespaldo, respaldo_id).restaurado_at is not None
    with pytest.raises(SystemExit, match="no applied backup"):
        script.restaurar(db)


def test_apply_refuses_while_the_live_load_is_on(engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify FAIL-1: the worker and the apply must not write the same documents at once; turn the flag off first."""
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", True)
    _pdf_tn(engine)
    _doc(engine, [{"item": NB}])

    with pytest.raises(SystemExit, match="VENTAS_FUERA_GBP_VIVO_ENABLED"):
        script.aplicar(db, DESDE, HASTA)

    assert _origenes(db) == [("pdf", "VENDEDOR TN")]
    assert db.scalars(select(VentaFueraGbpRespaldo)).all() == []


def test_restore_refuses_while_the_live_load_is_on(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GGA 2: the worker would load the GBP operations again within 5 minutes and undo the rollback."""
    _pdf_tn(engine)
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", False)
    script.aplicar(db, DESDE, HASTA)
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", True)

    with pytest.raises(SystemExit, match="VENTAS_FUERA_GBP_VIVO_ENABLED"):
        script.restaurar(db)

    assert _origenes(db) == []


def test_restore_puts_back_the_manual_fixes_the_load_moved(engine: Engine, db: Session, vivo_apagado: None) -> None:
    """GGA 3: the load moves a PDF operation's manual fix onto its GBP line; the backup keeps the fix as it was and
    the rollback puts it back."""
    _doc(engine, [{"item": MOUSE, "precio": "9000"}, {"item": NB}], numero=4500)
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (1, 'GRUPO GAUSS SRL', '2026-10-01', '2026-10-31', 1, 0, '[]')",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (1, 1, 'GRUPO GAUSS SRL',"
        " 'Carla Ejempl', 'Cliente Ejemplo SA', 'Fc', 'A', 3, 4500, '2026-10-05', 1, 0, 1, 0)",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, codigo, articulo, cantidad, moneda,"
        " precio, precio_costo, precio_costo_pp, item_id) VALUES (1, 7, NULL, 'Notebook', 1, 'ARS', 100000, 0, 0, :nb)",
        nb=NB,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (id, empresa, tipo, letra, punto_venta, numero, renglon,"
        " costo_unitario, articulo, cantidad, precio, estado) VALUES (40, 'GRUPO GAUSS SRL', 'Fc', 'A', 3, 4500, 7,"
        " 1000, 'Notebook', 1, 100000, 'aplicado')",
    )

    script.aplicar(db, DESDE, HASTA)
    db.expire_all()
    assert db.get(VentaFueraLineaOverride, 40).renglon == 2

    script.restaurar(db)

    db.expire_all()
    override = db.get(VentaFueraLineaOverride, 40)
    assert (override.renglon, override.articulo, override.precio) == (7, "Notebook", Decimal("100000.00"))


def test_a_pdf_operation_of_a_document_left_out_by_a_check_is_not_retired(engine: Engine, db: Session) -> None:
    """GGA: only documents GBP does not hold in the por fuera scope are retired; one GBP holds but a check left out
    (here NO_CUADRA) keeps its PDF operation, so the sale does not vanish from the board."""
    _doc(engine, [{"item": NB}], numero=9001, subtotal="1")
    _run(engine, "UPDATE tb_commercial_transactions SET ct_kindof = 'B'")
    _pdf_tn(engine)

    plan = vivo.planificar(db, DESDE, HASTA)

    assert [d.estado for d in plan.documentos] == [vivo.NO_CUADRA]
    assert script.pdf_a_retirar(db, plan, DESDE, HASTA) == []


def test_a_pdf_operation_of_another_company_is_never_retired(engine: Engine, db: Session) -> None:
    """GGA: GBP loads live only GRUPO GAUSS SRL (comp 1); another company's PDF operations stay."""
    _pdf_tn(engine)
    _run(engine, "UPDATE ventas_fuera_operaciones SET empresa = 'OTRA EMPRESA SA'")

    assert script.pdf_a_retirar(db, vivo.planificar(db, DESDE, HASTA), DESDE, HASTA) == []


def test_apply_refuses_while_a_document_has_no_key(engine: Engine, db: Session, vivo_apagado: None) -> None:
    """GGA (fail closed): a document with no key cannot be matched with its PDF operation, which would be retired as
    out of scope; nothing is written until it is fixed in GBP."""
    _doc(engine, [{"item": NB}])
    _run(engine, "UPDATE tb_commercial_transactions SET ct_kindof = NULL")
    _pdf_tn(engine)

    with pytest.raises(SystemExit, match="SIN_CLAVE"):
        script.aplicar(db, DESDE, HASTA)

    assert _origenes(db) == [("pdf", "VENDEDOR TN")]
