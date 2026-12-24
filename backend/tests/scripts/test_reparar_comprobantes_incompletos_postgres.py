"""`reparar_comprobantes_incompletos`: fills the order and the ML sale of the documents a sync saved without them, only
from our own tables and only in empty columns; dry-run by default, with backup and undo. Invented data."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.models.commercial_transaction import CommercialTransaction
from app.models.item_transaction import ItemTransaction
from app.models.sale_order_header import SaleOrderHeader
from app.models.sale_order_header_history import SaleOrderHeaderHistory
from app.scripts import reparar_comprobantes_incompletos as reparar
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

DIA = datetime(2026, 3, 10, 12)
PERIODO = ["--desde", "2026-01-01", "--hasta", "2026-12-31"]
STUBS = (
    "CREATE TABLE ventas_fuera_operaciones (id SERIAL PRIMARY KEY, ct_transaction BIGINT, importe NUMERIC)",
    "CREATE TABLE ml_ventas_metricas (id SERIAL PRIMARY KEY, ml_order_id VARCHAR(50))",
    "CREATE TABLE tb_mercadolibre_orders_header (mlo_id BIGINT PRIMARY KEY, mlorder_id VARCHAR(50))",
)
TABLAS = [m.__table__ for m in (CommercialTransaction, ItemTransaction, SaleOrderHeader, SaleOrderHeaderHistory)]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("rep_ct", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture(autouse=True)
def clean(engine: Engine) -> None:
    with engine.begin() as conn:
        nombres = conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")).all()
        for nombre in nombres:
            conn.execute(text(f"DROP TABLE {nombre}" if "_backup_" in nombre else f"TRUNCATE {nombre} CASCADE"))


def add(engine: Engine, *filas: object) -> None:
    with sessionmaker(bind=engine, autoflush=False)() as db:
        db.add_all(filas)
        db.commit()


def documento(ct: int, **extra: Any) -> CommercialTransaction:
    return CommercialTransaction(comp_id=1, bra_id=1, ct_transaction=ct, **({"ct_date": DIA} | extra))


def historia(ct: int, soh_id: int, mlo_id: int | None = None, bra_id: int = 1, sohh_id: int = 1) -> object:
    return SaleOrderHeaderHistory(
        comp_id=1, bra_id=bra_id, soh_id=soh_id, sohh_id=sohh_id, ct_transaction=ct, mlo_id=mlo_id
    )


def linea(it: int, ct: int, soh_id: int | None = None, mlo_id: int | None = None, bra_id: int = 1) -> object:
    return ItemTransaction(
        comp_id=1, bra_id=bra_id, it_transaction=it, ct_transaction=ct, it_soh_id=soh_id, mlo_id=mlo_id
    )


def enlaces(engine: Engine) -> dict[int, tuple]:
    with engine.connect() as conn:
        return {
            f[0]: tuple(f[1:])
            for f in conn.execute(
                text("SELECT ct_transaction, ct_soh_id, ct_soh_bra_id, mlo_id FROM tb_commercial_transactions")
            )
        }


def backups(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename LIKE '%backup%'"
                )
            )
        )


def correr(engine: Engine, *argv: str) -> None:
    reparar.main([*argv], sesion=sessionmaker(bind=engine, autoflush=False))


@pytest.fixture(autouse=True)
def no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reparar.time, "sleep", lambda _s: None)


def test_the_dry_run_counts_and_writes_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    add(engine, documento(1), documento(2), historia(1, 70, 900))
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO ventas_fuera_operaciones (ct_transaction, importe) VALUES (1, 150), (2, 80)"))
        conn.execute(text("INSERT INTO tb_mercadolibre_orders_header VALUES (900, 'ML-900')"))
        conn.execute(text("INSERT INTO ml_ventas_metricas (ml_order_id) VALUES ('ML-900')"))

    correr(engine, *PERIODO)

    salida = capsys.readouterr().out
    assert "PRUEBA EN SECO" in salida
    assert "2026-03" in salida
    assert [linea.split()[1:] for linea in salida.splitlines() if linea.startswith("TOTAL")] == [
        ["2", "1", "1", "1", "0"]
    ]
    assert "pasarían a verse como de ML: 1 (importe 150)" in salida
    assert set(enlaces(engine).values()) == {(None, None, None)}
    assert backups(engine) == []


def test_apply_fills_from_the_order_history_else_from_the_lines(engine: Engine) -> None:
    add(
        engine,
        documento(1),
        historia(1, 70, 900, bra_id=45),
        historia(1, 70, 900, bra_id=45, sohh_id=2),  # the same order, twice in its history
        documento(2),
        linea(21, 2, 71, 901, bra_id=1),
        SaleOrderHeader(comp_id=1, bra_id=1, soh_id=71),
        documento(3),
        linea(31, 3, 72),  # an order we do not have: not written
        documento(4),
        linea(41, 4, None, 904),  # an ML sale without order
        documento(5),  # nothing known: a purchase, a receipt
    )

    correr(engine, *PERIODO, "--apply")

    assert enlaces(engine) == {
        1: (70, 45, 900),
        2: (71, 1, 901),
        3: (None, None, None),
        4: (None, None, 904),
        5: (None, None, None),
    }


def test_a_document_with_two_orders_or_sources_that_disagree_is_left_alone(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    add(
        engine,
        documento(1),
        historia(1, 70),
        historia(1, 71),
        documento(2),
        historia(2, 72, 900),
        linea(21, 2, None, 901),
        documento(3),
        historia(3, 73, bra_id=1),
        linea(31, 3, 73, bra_id=45),  # the same number at another branch is another order
        SaleOrderHeader(comp_id=1, bra_id=45, soh_id=73),
    )

    correr(engine, *PERIODO, "--apply")

    assert set(enlaces(engine).values()) == {(None, None, None)}
    assert "TOTAL                 3            0         0         0         3" in capsys.readouterr().out


def test_a_complete_document_and_one_out_of_the_period_are_not_touched(engine: Engine) -> None:
    add(
        engine,
        documento(1, ct_dfExchange=1450),
        historia(1, 70, 900),
        documento(2, ct_date=datetime(2025, 12, 31, 23)),
        historia(2, 71, 901),
        documento(3, ct_date=datetime(2026, 12, 31, 23)),
        historia(3, 72),
    )

    correr(engine, *PERIODO, "--apply")

    assert enlaces(engine) == {1: (None, None, None), 2: (None, None, None), 3: (72, 1, None)}


def test_a_document_completed_meanwhile_is_not_overwritten(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    add(engine, documento(1), historia(1, 70), documento(2), historia(2, 71))
    monkeypatch.setattr(reparar, "LOTE", 1)

    def another_job(_segundos: float) -> None:
        with engine.begin() as conn:
            conn.execute(text("UPDATE tb_commercial_transactions SET ct_soh_id = 99 WHERE ct_transaction = 2"))

    monkeypatch.setattr(reparar.time, "sleep", another_job)

    correr(engine, *PERIODO, "--apply")

    assert enlaces(engine) == {1: (70, 1, None), 2: (99, None, None)}


def test_the_undo_empties_what_it_wrote_and_keeps_what_changed_later(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    add(engine, documento(1), historia(1, 70, 900), documento(2), historia(2, 71, 901))
    correr(engine, *PERIODO, "--apply")
    with engine.begin() as conn:
        conn.execute(text("UPDATE tb_commercial_transactions SET ct_soh_id = 99 WHERE ct_transaction = 2"))

    correr(engine, "--rollback", backups(engine)[0])

    assert enlaces(engine) == {1: (None, None, None), 2: (99, 1, 901)}
    assert "vueltos atrás: 1" in capsys.readouterr().out


def test_a_second_run_finds_nothing_left(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    add(engine, documento(1), historia(1, 70, 900))
    correr(engine, *PERIODO, "--apply")
    correr(engine, *PERIODO, "--apply")

    assert "Nada que completar" in capsys.readouterr().out
    assert len(backups(engine)) == 1


def test_the_dry_run_is_read_only_and_the_undo_only_takes_its_own_table(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def write(db: Session, _desde: date, _hasta: date) -> int:
        db.execute(text("DELETE FROM tb_commercial_transactions"))
        return 0

    monkeypatch.setattr(reparar, "imprimir_plan", write)
    with pytest.raises(DBAPIError, match="read-only"):
        correr(engine, *PERIODO)
    with pytest.raises(ValueError, match="not a backup"):
        correr(engine, "--rollback", "tb_customer")


def test_the_undo_spares_a_document_another_job_completed_with_the_same_values(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(engine, *(documento(ct) for ct in (1, 2, 3)), *(historia(ct, 69 + ct) for ct in (1, 2, 3)))
    monkeypatch.setattr(reparar, "LOTE", 1)

    def complete(ct: int, exchange: str) -> None:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE tb_commercial_transactions SET ct_soh_id = :s, ct_soh_bra_id = 1, ct_dfexchange = :e"
                    " WHERE ct_transaction = :ct"
                ),
                {"ct": ct, "s": 69 + ct, "e": exchange if exchange else None},
            )

    monkeypatch.setattr(reparar.time, "sleep", lambda _s: complete(2, ""))  # before its batch: the repair skips it
    correr(engine, *PERIODO, "--apply")
    complete(3, "1450")  # after the repair

    correr(engine, "--rollback", backups(engine)[0])

    assert enlaces(engine) == {1: (None, None, None), 2: (71, 1, None), 3: (72, 1, None)}


def test_a_run_that_is_cut_already_said_how_to_undo_it(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add(engine, documento(1), historia(1, 70))

    def cut(_segundos: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(reparar.time, "sleep", cut)
    with pytest.raises(KeyboardInterrupt):
        correr(engine, *PERIODO, "--apply")

    assert f"--rollback {backups(engine)[0]}" in capsys.readouterr().out
