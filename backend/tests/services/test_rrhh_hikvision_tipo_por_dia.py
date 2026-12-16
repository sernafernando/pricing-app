"""Regression: an exit punch synced in a later run was stored as "entrada".

The device sends no entry/exit: every punch arrives as "entrada" and the sync alternates them per employee and day
(1st entrada, 2nd salida, ...). The scheduled sync reads from the last stored punch minus one hour, and it used to
alternate only the punches inside that window. A punch whose earlier same-day punches were stored by a previous run
was therefore the 1st of its group and became "entrada". In prod on 2026-12-15, 17 of the day's exits showed as
entries. Shape of a real case (employee 16): 08:01:15 synced in the 09:00 run, 17:03:46 synced in the 19:00 run,
which read from 16:00.
"""

from __future__ import annotations

from datetime import datetime

from app.models.rrhh_fichada import RRHHFichada
from app.services.rrhh_hikvision_client import ART_TZ, HikvisionClient
from app.services.rrhh_jornada import hora_local


def _client(db, monkeypatch, eventos: list[dict]) -> HikvisionClient:
    client = HikvisionClient(db)
    client.host, client.port, client.username, client.password = "device.local", 80, "admin", "secret"

    def _make_request(method, path, json_body=None):
        return {
            "AcsEvent": {
                "searchID": "s",
                "totalMatches": len(eventos),
                "responseStatusStrg": "OK",
                "InfoList": eventos,
            }
        }

    monkeypatch.setattr(client, "_make_request", _make_request)
    return client


def _evento(serial: str, hora: str, employee_no: str = "16") -> dict:
    return {"serialNo": serial, "employeeNoString": employee_no, "time": f"2026-12-15T{hora}", "deviceName": "door"}


def _tipos(db, employee_no: str = "16") -> list[tuple[str, str]]:
    filas = (
        db.query(RRHHFichada)
        .filter(RRHHFichada.hikvision_employee_no == employee_no)
        .order_by(RRHHFichada.timestamp)
        .all()
    )
    return [(hora_local(f.timestamp).strftime("%H:%M:%S"), f.tipo) for f in filas]


def test_an_exit_synced_in_a_later_run_is_a_salida(db, monkeypatch):
    _client(db, monkeypatch, [_evento("1", "08:01:15")]).sync_fichadas(datetime(2026, 12, 15, 7, 0, tzinfo=ART_TZ))
    db.commit()

    _client(db, monkeypatch, [_evento("2", "17:03:46")]).sync_fichadas(datetime(2026, 12, 15, 16, 0, tzinfo=ART_TZ))
    db.commit()

    assert _tipos(db) == [("08:01:15", "entrada"), ("17:03:46", "salida")]


def test_four_punches_across_three_runs_first_and_last_decide(db, monkeypatch):
    # Employee 9 shape: in at 07:59, two punches at lunch (same run), out at 18:10.
    runs = [
        ([_evento("a", "07:59:31", "9")], 6),
        ([_evento("b", "12:20:40", "9"), _evento("c", "13:05:35", "9")], 11),
        ([_evento("d", "18:10:02", "9")], 17),
    ]
    for eventos, desde in runs:
        _client(db, monkeypatch, eventos).sync_fichadas(datetime(2026, 12, 15, desde, 0, tzinfo=ART_TZ))
        db.commit()

    # First entrada, last salida; the lunch punches stay stored as "entrada" and do not count (owner rule).
    assert [t for _, t in _tipos(db, "9")] == ["entrada", "entrada", "entrada", "salida"]


def test_the_first_punch_of_the_next_day_is_an_entrada(db, monkeypatch):
    _client(db, monkeypatch, [_evento("1", "08:00:00"), _evento("2", "17:00:00")]).sync_fichadas(
        datetime(2026, 12, 15, 7, 0, tzinfo=ART_TZ)
    )
    db.commit()
    siguiente = {"serialNo": "3", "employeeNoString": "16", "time": "2026-12-16T08:05:00", "deviceName": "door"}
    _client(db, monkeypatch, [siguiente]).sync_fichadas(datetime(2026, 12, 15, 16, 0, tzinfo=ART_TZ))
    db.commit()

    assert [t for _, t in _tipos(db)] == ["entrada", "salida", "entrada"]


def test_a_sync_without_desde_only_reclassifies_today_not_the_whole_history(db, monkeypatch):
    # The manual sync passes no desde: the device is read from today 00:00 (ART), and only today's work days may be
    # reclassified. Old days are left as stored (a whole-history rewrite on every sync).
    from datetime import timezone

    viejo = datetime(2026, 12, 10, 8, 0, tzinfo=ART_TZ)
    for hora in (8, 17):
        db.add(
            RRHHFichada(
                hikvision_employee_no="16",
                timestamp=viejo.replace(hour=hora).astimezone(timezone.utc),
                tipo="entrada",
                origen="hikvision",
                event_id=f"old-{hora}",
            )
        )
    db.commit()
    hoy = datetime.now(ART_TZ).strftime("%Y-%m-%d")
    evento = {"serialNo": "9", "employeeNoString": "16", "time": f"{hoy}T09:00:00", "deviceName": "door"}
    _client(db, monkeypatch, [evento]).sync_fichadas()
    db.commit()

    assert _tipos(db)[:2] == [("08:00:00", "entrada"), ("17:00:00", "entrada")]


def test_a_late_punch_for_yesterday_fixes_yesterday_in_todays_run(db, monkeypatch):
    # Yesterday's 08:00 was stored by yesterday's run; its 17:00 only reaches the device read today (no desde). The
    # run must reclassify every day that received a new punch, not just today.
    from datetime import timedelta

    ayer = (datetime.now(ART_TZ) - timedelta(days=1)).strftime("%Y-%m-%d")
    entrada = {"serialNo": "a1", "employeeNoString": "16", "time": f"{ayer}T08:00:00", "deviceName": "door"}
    salida = {"serialNo": "a2", "employeeNoString": "16", "time": f"{ayer}T17:00:00", "deviceName": "door"}
    _client(db, monkeypatch, [entrada]).sync_fichadas(datetime.fromisoformat(f"{ayer}T07:00:00").replace(tzinfo=ART_TZ))
    db.commit()
    _client(db, monkeypatch, [salida]).sync_fichadas()
    db.commit()

    assert _tipos(db) == [("08:00:00", "entrada"), ("17:00:00", "salida")]
