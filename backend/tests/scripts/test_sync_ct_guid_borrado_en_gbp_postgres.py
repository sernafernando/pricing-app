"""`sync_commercial_transactions_guid` flags the sale documents GBP no longer returns (`borrado_en_gbp_at`) and never
deletes them (odd/tasks/metricas-fuera-borrado-en-gbp.md S2, S3, S6; live-GBP study §7.2, §7.8).

GBP keeps two entries when a document is redone and later deletes the first one; our mirror kept the deleted copy and
the ventas por fuera métricas counted it. The guid sync now sets `borrado_en_gbp_at` on a local Fc/Nc/Nd header of a
day its run covers when GBP no longer returns it, only for a day GBP answered with rows, never for more than 20 % of
a day's documents, and clears it when GBP returns the document again. Not returned can also mean "purged by GBP for
space", so nothing is ever deleted. GBP is faked: it answers every record whose `ct_date` falls inside the requested
`fromDate`/`toDate`, like `scriptCommercial`. Invented data.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime
from typing import Iterator, Optional

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.commercial_transaction import CommercialTransaction
from app.scripts import sync_commercial_transactions_guid as sync
from app.services import erp_matching_service
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

D9, D10, D11, D12 = (datetime(2026, 11, d, 10) for d in (9, 10, 11, 12))
DESDE, HASTA = datetime(2026, 11, 9), datetime(2026, 11, 11, 23, 59, 59)
FLAG = datetime(2026, 11, 1, 3, 0)
FACTURA, NOTA_CREDITO, RECIBO = 1, 3, 9


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("ct_borrado_gbp", [CommercialTransaction.__table__]) as engine:
        yield engine


@pytest.fixture()
def db(engine: Engine, monkeypatch) -> Iterator[Session]:
    # The Compras matching hook runs after the sync; it is not what these tests check.
    monkeypatch.setattr(erp_matching_service, "validar_catalogo_populado", lambda db: None)
    monkeypatch.setattr(
        erp_matching_service,
        "match_backward",
        lambda db, cts_synced: {"pedidos_asociados": 0, "cts_procesadas": 0, "errores": 0},
    )
    monkeypatch.setattr(
        erp_matching_service, "match_ncs_backward", lambda db, cts_synced: {"ncs_asociadas": 0, "errores": 0}
    )
    monkeypatch.setattr(erp_matching_service, "refrescar_fechas_factura", lambda db: 0)
    monkeypatch.setattr(erp_matching_service, "reconciliar_lineas_facturadas", lambda db: 0)
    with sessionmaker(bind=engine)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE tb_commercial_transactions"))


def _guid(ct: int) -> str:
    return str(uuid.UUID(int=ct))


def local(engine: Engine, ct: int, dia: datetime, sd_id: int = FACTURA, flag: Optional[datetime] = None) -> None:
    """A header already in our mirror."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tb_commercial_transactions (comp_id, bra_id, ct_transaction, ct_guid, ct_date, sd_id, df_id,"
                " ct_docnumber, ct_total, borrado_en_gbp_at) VALUES (1, 1, :ct, :g, :d, :sd, 1, 'A-0001', 100, :f)"
            ),
            {"ct": ct, "g": _guid(ct), "d": dia, "sd": sd_id, "f": flag},
        )


def gbp(ct: int, dia: datetime, sd_id: int = FACTURA, total: str = "100") -> dict:
    """A `scriptCommercial` record as the gbp-parser sends it."""
    return {
        "comp_id": 1,
        "bra_id": 1,
        "ct_transaction": str(ct),
        "ct_guid": _guid(ct),
        "ct_date": dia.isoformat(),
        "sd_id": sd_id,
        "df_id": 1,
        "ct_docNumber": "A-0001",
        "ct_total": total,
    }


