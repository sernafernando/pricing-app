"""Each module the owner wants to hide from the TP-Link role has its own permission (owner 21/12: "Cumpleaños no
debería verlo. Calendario no debería verlo. ... ml Ads no debería verlo y no puedo sacarselo, no entiendo porque no
tiene un permiso propio ... las notificaciones no deberían verlas").

Without the module's own permission its endpoints answer 403 before doing anything else; with it they behave as
before. Mis pendientes, Novedades and Ayuda have no endpoint of their own (they are gated in the menu and the route).
"""

from __future__ import annotations

import pytest

from app.core.security import create_access_token
from app.models.usuario import Usuario
from app.services.permisos_modulos import (
    PERMISO_CALENDARIO,
    PERMISO_CUMPLEANOS,
    PERMISO_ML_ADS,
    PERMISO_NOTIFICACIONES,
)

RANGO = {"desde": "2026-12-01T00:00:00-03:00", "hasta": "2026-12-08T00:00:00-03:00"}
ADS_RANGO = {"date_from": "2026-12-01", "date_to": "2026-12-01"}

# (method, path, params, own permission, other permissions the endpoint already needed)
GATED = [
    ("get", "/api/rrhh/cumpleanos", {"mes": 3}, PERMISO_CUMPLEANOS, ()),
    ("get", "/api/rrhh/cumpleanos/hoy", {}, PERMISO_CUMPLEANOS, ()),
    ("get", "/api/odoo/calendario/resumen", {}, PERMISO_CALENDARIO, ()),
    ("post", "/api/odoo/calendario/resumen/visto", {}, PERMISO_CALENDARIO, ("odoo.calendario_tareas",)),
    ("get", "/api/odoo/calendario/cumpleanos", RANGO, PERMISO_CALENDARIO, ()),
    ("get", "/api/odoo/calendario/eventos", RANGO, PERMISO_CALENDARIO, ()),
    ("get", "/api/ml-ads/campaigns", ADS_RANGO, PERMISO_ML_ADS, ("ml_metricas.ver_ganancia",)),
    ("get", "/api/ml-ads/display", ADS_RANGO, PERMISO_ML_ADS, ("ml_metricas.ver_ganancia",)),
    ("get", "/api/notificaciones", {}, PERMISO_NOTIFICACIONES, ()),
    ("get", "/api/notificaciones/agrupadas", {}, PERMISO_NOTIFICACIONES, ()),
    ("get", "/api/notificaciones/stats", {}, PERMISO_NOTIFICACIONES, ()),
    ("post", "/api/notificaciones/marcar-todas-leidas", {}, PERMISO_NOTIFICACIONES, ()),
    ("get", "/api/notificaciones/suscripciones/me", {}, PERMISO_NOTIFICACIONES, ()),
]


def _headers(usuario: Usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(data={'sub': usuario.username})}"}


def _call(client, method: str, path: str, params: dict, usuario: Usuario):
    return getattr(client, method)(path, params=params, headers=_headers(usuario))


@pytest.mark.parametrize(("method", "path", "params", "propio", "previos"), GATED, ids=[g[1] for g in GATED])
def test_without_the_modules_own_permission_it_is_403_and_names_it(
    client, active_user, rol_ventas, grant_permiso, method, path, params, propio, previos
) -> None:
    # Everything the endpoint needed before is there: only the module's own permission is missing.
    for codigo in previos:
        grant_permiso(rol_ventas, codigo)

    respuesta = _call(client, method, path, params, active_user)

    assert respuesta.status_code == 403, respuesta.text
    assert propio in respuesta.text


@pytest.mark.parametrize(
    ("method", "path", "params", "propio", "previos"),
    [
        g
        for g in GATED
        if g[1]
        in {
            "/api/rrhh/cumpleanos",
            "/api/rrhh/cumpleanos/hoy",
            "/api/notificaciones",
            "/api/notificaciones/stats",
            "/api/notificaciones/suscripciones/me",
        }
    ],
)
def test_with_the_modules_own_permission_it_answers_as_before(
    client, active_user, rol_ventas, grant_permiso, method, path, params, propio, previos
) -> None:
    grant_permiso(rol_ventas, propio)
    for codigo in previos:
        grant_permiso(rol_ventas, codigo)

    respuesta = _call(client, method, path, params, active_user)

    assert respuesta.status_code == 200, respuesta.text


def test_the_ads_screen_still_needs_ver_ganancia_on_top_of_its_own_permission(
    client, active_user, rol_ventas, grant_permiso
) -> None:
    grant_permiso(rol_ventas, PERMISO_ML_ADS)

    respuesta = client.get("/api/ml-ads/campaigns", params=ADS_RANGO, headers=_headers(active_user))

    assert respuesta.status_code == 403, respuesta.text
    assert "ml_metricas.ver_ganancia" in respuesta.text


def test_the_calendar_events_of_a_customer_file_do_not_need_the_calendar_permission(
    client, active_user, rol_ventas, grant_permiso
) -> None:
    # The customer file lists its Odoo events through the same endpoint: hiding the Calendario screen must not hide
    # them. Without clientes.ver the answer is that permission's 403, never the calendar's.
    respuesta = client.get(
        "/api/odoo/calendario/eventos", params={**RANGO, "cust_id": 501}, headers=_headers(active_user)
    )

    assert PERMISO_CALENDARIO not in respuesta.text
