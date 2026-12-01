"""
POST /markups-tienda/brands/markup-masivo: one Markup Gremio % for several brands in one save
(odd/tasks/markups-marca-multiple.md). Owner: "que a \"markups por marca\" le haga selección multiple para
poner varios % juntos, porque es un pijazo uno por uno".

Same permission and audit as the single edit (POST /brands/{comp_id}/{brand_id}/markup): it creates or updates
each brand's row, active, with created_by_id / updated_by_id. Nothing else is recalculated: the single edit
recalculates nothing either (the Gremio price reads the brand markup live).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.models.markup_tienda import MarkupTiendaBrand

PERM_MARKUPS = "productos.gestionar_markups_tienda"
ENDPOINT = "/api/markups-tienda/brands/markup-masivo"


@pytest.fixture
def con_permiso_markups():
    with (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=True),
        patch(
            "app.services.permisos_service.PermisosService.obtener_permisos_usuario",
            return_value={PERM_MARKUPS},
        ),
    ):
        yield


@pytest.fixture
def sin_permiso_markups():
    with (
        patch("app.services.permisos_service.PermisosService.tiene_permiso", return_value=False),
        patch("app.services.permisos_service.PermisosService.obtener_permisos_usuario", return_value=set()),
    ):
        yield


def _marca(brand_id: int, desc: str, comp_id: int = 1) -> dict:
    return {"comp_id": comp_id, "brand_id": brand_id, "brand_desc": desc}


def _fila(db, brand_id: int, comp_id: int = 1) -> MarkupTiendaBrand | None:
    return (
        db.query(MarkupTiendaBrand)
        .filter(MarkupTiendaBrand.comp_id == comp_id, MarkupTiendaBrand.brand_id == brand_id)
        .one_or_none()
    )


def test_sets_one_percentage_on_every_selected_brand(client, auth_headers, db, active_user, con_permiso_markups):
    """Brands with and without a markup get the same %, active, audited with the user."""
    db.add(
        MarkupTiendaBrand(
            comp_id=1,
            brand_id=10,
            brand_desc="ASUS",
            markup_porcentaje=5.0,
            markup_sugerido=3.0,
            activo=False,
            notas="nota",
            created_by_id=None,
        )
    )
    db.flush()

    response = client.post(
        ENDPOINT,
        json={
            "marcas": [_marca(10, "ASUS"), _marca(20, "LOGITECH"), _marca(30, "KINGSTON")],
            "markup_porcentaje": 12.5,
        },
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json() == {"actualizadas": 1, "creadas": 2, "markup_porcentaje": 12.5}
    asus, logi, king = _fila(db, 10), _fila(db, 20), _fila(db, 30)
    assert [m.markup_porcentaje for m in (asus, logi, king)] == [12.5, 12.5, 12.5]
    assert all(m.activo for m in (asus, logi, king))
    assert asus.updated_by_id == active_user.id
    assert logi.created_by_id == active_user.id and king.created_by_id == active_user.id
    assert (logi.brand_desc, king.brand_desc) == ("LOGITECH", "KINGSTON")


def test_keeps_the_suggested_markup_and_notes_of_existing_brands(client, auth_headers, db, con_permiso_markups):
    """The bulk sets only the Markup Gremio %: the Sugerido % and the notes of a brand stay as they were."""
    db.add(
        MarkupTiendaBrand(
            comp_id=1, brand_id=10, brand_desc="ASUS", markup_porcentaje=5.0, markup_sugerido=3.0, notas="nota"
        )
    )
    db.flush()

    assert (
        client.post(
            ENDPOINT, json={"marcas": [_marca(10, "ASUS")], "markup_porcentaje": 8}, headers=auth_headers
        ).status_code
        == 200
    )

    asus = _fila(db, 10)
    assert (asus.markup_porcentaje, asus.markup_sugerido, asus.notas) == (8.0, 3.0, "nota")


def test_same_brand_twice_is_one_row(client, auth_headers, db, con_permiso_markups):
    response = client.post(
        ENDPOINT,
        json={"marcas": [_marca(20, "LOGITECH"), _marca(20, "LOGITECH")], "markup_porcentaje": 7},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["creadas"] == 1
    assert db.query(MarkupTiendaBrand).filter(MarkupTiendaBrand.brand_id == 20).count() == 1


def test_forbidden_without_the_markups_permission(client, auth_headers, db, sin_permiso_markups):
    response = client.post(
        ENDPOINT, json={"marcas": [_marca(20, "LOGITECH")], "markup_porcentaje": 7}, headers=auth_headers
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == "No tienes permiso para gestionar markups de tienda"
    assert _fila(db, 20) is None


@pytest.mark.parametrize(
    "body",
    [
        {"marcas": [], "markup_porcentaje": 7},
        {"marcas": [_marca(20, "LOGITECH")], "markup_porcentaje": "abc"},
        {"marcas": [_marca(20, "LOGITECH")]},
    ],
)
def test_rejects_no_brands_or_no_percentage_and_writes_nothing(client, auth_headers, db, con_permiso_markups, body):
    response = client.post(ENDPOINT, json=body, headers=auth_headers)

    assert response.status_code == 422
    assert db.query(MarkupTiendaBrand).count() == 0


def test_single_edit_unchanged(client, auth_headers, db, active_user, con_permiso_markups):
    """The per-brand edit keeps its path and response."""
    response = client.post(
        "/api/markups-tienda/brands/1/20/markup",
        json={"comp_id": 1, "brand_id": 20, "brand_desc": "LOGITECH", "markup_porcentaje": 9, "activo": True},
        headers=auth_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["brand_id"], body["markup_porcentaje"], body["activo"]) == (20, 9.0, True)
    assert _fila(db, 20).created_by_id == active_user.id
