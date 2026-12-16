"""Mobile punch after midnight, owner (16/12): 'si querés fichar salida después de las 12 de la noche no podés'.

The mobile screen offers the type the backend suggests. A punch between 00:00 and 03:00 with an open entrada from
the previous day is that day's salida; from 03:00 on it is a new day's entrada.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.models.rrhh_empleado import RRHHEmpleado
from app.models.rrhh_fichada import RRHHFichada
from app.routers.rrhh_fichaje_mobile import _sugerencia_tipo
from app.services.rrhh_jornada import TZ


@pytest.fixture()
def empleado(db):
    emp = RRHHEmpleado(nombre="Noche", apellido="ML", dni="2001", legajo="L2001", fecha_ingreso=date(2026, 1, 1))
    db.add(emp)
    db.commit()
    return emp


def _local(texto: str) -> datetime:
    return datetime.fromisoformat(texto).replace(tzinfo=TZ)


def _fichar(db, empleado, texto: str) -> None:
    ts = _local(texto).astimezone(timezone.utc)
    db.add(RRHHFichada(empleado_id=empleado.id, timestamp=ts, tipo="entrada", origen="mobile"))
    db.commit()


def test_after_midnight_with_an_open_entrada_the_suggestion_is_salida(db, empleado):
    _fichar(db, empleado, "2026-12-15T15:00")
    assert _sugerencia_tipo(db, empleado.id, ahora=_local("2026-12-16T01:30")) == "salida"


def test_from_0300_on_the_suggestion_is_a_new_entrada(db, empleado):
    _fichar(db, empleado, "2026-12-15T15:00")
    assert _sugerencia_tipo(db, empleado.id, ahora=_local("2026-12-16T07:30")) == "entrada"


def test_the_day_shift_still_gets_salida_after_its_entrada(db, empleado):
    _fichar(db, empleado, "2026-12-16T08:00")
    assert _sugerencia_tipo(db, empleado.id, ahora=_local("2026-12-16T17:00")) == "salida"
    assert _sugerencia_tipo(db, empleado.id, ahora=_local("2026-12-16T07:00")) == "entrada"


def test_night_shift_on_consecutive_days_still_suggests_salida_after_midnight(db, empleado):
    # ML night shift every day: whether yesterday is still open depends on the nights before it, so the context has
    # to reach back past them (to a day off), not just to yesterday.
    for texto in (
        "2026-12-12T15:00",
        "2026-12-13T01:00",
        "2026-12-13T15:00",
        "2026-12-14T01:10",
        "2026-12-14T15:00",
        "2026-12-15T01:20",
        "2026-12-15T15:00",
    ):
        _fichar(db, empleado, texto)
    assert _sugerencia_tipo(db, empleado.id, ahora=_local("2026-12-16T01:30")) == "salida"
