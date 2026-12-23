"""Productos / admin: each screen that calls a route keeps a real 200 with its permission (security, same class as
#2742; the denials and the caller map are in `test_productos_permisos.py`). The product is the one the calculator tests
price (`tests/integration/test_precios_calc_costo_permiso.py`: cost, commissions, lists), so every calculator answers
for real; the version written / deleted is a throwaway one. Invented data."""

from __future__ import annotations

from datetime import date

import pytest

from app.models.comision_versionada import ComisionVersion
from tests.costo_si_lista import actuales_lista, costo_si_lista  # noqa: F401  (fixtures)
from tests.integration.test_precios_calc_costo_permiso import ITEM, producto  # noqa: F401  (fixture)
from tests.routers.test_productos_permisos import ENDPOINTS, llamar

pytestmark = pytest.mark.usefixtures("costo_si_lista")


@pytest.fixture(autouse=True)
def _sin_mlwebhook(monkeypatch):
    from app.services import envio_real_service

    monkeypatch.setattr(envio_real_service, "_query_list_cost_by_mla", lambda mla_ids: {})


@pytest.fixture()
def ids(db, producto) -> dict:  # noqa: F811 - the imported fixture
    version = ComisionVersion(nombre="Para borrar", fecha_desde=date(2099, 6, 1), activo=True)
    db.add(version)
    db.commit()
    return {"item": ITEM, "version": version.id}


CASOS = [(m, u, b, p) for m, u, b, permisos in ENDPOINTS for p in permisos]


@pytest.mark.parametrize("metodo, url, body, permiso", CASOS)
def test_each_screen_that_calls_it_gets_a_real_answer(
    client, auth_headers, rol_ventas, grant_permiso, ids, metodo, url, body, permiso
):
    grant_permiso(rol_ventas, permiso)
    r = llamar(client, auth_headers, metodo, url, body, ids)
    assert r.status_code in (200, 201), (metodo, url, permiso, r.status_code, r.text[:300])  # 201: a creation
