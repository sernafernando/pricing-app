"""The review script's type fixes follow the work-day rule and touch only Hikvision punches."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy.exc import OperationalError

import app.scripts.rrhh_fichadas_revision as rev
from app.models.rrhh_fichada import RRHHFichada
from app.scripts.rrhh_fichadas_revision import aplicar, cargar_fichadas, mantenidas, tipos_a_corregir
from app.services.rrhh_jornada import TZ


@dataclass
class F:
    id: int
    timestamp: datetime
    tipo: str
    origen: str = "hikvision"
    empleado_id: int | None = 1003
    hikvision_employee_no: str | None = None


def _ts(dia: int, hora: str) -> datetime:
    h, m = hora.split(":")
    return datetime(2026, 12, dia, int(h), int(m), tzinfo=TZ)


def test_the_owners_14_12_gets_its_last_punch_as_salida():
    filas = [F(1, _ts(14, "08:01"), "entrada"), F(2, _ts(14, "10:15"), "entrada"), F(3, _ts(14, "17:22"), "entrada")]
    assert [(f.id, nuevo) for f, nuevo in tipos_a_corregir(filas)] == [(3, "salida")]


def test_an_alternated_lunch_salida_goes_back_to_entrada_and_other_sources_are_untouched():
    filas = [
        F(1, _ts(15, "08:00"), "entrada"),
        F(2, _ts(15, "12:00"), "salida"),
        F(3, _ts(15, "18:00"), "entrada", origen="manual"),
    ]
    assert [(f.id, nuevo) for f, nuevo in tipos_a_corregir(filas)] == [(2, "entrada")]


def test_a_night_shift_exit_after_midnight_becomes_the_previous_days_salida():
    filas = [F(1, _ts(15, "15:00"), "entrada"), F(2, _ts(16, "01:30"), "entrada")]
    assert [(f.id, nuevo) for f, nuevo in tipos_a_corregir(filas)] == [(2, "salida")]


# --- Against the database: --desde, context day, batches --------------------------------------------------------


def _guardar(db, local: str, tipo: str, origen: str = "hikvision") -> RRHHFichada:
    ts = datetime.fromisoformat(local).replace(tzinfo=TZ).astimezone(timezone.utc)
    f = RRHHFichada(empleado_id=None, hikvision_employee_no="77", timestamp=ts, tipo=tipo, origen=origen)
    db.add(f)
    db.commit()
    return f


def test_desde_is_a_local_day_and_the_week_before_is_loaded_as_context(db):
    # 14/12 15:00 is an open entrada; 15/12 01:30 closes it (night shift). Only 15/12 on is reviewed: the 14/12 row
    # is context, so its wrong stored type is left alone. A UTC-midnight filter would miss 15:00 and keep 01:30 an
    # entrada.
    _guardar(db, "2026-12-07 09:00", "entrada")  # 8 days before: outside the context week
    contexto = _guardar(db, "2026-12-14 15:00", "salida")
    salida = _guardar(db, "2026-12-15 01:30", "entrada")
    cargadas = cargar_fichadas(db, date(2026, 12, 15))
    assert {f.id for f in cargadas} == {contexto.id, salida.id}
    assert [(f.id, nuevo) for f, nuevo in tipos_a_corregir(cargadas, desde=date(2026, 12, 15))] == [
        (salida.id, "salida")
    ]


def test_aplicar_commits_in_batches_and_reports_changed_and_failed(db, monkeypatch):
    filas = [_guardar(db, f"2026-12-15 0{h}:00", "salida") for h in range(5, 10)]
    cambios = [(f, "entrada") for f in filas]
    commits = []
    original = db.commit
    monkeypatch.setattr(db, "commit", lambda: (commits.append(1), original())[1])
    escribir = rev._escribir_lote
    llamadas = []

    def falla_el_segundo(sesion, lote):
        llamadas.append(len(lote))
        if len(llamadas) == 2:
            raise OperationalError("UPDATE", {}, Exception("lock timeout"))
        escribir(sesion, lote)

    monkeypatch.setattr(rev, "_escribir_lote", falla_el_segundo)
    assert aplicar(db, cambios, lote=2) == {"changed": 3, "failed": 2}
    assert llamadas == [2, 2, 1] and len(commits) == 2
    db.expire_all()
    assert [f.tipo for f in filas] == ["entrada", "entrada", "salida", "salida", "entrada"]


# --- The 4 manual punches the owner keeps as they are (real-shaped, prod 2026-05) ---------------------------------


def _dia(local: str) -> datetime:
    return datetime.fromisoformat(local).replace(tzinfo=TZ)


def _fila(id_, local, tipo, origen, emp):
    return F(id_, _dia(local), tipo, origen=origen, empleado_id=emp)


DIAS_MAYO = [
    # Paredes 13/05: 6919 typed without the +3h, 6920 retried with it.
    _fila(6886, "2026-05-13 10:01:18", "entrada", "hikvision", 15),
    _fila(6919, "2026-05-13 13:00", "salida", "manual", 15),
    _fila(6920, "2026-05-13 16:00", "salida", "manual", 15),
    # Proietti 19/05.
    _fila(7077, "2026-05-19 02:00", "entrada", "manual", 28),
    _fila(7078, "2026-05-19 05:00", "entrada", "manual", 28),
    _fila(7108, "2026-05-19 17:00", "salida", "manual", 28),
    _fila(7070, "2026-05-19 17:08:39", "entrada", "hikvision", 28),
    # Gomez 27/05: 7293 typed without the +3h, 7294 retried with it.
    _fila(7293, "2026-05-27 06:20", "entrada", "manual", 18),
    _fila(7294, "2026-05-27 09:20", "entrada", "manual", 18),
    _fila(7333, "2026-05-27 18:01", "salida", "manual", 18),
    _fila(7307, "2026-05-27 18:01:50", "entrada", "hikvision", 18),
]


def test_the_kept_punches_show_the_same_time_and_their_days_keep_todays_hours():
    filas = {r["id"]: r for r in mantenidas(DIAS_MAYO)}
    assert {i: r["hora_despues"] for i, r in filas.items()} == {
        6919: "2026-05-13 13:00",
        7077: "2026-05-19 02:00",
        7078: "2026-05-19 05:00",
        7293: "2026-05-27 06:20",
    }
    assert all(r["hora_hoy"] == r["hora_despues"] for r in filas.values())
    # Gomez 27/05: 11h41m today and after.
    assert (filas[7293]["minutos_hoy"], filas[7293]["minutos_despues"], filas[7293]["por_estas"]) == (701, 701, False)
    # Proietti 19/05: 15h00m -> 15h08m, from the 17:08 Hikvision punch becoming the last one, not from 7077/7078.
    for i in (7077, 7078):
        assert (filas[i]["minutos_hoy"], filas[i]["minutos_despues"], filas[i]["por_estas"]) == (900, 908, False)
    # Paredes 13/05 (real seconds, 10:01:18): 2h58m -> 5h58m, because 6919 stops pairing as a salida (now in the
    # middle, not counted). The owner keeps the normal rule (2026-12-16).
    assert (filas[6919]["minutos_hoy"], filas[6919]["minutos_despues"], filas[6919]["por_estas"]) == (178, 358, True)


def test_the_review_never_rewrites_a_kept_manual_punch():
    assert not any(f.id in (6919, 7077, 7078, 7293) for f, _ in tipos_a_corregir(DIAS_MAYO))
