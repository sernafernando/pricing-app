"""The overtime screen's 'completar fichada' is typed in local time, like the Horarios manual punch (owner 16/12:
'al cargar la entrada/salida hay que ponerle 3 horas de más'). The punch is stored as the UTC instant."""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.models.rrhh_fichada import RRHHFichada
from app.services import rrhh_horas_extras_service as service_module
from app.services.rrhh_horas_extras_service import HorasExtrasService


class _Parar(Exception):
    pass


class _Db:
    def __init__(self) -> None:
        self.agregadas: list = []

    def add(self, obj) -> None:
        self.agregadas.append(obj)

    def flush(self) -> None:
        raise _Parar  # the punch is built; the recalculation after it is not this test's business


def test_a_completed_punch_typed_at_1722_is_stored_as_1722_local(monkeypatch):
    db = _Db()
    servicio = HorasExtrasService(db)
    error = service_module.EstadoHE.ERROR_FICHADAS.value
    bloque = SimpleNamespace(estado=error, empleado_id=7, fecha=date(2026, 12, 14))
    monkeypatch.setattr(servicio, "_get_bloque_or_404", lambda he_id: bloque)
    monkeypatch.setattr(servicio, "_get_config", lambda: None)

    with pytest.raises(_Parar):
        servicio.completar_fichada_faltante(1, 1, datetime(2026, 12, 14, 17, 22), "salida", "olvido")

    (fichada,) = [o for o in db.agregadas if isinstance(o, RRHHFichada)]
    assert fichada.timestamp == datetime(2026, 12, 14, 20, 22, tzinfo=timezone.utc)