def _fake_gbp(records: list[dict], pedidos: list[dict]):
    """`httpx.AsyncClient` stand-in: answers the records whose `ct_date` is inside the requested range."""

    class _Response:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self) -> None:
            pass

        def json(self):
            return self._data

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None):
            pedidos.append(dict(params))
            desde = datetime.strptime(params["fromDate"], "%Y-%m-%d %H:%M:%S")
            hasta = datetime.strptime(params["toDate"], "%Y-%m-%d %H:%M:%S")
            return _Response([r for r in records if desde <= datetime.fromisoformat(r["ct_date"]) <= hasta])

    return _Client


def run(db: Session, monkeypatch, records: list[dict], desde: datetime = DESDE, hasta: datetime = HASTA) -> dict:
    monkeypatch.setattr(sync.httpx, "AsyncClient", _fake_gbp(records, []))
    return asyncio.run(sync.sync_commercial_transactions_guid(db, fecha_desde=desde, fecha_hasta=hasta))


def flags(engine: Engine) -> dict[int, bool]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT ct_transaction, borrado_en_gbp_at IS NOT NULL FROM tb_commercial_transactions")
        )
        return {ct: flagged for ct, flagged in rows}


def _dia_con_seis(engine: Engine, primero: int, dia: datetime = D10) -> list[int]:
    cts = list(range(primero, primero + 6))
    for ct in cts:
        local(engine, ct, dia)
    return cts


def test_a_document_gbp_no_longer_returns_on_a_day_it_answered_is_flagged_never_deleted(engine, db, monkeypatch):
    borrado, *vivos = _dia_con_seis(engine, 7001)

    run(db, monkeypatch, [gbp(ct, D10) for ct in vivos])

    assert flags(engine) == {**{ct: False for ct in vivos}, borrado: True}  # 1 of 6: under the 20 % guard


def test_an_empty_or_failed_gbp_answer_flags_nothing(engine, db, monkeypatch):
    cts = _dia_con_seis(engine, 7101)

    run(db, monkeypatch, [])
    assert flags(engine) == {ct: False for ct in cts}

    class _Caido:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None):
            raise httpx.ConnectError("gbp-parser down")

    monkeypatch.setattr(sync.httpx, "AsyncClient", _Caido)
    asyncio.run(sync.sync_commercial_transactions_guid(db, fecha_desde=DESDE, fecha_hasta=HASTA))
    assert flags(engine) == {ct: False for ct in cts}


def test_a_day_of_the_window_gbp_returned_nothing_for_is_untouched(engine, db, monkeypatch):
    del_9 = _dia_con_seis(engine, 7201, D9)
    borrado, *vivos = _dia_con_seis(engine, 7301, D10)

    run(db, monkeypatch, [gbp(ct, D10) for ct in vivos])

    assert not any(flags(engine)[ct] for ct in del_9)
    assert flags(engine)[borrado] is True


def test_a_document_outside_the_run_window_is_never_flagged(engine, db, monkeypatch):
    antes = _dia_con_seis(engine, 7401, datetime(2026, 11, 8, 10))
    despues = _dia_con_seis(engine, 7501, D12)
    ultimo_borrado, *ultimo_vivos = _dia_con_seis(engine, 7601, D11)
    borrado, *vivos = _dia_con_seis(engine, 7701, D10)
    records = [gbp(ct, D10) for ct in vivos] + [gbp(ct, D11) for ct in ultimo_vivos]

    # The run ends at noon of the 11th: GBP answered rows for that day, but the day is not wholly inside the window.
    run(db, monkeypatch, records, hasta=datetime(2026, 11, 11, 12))

    assert not any(flags(engine)[ct] for ct in antes + despues)
    assert flags(engine)[ultimo_borrado] is False
    assert flags(engine)[borrado] is True


def test_a_flagged_document_gbp_returns_again_is_unflagged(engine, db, monkeypatch):
    local(engine, 7801, D10, flag=FLAG)
    local(engine, 7802, datetime(2026, 9, 1, 10), flag=FLAG)  # outside the window: its return still counts
    cts = _dia_con_seis(engine, 7811)

    run(db, monkeypatch, [gbp(7801, D10), gbp(7802, D10)] + [gbp(ct, D10) for ct in cts])

    assert flags(engine)[7801] is False
    assert flags(engine)[7802] is False


