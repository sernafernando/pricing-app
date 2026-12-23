"""Two jobs bring the same GBP documents: `sync_all_incremental` (above the last number) and
`sync_commercial_transactions_guid` (the last days again), plus the on-demand one of Compras. Whichever gets there
first must save the whole row, because nothing fills it later, and the other must not fail (2026-12-23: 95,810
documents of the year without their ML sale and order; 28 of 768 runs lost to a duplicate key). Invented data.
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Iterator

import asyncio
import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.commercial_transaction import CommercialTransaction
from app.scripts import sync_commercial_transactions_guid as by_days
from app.scripts import sync_commercial_transactions_incremental as by_number
from app.services import ct_mirror_sync_service, erp_matching_service
from app.services.ct_cabecera_gbp import cabecera_desde_gbp, insertar_si_falta
from tests.scripts.test_sync_ct_guid_borrado_en_gbp_postgres import _fake_gbp, gbp, local
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

HOY = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)
LINKS = {"mlo_id": 5001, "ct_soh_id": 7001, "ct_soh_bra_id": 3, "ws_cust_Id": 88, "fc_id": 2, "ct_CAI": "CAI-1"}
_LINKS_SQL = (
    "SELECT ct_transaction, mlo_id, ct_soh_id, ct_soh_bra_id, ws_cust_id, fc_id, ct_cai"
    " FROM tb_commercial_transactions ORDER BY 1"
)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("ct_whole_rows", [CommercialTransaction.__table__]) as engine:
        yield engine


@pytest.fixture()
def db(engine: Engine, monkeypatch) -> Iterator[Session]:
    monkeypatch.setattr(erp_matching_service, "validar_catalogo_populado", lambda db: None)
    monkeypatch.setattr(
        erp_matching_service,
        "match_backward",
        lambda db, cts_synced: dict.fromkeys(("pedidos_asociados", "cts_procesadas", "errores"), 0),
    )
    monkeypatch.setattr(
        erp_matching_service, "match_ncs_backward", lambda db, cts_synced: {"ncs_asociadas": 0, "errores": 0}
    )
    monkeypatch.setattr(erp_matching_service, "refrescar_fechas_factura", lambda db: 0)
    monkeypatch.setattr(erp_matching_service, "reconciliar_lineas_facturadas", lambda db: 0)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE tb_commercial_transactions"))


def record(ct: int) -> dict:
    return gbp(ct, HOY) | {"ct_transaction": ct} | LINKS


def links(engine: Engine) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(_LINKS_SQL))]


def whole(*cts: int) -> list[tuple]:
    return [(ct, 5001, 7001, 3, 88, 2, "CAI-1") for ct in cts]


def run_by_days(db: Session, monkeypatch, records: list[dict]) -> dict:
    monkeypatch.setattr(by_days.httpx, "AsyncClient", _fake_gbp(records, []))
    return asyncio.run(by_days.sync_commercial_transactions_guid(db, days=1))


def _client_answering(records: list[dict]) -> type:
    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None):
            return by_days.httpx.Response(200, json=records, request=by_days.httpx.Request("GET", url))

    return Client


def test_the_seven_day_job_saves_the_whole_document(engine, db, monkeypatch):
    result = run_by_days(db, monkeypatch, [record(8001), record(8002)])

    assert (result["nuevos"], result["actualizados"]) == (2, 0)
    assert links(engine) == whole(8001, 8002)


def test_the_on_demand_sync_of_compras_saves_the_whole_document(engine, db):
    assert ct_mirror_sync_service.upsert_cts_from_records(db, [record(8003)]) == [8003]
    db.commit()

    assert links(engine) == whole(8003)


def test_a_document_the_other_job_saved_meanwhile_is_not_an_error(engine, db, monkeypatch):
    """The other job commits 8001 after this one looked for it."""
    original = by_days.cabecera_desde_gbp

    def other_job_first(raw: dict) -> CommercialTransaction:
        if raw["ct_transaction"] == 8001:
            local(engine, 8001, HOY)
        return original(raw)

    monkeypatch.setattr(by_days, "cabecera_desde_gbp", other_job_first)

    result = run_by_days(db, monkeypatch, [record(8001), record(8002)])

    assert "error" not in result
    assert result["nuevos"] == 1
    assert [row[0] for row in links(engine)] == [8001, 8002]


def test_the_five_minute_job_goes_on_when_the_other_one_saved_a_document(engine, db, monkeypatch):
    local(engine, 8000, HOY)
    original = by_number.cabecera_desde_gbp

    def other_job_first(raw: dict) -> CommercialTransaction:
        if raw["ct_transaction"] == 8002:
            local(engine, 8002, HOY)
        return original(raw)

    monkeypatch.setattr(by_number, "cabecera_desde_gbp", other_job_first)

    monkeypatch.setattr(by_number.httpx, "AsyncClient", _client_answering([record(ct) for ct in (8003, 8001, 8002)]))

    assert asyncio.run(by_number.sync_transacciones_incrementales(db)) == (2, 0, 0)
    assert [row[0] for row in links(engine)] == [8000, 8001, 8002, 8003]


def test_a_row_the_database_refuses_does_not_drop_the_ones_before_it(engine, db, monkeypatch):
    local(engine, 8000, HOY)
    records = [record(8001), record(8002) | {"ct_kindOf": "x" * 500}, record(8003)]
    monkeypatch.setattr(by_number.httpx, "AsyncClient", _client_answering(records))

    assert asyncio.run(by_number.sync_transacciones_incrementales(db)) == (2, 0, 1)
    assert [row[0] for row in links(engine)] == [8000, 8001, 8003]


def test_two_jobs_saving_the_same_documents_at_once_both_finish(engine):
    sessions = sessionmaker(bind=engine, autoflush=False)
    first_holds_it = threading.Event()
    inserted: dict[str, list[bool]] = {}

    def second_job() -> None:
        first_holds_it.wait(10)
        with sessions() as session:
            inserted["second"] = [insertar_si_falta(session, cabecera_desde_gbp(record(ct))) for ct in (8101, 8102)]
            session.commit()

    thread = threading.Thread(target=second_job)
    thread.start()
    with sessions() as session:
        inserted["first"] = [insertar_si_falta(session, cabecera_desde_gbp(record(8101)))]
        first_holds_it.set()
        thread.join(0.5)
        assert thread.is_alive()  # it waits for the first one instead of failing
        session.commit()
    thread.join(10)

    assert inserted == {"first": [True], "second": [False, True]}
    assert links(engine) == whole(8101, 8102)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE tb_commercial_transactions"))


def test_a_missing_flag_keeps_its_default(engine, db):
    insertar_si_falta(db, cabecera_desde_gbp(gbp(8201, HOY) | {"ct_transaction": 8201}))
    db.commit()

    with engine.connect() as conn:
        assert conn.execute(text("SELECT ct_iscancelled FROM tb_commercial_transactions")).scalar_one() is False


def test_a_row_the_database_refuses_does_not_end_the_seven_day_run(engine, db, monkeypatch):
    result = run_by_days(db, monkeypatch, [record(8301), record(8302) | {"ct_CAI": "x" * 500}, record(8303)])

    assert "error" not in result
    assert (result["nuevos"], result["errores"]) == (2, 1)
    assert [row[0] for row in links(engine)] == [8301, 8303]


def test_the_on_demand_sync_skips_a_row_the_database_refuses(engine, db):
    records = [record(8401), record(8402) | {"ct_CAI": "x" * 500}, record(8403)]

    assert ct_mirror_sync_service.upsert_cts_from_records(db, records) == [8401, 8403]
    db.commit()

    assert [row[0] for row in links(engine)] == [8401, 8403]


def test_an_update_waiting_to_be_written_goes_before_the_next_insert(engine, db):
    """Otherwise the insert of 8502 would be locked before 8501, against the order of the other jobs: a deadlock."""
    local(engine, 8501, HOY)
    statements: list[str] = []

    def keep(conn, cursor, statement, *args) -> None:
        if statement.startswith(("UPDATE", "INSERT")):
            statements.append(statement.split()[0])

    event.listen(engine, "before_cursor_execute", keep)
    try:
        ct_mirror_sync_service.upsert_cts_from_records(db, [record(8502), record(8501) | {"ct_total": "250"}])
    finally:
        event.remove(engine, "before_cursor_execute", keep)
    db.rollback()

    assert statements == ["UPDATE", "INSERT"]
