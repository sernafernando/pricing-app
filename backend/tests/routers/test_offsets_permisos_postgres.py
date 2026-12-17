"""Offsets: each screen that calls a read keeps a real 200 with its permission (security, same class as #2742; the
denials and the caller map are in `test_offsets_permisos.py`). On Postgres, as production, so a 500 behind the gate can
never pass as "allowed". One group with one offset, so the per-id reads find something. Invented data."""

from __future__ import annotations

from datetime import date

import pytest

from app.models.offset_ganancia import OffsetGanancia
from app.models.offset_grupo import OffsetGrupo
from tests.routers._pg_app import engine  # noqa: F401 - the fixture, by name
from tests.routers.test_offsets_permisos import ENDPOINTS

pytestmark = pytest.mark.postgres


@pytest.fixture()
def ids(db) -> dict[str, int]:
    grupo = OffsetGrupo(nombre="Grupo inventado")
    db.add(grupo)
    db.flush()
    offset = OffsetGanancia(
        marca="MARCA INVENTADA", monto=100.0, fecha_desde=date(2026, 12, 1), grupo_id=grupo.id, max_unidades=10
    )
    db.add(offset)
    db.commit()
    return {"grupo": grupo.id, "offset": offset.id}


@pytest.mark.parametrize("url, permiso", [(u, p) for u, permisos in ENDPOINTS for p in permisos])
def test_each_screen_that_calls_it_gets_a_real_answer(
    client, auth_headers, rol_ventas, grant_permiso, ids, url, permiso
):
    grant_permiso(rol_ventas, permiso)
    r = client.get(url.format(**ids), headers=auth_headers)
    assert r.status_code == 200, (url, permiso, r.status_code, r.text[:300])