def test_more_than_20_percent_of_a_day_missing_flags_nothing_that_day(engine, db, monkeypatch, caplog):
    cts = _dia_con_seis(engine, 7901)  # 2 of 6 missing = 33 %
    otro_dia = _dia_con_seis(engine, 7951, D11)  # 1 of 6 missing: flagged as usual

    with caplog.at_level("WARNING"):
        run(db, monkeypatch, [gbp(ct, D10) for ct in cts[2:]] + [gbp(ct, D11) for ct in otro_dia[1:]])

    assert not any(flags(engine)[ct] for ct in cts)
    assert flags(engine)[otro_dia[0]] is True
    assert "2026-11-10" in caplog.text and "2/6" in caplog.text


def test_a_document_newer_than_gbp_answer_or_not_a_sale_document_is_not_judged(engine, db, monkeypatch):
    """A header the incremental sync inserted after GBP answered (a higher `ct_transaction` than any returned) and a
    non-sale document (a receipt) are not judged by absence."""
    cts = _dia_con_seis(engine, 8001)
    local(engine, 8101, D10)  # newer than every returned document
    local(engine, 7999, D10, sd_id=RECIBO)

    run(db, monkeypatch, [gbp(ct, D10) for ct in cts])

    assert flags(engine)[8101] is False
    assert flags(engine)[7999] is False


def test_a_document_gbp_still_returns_is_synced_exactly_as_before(engine, db, monkeypatch):
    cts = _dia_con_seis(engine, 8201)

    resultado = run(db, monkeypatch, [gbp(ct, D10, total="250") for ct in cts] + [gbp(8301, D11)])

    assert resultado == {"nuevos": 1, "actualizados": 6, "errores": 0}
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT ct_transaction, ct_total, borrado_en_gbp_at FROM tb_commercial_transactions ORDER BY 1")
        ).all()
    assert [(ct, float(total), flag) for ct, total, flag in rows] == [(ct, 250.0, None) for ct in cts] + [
        (8301, 100.0, None)
    ]


def test_the_dry_run_lists_what_it_would_flag_per_day_and_writes_nothing(engine, db, monkeypatch):
    borrado, *vivos = _dia_con_seis(engine, 8401)
    local(engine, 8501, D11, flag=FLAG)
    otros = _dia_con_seis(engine, 8511, D11)
    pedidos: list[dict] = []
    monkeypatch.setattr(
        sync.httpx,
        "AsyncClient",
        _fake_gbp([gbp(ct, D10) for ct in vivos] + [gbp(ct, D11) for ct in [8501, *otros]], pedidos),
    )

    dias = asyncio.run(sync.simular_borrados_en_gbp(db, date(2026, 11, 10), date(2026, 11, 11)))

    assert [(d.dia, d.marcar, d.desmarcar, d.bloqueado) for d in dias] == [
        (date(2026, 11, 10), [borrado], [], False),
        (date(2026, 11, 11), [], [8501], False),
    ]
    assert [p["fromDate"] for p in pedidos] == ["2026-11-10 00:00:00", "2026-11-11 00:00:00"]
    assert flags(engine)[borrado] is False and flags(engine)[8501] is True


def test_the_dry_run_judges_the_last_document_of_a_day_by_the_newest_one_of_the_whole_range(engine, db, monkeypatch):
    """Like a real run, whose window ends today: a deleted document numbered after every one GBP still returns for
    its own day is judged when GBP returns a newer document on a later day of the range."""
    *vivos, ultimo = _dia_con_seis(engine, 8601)
    siguiente = _dia_con_seis(engine, 8701, D11)
    monkeypatch.setattr(
        sync.httpx,
        "AsyncClient",
        _fake_gbp([gbp(ct, D10) for ct in vivos] + [gbp(ct, D11) for ct in siguiente], []),
    )

    dias = asyncio.run(sync.simular_borrados_en_gbp(db, date(2026, 11, 10), date(2026, 11, 11)))

    assert [(d.dia, d.marcar) for d in dias] == [(date(2026, 11, 10), [ultimo]), (date(2026, 11, 11), [])]
