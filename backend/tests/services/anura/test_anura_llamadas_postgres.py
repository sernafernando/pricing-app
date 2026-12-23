"""Anura calls stored in Pricing (anura-etapa1 S1, S2, S4).

Every call is stored once by Anura's `id` (re-reading a window never duplicates). The first runs walk back one day at a
time to the start of the history; every run also re-reads the last hours. The outside party is `calling` for an
incoming call and `called` for an outgoing one; an internal extension or short number is never stored as one. Names
are never stored."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.anura import AnuraControlDiario, AnuraCuenta, AnuraLlamada, AnuraSyncEstado
from app.services.anura import llamadas
from app.services.anura.client import AnuraClient, AnuraError, AnuraTokenError
from tests.services.sell._schema import throwaway_schema

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)  # 12:00 in Buenos Aires
TABLES = [AnuraLlamada.__table__, AnuraSyncEstado.__table__, AnuraCuenta.__table__, AnuraControlDiario.__table__]
ACCOUNTS_INFO = Path(__file__).resolve().parents[2] / "fixtures" / "anura" / "accounts_info.json"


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
    "estado, facturados, ultima_accion, atendida",
    [
        ("ANSWERED", 0, "HANGUP", True),
        ("answer", 0, None, True),
        ("NO ANSWER", 0, None, False),
        ("BUSY", 0, None, False),
        (None, 12, "MULTIDIAL", True),
        # Only the voicemail took it (nobody spoke): a missed call to return, though Anura says ANSWER and bills it.
        ("ANSWER", 30, "VOICEMAIL", False),
        ("ANSWER", 30, " voicemail ", False),
    ],
)
def test_answered_is_the_answered_status_or_billed_seconds_unless_only_the_voicemail_took_it(
    estado, facturados, ultima_accion, atendida
) -> None:
    assert llamadas.atendida(estado, facturados, ultima_accion) is atendida


# --- storage and sync (Postgres) -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("anura_llamadas", TABLES) as engine:
        with engine.begin() as conn:  # the legajos' internos, the only table of theirs the sync reads
            conn.execute(
                text(
                    "CREATE TABLE rrhh_empleado_internos "
                    "(id SERIAL PRIMARY KEY, empleado_id INTEGER NOT NULL, anura_cuenta_id BIGINT NOT NULL UNIQUE)"
                )
            )
        yield engine


@pytest.fixture(autouse=True)
def _clean(pg: Engine) -> Iterator[None]:
    yield
    with pg.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE anura_llamadas, anura_sync_estado, anura_cuentas, anura_control_diario, rrhh_empleado_internos"
            )
        )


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

    def cuentas(self, *, timeout: float | None = None) -> dict[str, int]:
        return {}

    def extra_info(self, cdr_id: int, *, timeout: float | None = None) -> dict[str, str]:
        return {}

    def cuentas_info(self, *, timeout: float | None = None) -> list[dict[str, Any]]:
        return []

    def _get_json(self, what: str, path: str, timeout: float | None) -> Any:
        raise AnuraError(what, status=404)  # no report: the daily check has its own tests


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
    assert detail == {
        "nuevas": 1,
        "atendio_atribuidas": 0,
        "cuentas_anura": 0,
        "control": {"dia": "2026-12-02", "anura": None, "internas": None, "nuestras": 0},
        "backfill_hasta": "2026-11-30",
        "backfill_completo": False,
    }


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


# --- who answered an incoming call routed through a group (cuenta_atendio_id) ----------------------------------


# Captured shape (prod, one group IN call answered via MULTIDIAL), with invented names and ids.
def extra(cdr_id: int, agente: str | None = "Agente1") -> dict[str, Any]:
    info = {"CDRX_ACCOUNT_NAME": "GRUPO A", "CDRX_DIAL_TERMINAL_NAME": "100"}
    if agente is not None:
        info["CDRX_DIAL_ACCOUNT_NAME"] = agente
    return {"action": "MULTIDIAL", "cdrId": cdr_id, "extraInfo": info}


CUENTAS = [{"id": 501, "name": "GRUPO A"}, {"id": 502, "name": "Agente1"}, {"id": 503, "name": "Agente2"}]


def grupo(anura_id: int, minuto: int, **extra_cdr: Any) -> dict[str, Any]:
    """An incoming call to the group, answered, dialed `minuto` minutes after 10:00 today (Buenos Aires): inside the
    recent window of the first run and of the next one (3 h overlap)."""
    campos = {
        "dialTime": f"2026-12-03T10:{minuto:02d}:00-03:00",
        "status": "ANSWER",
        "lastAction": "MULTIDIAL",
        "account": {"id": 501, "name": "GRUPO A"},
    }
    return cdr(anura_id, "IN", **{**campos, **extra_cdr})


class AtendioClient(FakeClient):
    """Anura returning `calls` for the recent window, the accounts list and each call's extra info (the captured
    `extraInfo` object)."""

    def __init__(self, calls: list[dict[str, Any]], infos: dict[int, Any], cuentas: list[dict[str, Any]] = CUENTAS):
        super().__init__({})
        self.calls = calls
        self.infos = infos
        self._cuentas = cuentas
        self.leidas: list[int] = []
        self.cuentas_leidas = 0

    def cdrs(self, desde: datetime, hasta: datetime, *, timeout: float | None = None) -> list[dict[str, Any]]:
        super().cdrs(desde, hasta, timeout=timeout)
        return self.calls

    def cuentas(self, *, timeout: float | None = None) -> dict[str, int]:
        self.cuentas_leidas += 1
        return {c["name"]: c["id"] for c in self._cuentas}

    def extra_info(self, cdr_id: int, *, timeout: float | None = None) -> dict[str, str]:
        self.leidas.append(cdr_id)
        info = self.infos.get(cdr_id, {})
        if isinstance(info, Exception):
            raise info
        return info.get("extraInfo") or {}


def _atendio(pg: Engine) -> dict[int, Any]:
    with pg.connect() as conn:
        return dict(conn.execute(text("SELECT anura_id, cuenta_atendio_id FROM anura_llamadas")).all())


@pytest.fixture()
def _sin_backfill(monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "BACKFILL_DIAS_POR_PASADA", 0)


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_the_answering_account_is_resolved_from_the_extra_info(pg: Engine) -> None:
    client = AtendioClient([grupo(31, 10), grupo(32, 20)], {31: extra(31), 32: extra(32, "Agente2")})

    detail = _sync(pg, client)

    assert _atendio(pg) == {31: 502, 32: 503}
    assert client.cuentas_leidas == 1  # once per run, not once per call
    assert detail["atendio_atribuidas"] == 2
    with pg.connect() as conn:  # the router stays in cuenta_id
        assert conn.execute(text("SELECT cuenta_id FROM anura_llamadas WHERE anura_id = 31")).scalar() == 501


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_an_unknown_or_missing_account_name_stays_null(pg: Engine) -> None:
    client = AtendioClient([grupo(31, 10), grupo(32, 20)], {31: extra(31, "Nadie"), 32: extra(32, None)})

    detail = _sync(pg, client)

    assert _atendio(pg) == {31: None, 32: None}
    assert detail["atendio_atribuidas"] == 0
    # Read once: a call whose extra info names nobody we know is never read again.
    again = AtendioClient([grupo(31, 10), grupo(32, 20)], {31: extra(31), 32: extra(32)})
    _sync(pg, again, now=NOW + timedelta(minutes=5))
    assert again.leidas == []


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_calls_that_name_nobody_never_hold_back_a_newer_call(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "ATENDIO_POR_CORRIDA", 2)
    calls = [grupo(71, 1), grupo(72, 2), grupo(73, 3)]
    infos = {71: extra(71, None), 72: extra(72, None), 73: extra(73)}

    first = AtendioClient(calls, infos)
    _sync(pg, first)
    second = AtendioClient(calls, infos)
    _sync(pg, second, now=NOW + timedelta(minutes=5))

    assert (first.leidas, second.leidas) == ([71, 72], [73])
    assert _atendio(pg) == {71: None, 72: None, 73: 502}


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_a_failed_extra_info_skips_that_call_and_the_run_succeeds(pg: Engine) -> None:
    from app.services.anura.client import AnuraError

    client = AtendioClient([grupo(31, 10), grupo(32, 20)], {31: AnuraError("extra-info", status=500), 32: extra(32)})

    detail = _sync(pg, client)

    assert _atendio(pg) == {31: None, 32: 502}
    assert detail["nuevas"] == 2
    assert _estado(pg)["reconciliado_hasta"] == NOW

    # The failed one is retried on the next run; the attributed one is never read again.
    retry = AtendioClient([grupo(31, 10), grupo(32, 20)], {31: extra(31)})
    _sync(pg, retry, now=NOW + timedelta(minutes=5))
    assert retry.leidas == [31]
    assert _atendio(pg) == {31: 502, 32: 502}


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_attributed_calls_are_never_read_again_and_accounts_are_not_read_without_work(pg: Engine) -> None:
    _sync(pg, AtendioClient([grupo(31, 10)], {31: extra(31)}))

    again = AtendioClient([grupo(31, 10)], {31: extra(31, "Agente2")})
    detail = _sync(pg, again, now=NOW + timedelta(minutes=5))

    assert again.leidas == []
    assert again.cuentas_leidas == 0
    assert _atendio(pg) == {31: 502}  # a re-read of the window keeps the attribution
    assert detail["atendio_atribuidas"] == 0


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_outgoing_and_unanswered_incoming_calls_are_not_read(pg: Engine) -> None:
    calls = [
        cdr(41, "OUT", calling="201", called="011 4321-6789", dialTime="2026-12-03T10:01:00-03:00"),
        grupo(42, 2, status="NO ANSWER", billSeconds=0),
        grupo(43, 3, status="BUSY", billSeconds=0),
        grupo(44, 4, status="NO ANSWER", billSeconds=12),  # billed seconds: answered
    ]
    client = AtendioClient(calls, {44: extra(44)})

    _sync(pg, client)

    assert client.leidas == [44]
    assert _atendio(pg) == {41: None, 42: None, 43: None, 44: 502}


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_a_call_only_the_voicemail_took_is_never_read(pg: Engine) -> None:
    """Nobody answered it (it is a missed call), so there is nobody to name."""
    client = AtendioClient([grupo(65, 5, lastAction="VOICEMAIL"), grupo(66, 6)], {65: extra(65), 66: extra(66)})

    _sync(pg, client)

    assert client.leidas == [66]
    assert _atendio(pg) == {65: None, 66: 502}


@pytest.mark.postgres
def test_a_call_to_a_legajos_own_extension_is_never_read(pg: Engine) -> None:
    """Only calls routed through a group or the IVR need to know who answered: one dialed straight to a seller's
    extension already counts for that seller, and its extra info names nobody else (it would be re-read every run)."""
    with pg.begin() as conn:
        # One person with two internos (owner 14/12): a call to either of them is theirs.
        conn.execute(text("INSERT INTO rrhh_empleado_internos (empleado_id, anura_cuenta_id) VALUES (1, 8), (1, 7)"))
    directa = cdr(61, dialTime="2026-12-03T10:05:00-03:00")  # account 7, a legajo's extension
    segunda = cdr(63, dialTime="2026-12-03T10:07:00-03:00", account={"id": 8, "name": "Ventas2"})  # its second one
    client = AtendioClient([directa, grupo(62, 6), segunda], {61: extra(61), 62: extra(62), 63: extra(63)})

    _sync(pg, client)

    assert client.leidas == [62]
    assert _atendio(pg) == {61: None, 62: 502, 63: None}


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_each_run_reads_a_bounded_number_of_calls_oldest_first(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "ATENDIO_POR_CORRIDA", 2)
    calls = [grupo(50 + i, 10 + i) for i in range(4)]
    infos = {50 + i: extra(50 + i) for i in range(4)}

    first = AtendioClient(calls, infos)
    _sync(pg, first)
    second = AtendioClient(calls, infos)
    _sync(pg, second, now=NOW + timedelta(minutes=5))

    assert first.leidas == [50, 51]
    assert second.leidas == [52, 53]


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_a_rate_limit_stops_the_attribution_and_keeps_the_stored_calls(pg: Engine) -> None:
    from app.services.anura.client import AnuraError, AnuraRateLimitError

    for limite in (AnuraRateLimitError("token", status=429), AnuraError("extra-info", status=429)):
        client = AtendioClient([grupo(31, 10), grupo(32, 20), grupo(33, 30)], {31: extra(31), 32: limite})

        detail = _sync(pg, client)

        assert client.leidas == [31, 32]  # nothing after the rate limit
        assert _atendio(pg) == {31: 502, 32: None, 33: None}
        assert detail["nuevas"] == 3 and detail["atendio_atribuidas"] == 1
        with pg.begin() as conn:
            conn.execute(text("TRUNCATE anura_llamadas, anura_sync_estado"))


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_a_failed_accounts_list_leaves_every_call_null_and_the_run_succeeds(pg: Engine) -> None:
    from app.services.anura.client import AnuraError

    class SinCuentas(AtendioClient):
        def cuentas(self, *, timeout: float | None = None) -> dict[str, int]:
            raise AnuraError("accounts", status=500)

    client = SinCuentas([grupo(31, 10)], {31: extra(31)})

    detail = _sync(pg, client)

    assert _atendio(pg) == {31: None}
    assert detail["nuevas"] == 1 and detail["atendio_atribuidas"] == 0


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_extra_info_is_never_awaited_holding_a_database_connection_and_fits_the_budget(pg: Engine) -> None:
    tomadas: list[int] = []
    timeouts: list[float | None] = []

    class Espia(AtendioClient):
        def extra_info(self, cdr_id: int, *, timeout: float | None = None) -> dict[str, str]:
            tomadas.append(pg.pool.checkedout())
            timeouts.append(timeout)
            return super().extra_info(cdr_id, timeout=timeout)

    client = Espia([grupo(31, 10), grupo(32, 20)], {31: extra(31), 32: extra(32)})
    restantes = iter([200.0, 200.0, 200.0, llamadas.MIN_FETCH_SEG - 1])  # run, call 31, accounts, call 32

    _sync(pg, client, restante=lambda: next(restantes, 0.0))

    assert tomadas == [0]  # the second call had too little budget left to start
    assert timeouts == [llamadas.EXTRA_INFO_TIMEOUT_SEG]
    assert _atendio(pg) == {31: 502, 32: None}


# --- one-off backfill of who answered (app.scripts.backfill_anura_atendio) -----------------------------------------


def _guardada(pg: Engine, anura_id: int, dias_atras: int, direccion: str = "IN", estado: str = "ANSWER") -> None:
    """A call already stored `dias_atras` days before NOW, routed through the group (account 501)."""
    with pg.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO anura_llamadas (anura_id, fecha, direccion, estado, segundos_facturados, cuenta_id, "
                "cuenta_nombre) VALUES (:id, :fecha, :dir, :estado, :seg, 501, 'GRUPO A')"
            ),
            {
                "id": anura_id,
                "fecha": NOW - timedelta(days=dias_atras),
                "dir": direccion,
                "estado": estado,
                "seg": 30 if estado == "ANSWER" else 0,
            },
        )


def _backfill(pg: Engine, client: Any, **opciones: Any) -> tuple[int, list[float], list[str]]:
    from app.scripts import backfill_anura_atendio as script

    pausas: list[float] = []
    lineas: list[str] = []
    datos = {"dias": 30, "lote": 2, "max_lotes": 10, "pausa": 2.0, "pausa_lote": 30.0, **opciones}
    codigo = script.backfill(_factory(pg), client, ahora=NOW, dormir=pausas.append, informar=lineas.append, **datos)
    return codigo, pausas, lineas


@pytest.mark.postgres
def test_the_backfill_attributes_the_last_30_days_in_slow_small_batches(pg: Engine) -> None:
    for anura_id, dias in ((81, 3), (82, 10), (83, 29)):
        _guardada(pg, anura_id, dias)
    _guardada(pg, 84, 40)  # older than 30 days: untouched
    _guardada(pg, 85, 5, direccion="OUT")  # outgoing: never read
    _guardada(pg, 86, 5, estado="NO ANSWER")  # unanswered: never read
    client = AtendioClient([], {81: extra(81), 82: extra(82, "Agente2"), 83: extra(83, None)})

    codigo, pausas, lineas = _backfill(pg, client)

    assert codigo == 0
    assert sorted(client.leidas) == [81, 82, 83]
    assert _atendio(pg) == {81: 502, 82: 503, 83: None, 84: None, 85: None, 86: None}
    # Batches of 2 then 1: a pause before each read after the first, and one after each batch.
    assert pausas == [2.0, 30.0, 30.0]
    assert lineas[-1] == "Listo: no queda nada pendiente."


@pytest.mark.postgres
def test_the_backfill_resumes_where_it_stopped_and_never_rereads(pg: Engine) -> None:
    for anura_id in (91, 92, 93):
        _guardada(pg, anura_id, 7)
    infos = {i: extra(i) for i in (91, 92, 93)}
    primero = AtendioClient([], infos)
    assert _backfill(pg, primero, lote=1, max_lotes=1)[0] == 0
    segundo = AtendioClient([], infos)

    codigo, _, lineas = _backfill(pg, segundo)

    assert codigo == 0
    assert len(primero.leidas) == 1 and set(primero.leidas).isdisjoint(segundo.leidas)
    assert _atendio(pg) == {91: 502, 92: 502, 93: 502}
    otra = AtendioClient([], infos)
    assert _backfill(pg, otra)[2] == ["Listo: no queda nada pendiente."] and otra.leidas == []


@pytest.mark.postgres
def test_backfill_batches_without_progress_stop_with_exit_1(pg: Engine) -> None:
    from app.services.anura.client import AnuraError

    for anura_id in range(100, 110):
        _guardada(pg, anura_id, 7)
    client = AtendioClient([], {i: AnuraError("extra-info", status=429) for i in range(100, 110)})

    codigo, _, lineas = _backfill(pg, client)

    assert codigo == 1
    assert len(client.leidas) == 3  # the rate limit ends each batch at its first read; three batches, then stop
    assert set(_atendio(pg).values()) == {None}
    assert "Sin avance" in lineas[-1]


@pytest.mark.postgres
def test_calls_that_always_fail_never_block_the_others(pg: Engine) -> None:
    from app.services.anura.client import AnuraError

    _guardada(pg, 111, 9)  # oldest: Anura answers 500 every time
    _guardada(pg, 112, 8)  # 404: Anura has no extra info for it, read once and never again
    _guardada(pg, 113, 7)
    infos = {111: AnuraError("extra-info", status=500), 112: AnuraError("extra-info", status=404), 113: extra(113)}
    client = AtendioClient([], infos)

    codigo, _, lineas = _backfill(pg, client, lote=1)

    assert codigo == 1
    assert sorted(client.leidas) == [111, 112, 113]  # each one once
    assert _atendio(pg) == {111: None, 112: None, 113: 502}
    assert lineas[-1] == "Quedan 1 que fallaron: volvé a correrlo más tarde."
    with pg.connect() as conn:  # only the 500 is left to retry
        leidas = text("SELECT anura_id FROM anura_llamadas WHERE atendio_leido_at IS NULL")
        assert [r[0] for r in conn.execute(leidas)] == [111]


# --- Anura's accounts with their extensions, the internos' labels (owner 14/12) ----------------------------------


class _Token:
    def access_token(self) -> str:
        return "access-x"

    def invalidate(self) -> None:
        pass


class CuentasClient(FakeClient):
    """Anura answering the captured accounts list (`GET /tenants/config/accounts/info`), or raising `error`."""

    def __init__(self, error: Exception | None = None) -> None:
        super().__init__({})
        self.error = error
        self.pedidas: list[float | None] = []

    def cuentas_info(self, *, timeout: float | None = None) -> list[dict[str, Any]]:
        self.pedidas.append(timeout)
        if self.error is not None:
            raise self.error
        respuesta = httpx.Response(200, content=ACCOUNTS_INFO.read_bytes())
        anura = AnuraClient("https://api.test", _Token(), transport=httpx.MockTransport(lambda _: respuesta))
        return anura.cuentas_info(timeout=timeout)


def _cuentas(pg: Engine) -> dict[int, tuple]:
    with pg.connect() as conn:
        filas = conn.execute(text("SELECT id, nombre, extension, tipo FROM anura_cuentas"))
        return {r[0]: tuple(r[1:]) for r in filas}


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_the_accounts_are_stored_with_their_extension_and_type(pg: Engine) -> None:
    with pg.begin() as conn:  # a row read two days ago is updated, never duplicated
        conn.execute(
            text("INSERT INTO anura_cuentas (id, nombre, extension, actualizado_at) VALUES (9400, 'Viejo', '1', :at)"),
            {"at": NOW - timedelta(days=2)},
        )
    client = CuentasClient()

    detail = _sync(pg, client)

    assert detail["cuentas_anura"] == 6
    assert len(client.pedidas) == 1 and client.pedidas[0] is not None  # bounded by the run's budget
    assert _cuentas(pg) == {
        9400: ("Recepcion", "400", "Usuario"),
        9101: ("Ventas2", "101", "Usuario"),
        9502: ("Persona Inventada", "502", "Usuario"),
        9102: ("VENTAS", "102", "Grupo"),
        9103: ("PREATENDEDOR PRINICIPAL", "103", "Preatendedor"),
        9334: ("Mi Correo de Voz", "334", "Voicemail"),
    }
    with pg.connect() as conn:
        assert conn.execute(text("SELECT DISTINCT actualizado_at FROM anura_cuentas")).scalars().all() == [NOW]


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_the_accounts_are_read_at_most_once_a_day(pg: Engine) -> None:
    _sync(pg, CuentasClient())
    luego = CuentasClient()
    assert _sync(pg, luego, now=NOW + timedelta(hours=23))["cuentas_anura"] == 0
    assert luego.pedidas == []

    otro_dia = CuentasClient()
    assert _sync(pg, otro_dia, now=NOW + timedelta(hours=24, minutes=5))["cuentas_anura"] == 6
    assert len(otro_dia.pedidas) == 1


class VaciaClient(CuentasClient):
    """Anura answering an empty accounts list."""

    def cuentas_info(self, *, timeout: float | None = None) -> list[dict[str, Any]]:
        self.pedidas.append(timeout)
        return []


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_an_empty_accounts_list_is_not_asked_again_the_same_day(pg: Engine) -> None:
    vacia = VaciaClient()
    assert _sync(pg, vacia)["cuentas_anura"] == 0
    assert len(vacia.pedidas) == 1
    assert _estado(pg)["cuentas_leidas_at"] == NOW

    luego = CuentasClient()
    assert _sync(pg, luego, now=NOW + timedelta(hours=23))["cuentas_anura"] == 0
    assert luego.pedidas == []
    assert _sync(pg, CuentasClient(), now=NOW + timedelta(hours=24, minutes=5))["cuentas_anura"] == 6


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
@pytest.mark.parametrize("error", [AnuraError("accounts-info", status=500), AnuraError("accounts-info", status=429)])
def test_a_failed_accounts_read_never_breaks_the_call_sync(pg: Engine, error: AnuraError) -> None:
    client = CuentasClient(error)
    client.por_dia = {date(2026, 12, 2): [cdr(70, dialTime="2026-12-02T10:00:00-03:00")]}

    detail = _sync(pg, client)

    assert (detail["nuevas"], detail["cuentas_anura"]) == (1, 0)
    assert _cuentas(pg) == {}
    # Nothing was stored: the next run asks again.
    again = CuentasClient()
    assert _sync(pg, again, now=NOW + timedelta(minutes=5))["cuentas_anura"] == 6


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_a_refused_token_on_the_accounts_read_propagates(pg: Engine) -> None:
    with pytest.raises(AnuraTokenError):
        _sync(pg, CuentasClient(AnuraTokenError("token", status=401)))


@pytest.mark.postgres
@pytest.mark.usefixtures("_sin_backfill")
def test_the_accounts_are_not_read_without_time_left_or_after_a_stop(pg: Engine) -> None:
    sin_tiempo = CuentasClient()
    restantes = iter([200.0])  # the recent window takes it; nothing is left for the accounts
    _sync(pg, sin_tiempo, restante=lambda: next(restantes, 0.0))
    detenido = CuentasClient()
    _sync(pg, detenido, stop=lambda: True)

    assert sin_tiempo.pedidas == [] and detenido.pedidas == []


# --- the daily check against Anura's own report (anura-registro-llamadas) ----------------------------------------

AYER = date(2026, 12, 2)


class ControlClient(FakeClient):
    """Anura with a report of `total` calls for a day; `tarde` are calls its history lists only when read again."""

    def __init__(self, total: Any, tarde: list[dict[str, Any]] | None = None) -> None:
        super().__init__({})
        self.total = total
        self.tarde = tarde or []
        self.informes: list[tuple[date, str]] = []
        self.releidos = 0

    def cdrs(self, desde: datetime, hasta: datetime, *, timeout: float | None = None) -> list[dict[str, Any]]:
        self.releidos += 1
        return self.tarde

    def _get_json(self, what: str, path: str, timeout: float | None) -> Any:
        params = httpx.URL(path).params
        self.informes.append((date.fromisoformat(params["startDate"][:10]), params["direction"]))
        if isinstance(self.total, Exception):
            raise self.total
        return [{"name": "ANSWER", "value": float(self.total)}] if params["direction"] == "all" else None


def _controlar(pg: Engine, client: Any, now: datetime = NOW, restante: float = 200.0) -> Any:
    return llamadas.controlar_dia(
        _factory(pg), client, now=now, should_stop=lambda: False, tiempo_restante=lambda: restante
    )


def _control(pg: Engine) -> list[tuple[Any, ...]]:
    with Session(pg) as db:
        hechos = db.query(AnuraControlDiario).filter(AnuraControlDiario.listo).order_by(AnuraControlDiario.dia)
        return [(c.dia, c.anura, c.nuestras) for c in hechos]


def test_a_day_that_matches_is_checked_once_without_reading_it_again(pg: Engine, monkeypatch) -> None:
    monkeypatch.setattr(llamadas, "CONTROL_DIAS", 1)
    with Session(pg) as db:
        llamadas.guardar(db, [cdr(1), cdr(2), cdr(3, dialTime="2026-12-03T00:00:00-03:00")])
        db.commit()
    client = ControlClient(2)

    _controlar(pg, client)
    _controlar(pg, client)

    assert client.informes == [(AYER, "all"), (AYER, "internal")] and client.releidos == 0
    assert _control(pg) == [(AYER, 2, 2)]


def test_a_day_that_differs_is_read_again_first_and_only_a_real_difference_stays(pg: Engine) -> None:
    _controlar(pg, ControlClient(1, tarde=[cdr(5)]))
    assert _control(pg) == [(AYER, 1, 1)]  # the late call is stored: nothing to warn about

    manana = NOW + timedelta(days=1)
    _controlar(pg, ControlClient(4), now=manana)
    assert _control(pg)[1] == (date(2026, 12, 3), 4, 0)


def test_the_days_an_outage_left_unchecked_are_checked_afterwards_one_per_run(pg: Engine) -> None:
    client = ControlClient(0)
    for _ in range(llamadas.CONTROL_DIAS + 2):
        _controlar(pg, client)
    dias = [dia for dia, direccion in client.informes if direccion == "all"]
    assert dias == [AYER - timedelta(days=n) for n in range(7)]


def test_a_difference_survives_a_refused_re_read(pg: Engine) -> None:
    class SinRelectura(ControlClient):
        def cdrs(self, desde: datetime, hasta: datetime, *, timeout: float | None = None) -> list[dict[str, Any]]:
            raise AnuraError("cdrs", status=403)

    _controlar(pg, SinRelectura(4))
    assert _control(pg) == [(AYER, 4, 0)]


@pytest.mark.parametrize(
    ("error", "guardado"),
    [
        (AnuraError("calls-status", status=404), [(AYER, None, 0)]),  # refused: unknown, never asked again
        (AnuraError("calls-status", status=429), []),
        (AnuraError("calls-status", status=500), []),
        (AnuraError("calls-status", kind="ReadTimeout"), []),
    ],
)
def test_a_failed_report_never_breaks_the_sync(pg: Engine, error: AnuraError, guardado: list[Any]) -> None:
    assert llamadas.sincronizar(_factory(pg), ControlClient(error), now=NOW, should_stop=lambda: False)
    assert _control(pg) == guardado


def test_a_refused_token_on_the_report_propagates(pg: Engine) -> None:
    with pytest.raises(AnuraTokenError):
        _controlar(pg, ControlClient(AnuraTokenError("token", status=400)))


def test_the_day_is_not_checked_before_three_in_the_morning_nor_without_time(pg: Engine) -> None:
    client = ControlClient(0)
    assert _controlar(pg, client, now=datetime(2026, 12, 3, 5, 59, tzinfo=UTC)) is None  # 02:59 in Buenos Aires
    assert _controlar(pg, client, restante=5.0) is None
    assert client.informes == [] and _control(pg) == []


def _intentar(pg: Engine, client: Any, minutos: range) -> None:
    for m in minutos:
        _controlar(pg, client, now=NOW + timedelta(minutes=m))


def test_a_failing_report_is_asked_again_ever_later_and_given_up_after_six_tries(pg: Engine) -> None:
    client = ControlClient(AnuraError("calls-status", kind="InvalidJSON"))
    _intentar(pg, client, range(0, 60, 5))
    assert client.informes == [(AYER, "all")]  # not every five minutes

    _intentar(pg, client, range(60, 18 * 60, 5))  # 1, 2, 4 and 8 hours apart: an outage of a day does not lose it
    assert client.informes.count((AYER, "all")) == 5
    assert _control(pg) == []

    _intentar(pg, client, range(18 * 60, 48 * 60, 30))
    assert client.informes.count((AYER, "all")) == 6
    assert (AYER, None, 0) in _control(pg)  # unknown, never asked again


def test_while_a_day_waits_the_others_get_their_turn_one_request_an_hour(pg: Engine) -> None:
    client = ControlClient(AnuraError("calls-status", status=503))
    _intentar(pg, client, range(0, 4 * 60, 5))
    ayer, antes, tercero = (AYER - timedelta(days=n) for n in range(3))
    assert [dia for dia, _ in client.informes] == [ayer, ayer, antes, ayer]
    _intentar(pg, client, range(4 * 60, 6 * 60, 5))
    assert [dia for dia, _ in client.informes][4:] == [antes, tercero]


def test_a_report_that_comes_back_within_the_tries_is_stored(pg: Engine) -> None:
    _controlar(pg, ControlClient(AnuraError("calls-status", status=503)))
    assert _control(pg) == []
    _controlar(pg, ControlClient(0), now=NOW + timedelta(hours=1))
    assert _control(pg) == [(AYER, 0, 0)]


def test_a_difference_is_kept_when_the_re_read_never_works(pg: Engine) -> None:
    class SinRelectura(ControlClient):
        def cdrs(self, desde: datetime, hasta: datetime, *, timeout: float | None = None) -> list[dict[str, Any]]:
            raise AnuraError("cdrs", kind="ReadTimeout")

    _intentar(pg, SinRelectura(4), range(0, 32 * 60, 30))
    assert (AYER, 4, 0) in _control(pg)
