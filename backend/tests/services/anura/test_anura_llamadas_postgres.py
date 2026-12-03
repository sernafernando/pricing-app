"""Anura calls stored in Pricing (anura-etapa1 S1, S2, S4).

Every call is stored once by Anura's `id` (re-reading a window never duplicates). The first runs walk back one day at a
time to the start of the history; every run also re-reads the last hours. The outside party is `calling` for an
incoming call and `called` for an outgoing one; an internal extension or short number is never stored as one. Names
are never stored."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.anura import AnuraLlamada, AnuraSyncEstado
from app.services.anura import llamadas
from tests.services.sell._schema import throwaway_schema

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)  # 12:00 in Buenos Aires
TABLES = [AnuraLlamada.__table__, AnuraSyncEstado.__table__]


def cdr(anura_id: int, direction: str = "IN", **extra: Any) -> dict[str, Any]:
    row = {
        "id": anura_id,
        "direction": direction,
        "calling": "+54 9 11 2345-6789",
        "called": "201",
        "callingName": "Cliente Uno",
        "calledName": "Ventas",
        "dialTime": "2026-12-02T10:15:30-03:00",
        "duration": 95,
        "billSeconds": 80,
        "status": "ANSWERED",
        "lastAction": "HANGUP",
        "wasRecorded": True,
        "account": {"id": 7, "name": "Interno 201"},
        "price": 1.5,
    }
    row.update(extra)
    return row


# --- mapping (no database) -------------------------------------------------------------------------------------


def test_the_outside_party_is_calling_for_incoming_and_called_for_outgoing() -> None:
    entrante = llamadas.fila(cdr(1, "IN"))
    saliente = llamadas.fila(cdr(2, "OUT", calling="201", called="011 4321-6789"))

    assert entrante["direccion"] == "IN" and entrante["numero_externo"] == "1123456789"
    assert saliente["direccion"] == "OUT" and saliente["numero_externo"] == "1143216789"


@pytest.mark.parametrize(
    "direction, calling, called", [("IN", "201", "202"), ("OUT", "201", "2045"), ("INT", "x", "y")]
)
def test_an_internal_or_short_party_is_never_an_outside_number(direction: str, calling: str, called: str) -> None:
    assert llamadas.fila(cdr(1, direction, calling=calling, called=called))["numero_externo"] is None


def test_a_call_keeps_what_the_panel_shows_and_never_a_name() -> None:
    row = llamadas.fila(cdr(1))

    assert row == {
        "anura_id": 1,
        "fecha": datetime(2026, 12, 2, 13, 15, 30, tzinfo=UTC),
        "direccion": "IN",
        "numero_externo": "1123456789",
        "estado": "ANSWERED",
        "ultima_accion": "HANGUP",
        "duracion_seg": 95,
        "segundos_facturados": 80,
        "cuenta_id": 7,
        "cuenta_nombre": "Interno 201",
        "grabada": True,
    }


@pytest.mark.parametrize(
    "direction, calling, called, account, nombre",
    [
        ("IN", "+54 9 11 2345-6789", "201", "Ventas 201", "Ventas 201"),  # account as plain text
        ("IN", "+54 9 11 2345-6789", "201", None, "201"),  # no account: the internal extension that answered
        ("OUT", "202", "011 4321-6789", {"id": 3}, "202"),  # account without a name: the extension that called
        ("IN", "+54 9 11 2345-6789", "1143216789", None, None),  # an outside number is never the account
    ],
)
def test_the_account_is_its_name_or_the_internal_extension(direction, calling, called, account, nombre) -> None:
    row = llamadas.fila(cdr(1, direction, calling=calling, called=called, account=account))
    assert row["cuenta_nombre"] == nombre


def test_a_dial_time_without_offset_is_buenos_aires_time() -> None:
    assert llamadas.fila(cdr(1, dialTime="2026-12-02 10:15:30"))["fecha"] == datetime(
        2026, 12, 2, 13, 15, 30, tzinfo=UTC
    )


def test_a_call_without_id_or_dial_time_is_skipped() -> None:
    assert llamadas.fila(cdr(None)) is None
    assert llamadas.fila(cdr(1, dialTime=None)) is None
    assert llamadas.fila(cdr(1, dialTime="ayer")) is None
    # A malformed id is skipped too: the recent window is re-read every run, so raising would fail every run.
    assert llamadas.fila(cdr("abc")) is None
    assert llamadas.fila(cdr(-3)) is None


@pytest.mark.parametrize(
    "estado, facturados, atendida",
    [("ANSWERED", 0, True), ("answer", 0, True), ("NO ANSWER", 0, False), ("BUSY", 0, False), (None, 12, True)],
)
def test_answered_is_the_answered_status_or_billed_seconds(estado, facturados, atendida) -> None:
    assert llamadas.atendida(estado, facturados) is atendida


# --- storage and sync (Postgres) -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("anura_llamadas", TABLES) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(pg: Engine) -> Iterator[None]:
    yield
    with pg.begin() as conn:
        conn.execute(text("TRUNCATE anura_llamadas, anura_sync_estado"))


def _factory(pg: Engine):
    return lambda: Session(pg)


def _stored(pg: Engine) -> list[tuple]:
    with pg.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                text("SELECT anura_id, grabada, numero_externo FROM anura_llamadas ORDER BY anura_id")
            )
        ]


def _estado(pg: Engine) -> Any:
    with pg.connect() as conn:
        return conn.execute(text("SELECT * FROM anura_sync_estado")).mappings().one_or_none()


@pytest.mark.postgres
def test_re_reading_a_window_never_duplicates_and_keeps_the_latest_data(pg: Engine) -> None:
    with Session(pg) as db:
        assert llamadas.guardar(db, [cdr(1), cdr(2, "OUT", called="1143216789")]) == 2
        db.commit()
    with Session(pg) as db:
        assert llamadas.guardar(db, [cdr(1, wasRecorded=False), cdr(2, "OUT", called="1143216789")]) == 0
        db.commit()

    assert _stored(pg) == [(1, False, "1123456789"), (2, True, "1143216789")]


class FakeClient:
    """Anura with calls on given Buenos Aires days; records every window asked."""

    def __init__(self, por_dia: dict[date, list[dict[str, Any]]]) -> None:
        self.por_dia = por_dia
        self.ventanas: list[tuple[datetime, datetime]] = []
        self.timeouts: list[float | None] = []

    def cdrs(self, desde: datetime, hasta: datetime, *, timeout: float | None = None) -> list[dict[str, Any]]:
        self.ventanas.append((desde, hasta))
        self.timeouts.append(timeout)
        return [c for dia, cs in self.por_dia.items() if desde.date() <= dia < hasta.date() for c in cs]


def _sync(pg: Engine, client: FakeClient, now: datetime = NOW, stop=lambda: False, restante=None) -> dict[str, Any]:
    extra = {} if restante is None else {"tiempo_restante": restante}
    return llamadas.sincronizar(_factory(pg), client, now=now, should_stop=stop, **extra)


@pytest.mark.postgres
def test_anura_is_never_awaited_holding_a_database_connection(pg: Engine, monkeypatch) -> None:
    # A slow Anura (60 s timeout) must not keep a pool connection and the sync-state row lock taken.
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_POR_PASADA", 2)
    tomadas: list[int] = []

    class Espia(FakeClient):
        def cdrs(self, desde: datetime, hasta: datetime, **kwargs: Any) -> list[dict[str, Any]]:
            tomadas.append(pg.pool.checkedout())
            return super().cdrs(desde, hasta, **kwargs)

    client = Espia({date(2026, 12, 1): [cdr(10, dialTime="2026-12-01T09:00:00-03:00")]})
    detail = _sync(pg, client)

    assert tomadas == [0, 0, 0]
    assert [r[0] for r in _stored(pg)] == [10]
    assert detail["backfill_hasta"] == "2026-12-01"


@pytest.mark.postgres
def test_the_first_run_reads_the_last_day_then_walks_back_one_day_at_a_time(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_POR_PASADA", 3)
    client = FakeClient({date(2026, 12, 1): [cdr(10, dialTime="2026-12-01T09:00:00-03:00")]})

    detail = _sync(pg, client)

    assert client.ventanas == [
        (datetime(2026, 12, 2, 9, 0), datetime(2026, 12, 3, 12, 0)),  # last day + 3 h overlap, Buenos Aires time
        (datetime(2026, 12, 2, 0, 0), datetime(2026, 12, 3, 0, 0)),
        (datetime(2026, 12, 1, 0, 0), datetime(2026, 12, 2, 0, 0)),
        (datetime(2026, 11, 30, 0, 0), datetime(2026, 12, 1, 0, 0)),
    ]
    assert [r[0] for r in _stored(pg)] == [10]
    estado = _estado(pg)
    assert estado["reconciliado_hasta"] == NOW
    assert estado["backfill_hasta"] == date(2026, 11, 30)
    assert estado["backfill_vacios"] == 1
    assert estado["backfill_completo_at"] is None
    assert detail == {"nuevas": 1, "backfill_hasta": "2026-11-30", "backfill_completo": False}


@pytest.mark.postgres
def test_the_next_run_re_reads_from_three_hours_before_the_last_one(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_POR_PASADA", 0)
    _sync(pg, FakeClient({}))
    client = FakeClient({})

    _sync(pg, client, now=NOW + timedelta(minutes=5))

    assert client.ventanas == [(datetime(2026, 12, 3, 9, 0), datetime(2026, 12, 3, 12, 5))]
    assert _estado(pg)["reconciliado_hasta"] == NOW + timedelta(minutes=5)


@pytest.mark.postgres
def test_the_backfill_ends_after_a_long_run_of_empty_days_and_is_never_read_again(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_POR_PASADA", 10)
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_VACIOS", 3)
    client = FakeClient({date(2026, 11, 30): [cdr(10, dialTime="2026-11-30T09:00:00-03:00")]})

    detail = _sync(pg, client)

    # yesterday (empty), 1/12 (empty), 30/11 (a call: the run of empty days restarts), then 3 empty days: the end
    assert [v[0].date() for v in client.ventanas[1:]] == [
        date(2026, 12, 2),
        date(2026, 12, 1),
        date(2026, 11, 30),
        date(2026, 11, 29),
        date(2026, 11, 28),
        date(2026, 11, 27),
    ]
    assert detail["backfill_completo"] is True
    assert _estado(pg)["backfill_completo_at"] == NOW

    again = FakeClient({})
    _sync(pg, again, now=NOW + timedelta(minutes=5))
    assert len(again.ventanas) == 1  # only the recent window


@pytest.mark.postgres
def test_a_stop_request_ends_the_backfill_between_days_and_keeps_its_progress(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_POR_PASADA", 10)
    client = FakeClient({})
    asked = iter([False, True])

    _sync(pg, client, stop=lambda: next(asked, True))

    assert len(client.ventanas) == 2  # recent window + one backfill day
    assert _estado(pg)["backfill_hasta"] == date(2026, 12, 2)


@pytest.mark.postgres
def test_every_wait_on_anura_fits_the_handler_budget(pg: Engine, monkeypatch) -> None:
    # gbs note 4 on #2457: a run never outlives the handler's 240 s. Each fetch waits at most what is left minus a
    # margin (and never more than the client's 60 s), and none starts with less than the minimum left.
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_POR_PASADA", 10)
    client = FakeClient({})
    restantes = iter([200.0, 100.0, 20.0, 5.0])

    _sync(pg, client, restante=lambda: next(restantes, 0.0))

    assert client.timeouts == [60.0, 60.0, 20.0 - llamadas.MARGEN_SEG]
    assert _estado(pg)["backfill_hasta"] == date(2026, 12, 1)


@pytest.mark.postgres
def test_a_run_without_time_left_asks_nothing(pg: Engine) -> None:
    client = FakeClient({})

    detail = _sync(pg, client, restante=lambda: llamadas.MIN_FETCH_SEG - 1)

    assert client.ventanas == []
    assert _estado(pg) is None
    assert detail["nuevas"] == 0
