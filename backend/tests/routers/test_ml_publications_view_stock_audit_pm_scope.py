"""Auditoría de stock, PM scope (metricas-auditoria S3, owner: "los pms que tengan auditoría ven como si tuvieran el
filtro de pms activo, solo sus cosas"): a caller without full view sees only the products of their own (marca,
categoria) pairs (`pm_scope`, as the Métricas board), rows, total and KPIs alike; the `pms` filter can only narrow it.
Full-view callers (admin) are unchanged. Same invented world as `test_ml_publications_view_stock_audit`, with the
notebook 100 and the PC 130 filed under "Notebooks" and the mouse 111 and product 140 under "Mouse".
"""

# ruff: noqa: F811 -- the imported fixtures are used by name

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.security import create_access_token, get_password_hash
from app.models.marca_pm import MarcaPM
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from tests.routers.test_ml_publications_links import grant
from tests.routers.test_ml_publications_view import seed_rows
from tests.routers.test_ml_publications_view_kpis import pg, view_pg  # noqa: F401
from tests.routers.test_ml_publications_view_stock_audit import (  # noqa: F401 (fixtures)
    PERMISO,
    URL,
    fill,
    no_split,
    started,
)
from tests.services.ml_publications.conftest import mlpub_pg  # noqa: F401
from tests.costo_si_lista import costo_si_lista  # noqa: F401

pytestmark = [pytest.mark.usefixtures("costo_si_lista", "no_split"), pytest.mark.postgres]


def fill_with_categories(conn) -> None:
    fill(conn)
    conn.execute(
        text("UPDATE productos_erp SET categoria = 'Notebooks' WHERE item_id IN (100, 101, 103, 104, 130, 131)")
    )
    conn.execute(
        text("UPDATE productos_erp SET categoria = 'Mouse' WHERE item_id NOT IN (100, 101, 103, 104, 130, 131)")
    )


def _user(db, rol, username: str) -> Usuario:
    user = Usuario(
        username=username,
        email=f"{username}@example.com",
        nombre=username,
        password_hash=get_password_hash("x"),
        rol=RolUsuario.VENTAS,
        rol_id=rol.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def world(client, pg, db, rol_admin, rol_ventas, admin_auth_headers, started):
    grant(db, rol_admin, PERMISO)
    grant(db, rol_ventas, PERMISO)
    pm = _user(db, rol_ventas, "pm_notebooks")
    otro = _user(db, rol_ventas, "pm_mouse")
    pairs = [("Marca", "Notebooks", pm.id), ("Marca", "Mouse", otro.id)]
    for marca, categoria, usuario_id in pairs:
        db.add(MarcaPM(marca=marca, categoria=categoria, usuario_id=usuario_id))
    db.commit()

    def fill_world(conn) -> None:
        fill_with_categories(conn)
        # The view database's own copy, which the `pms` filter reads (`listing.pm_pairs_by_user`).
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS marcas_pm (id serial PRIMARY KEY, marca text, categoria text, usuario_id integer)"
            )
        )
        for marca, categoria, usuario_id in pairs:
            conn.execute(
                text("INSERT INTO marcas_pm (marca, categoria, usuario_id) VALUES (:m, :c, :u)"),
                {"m": marca, "c": categoria, "u": usuario_id},
            )

    seed_rows(pg, fill_world)
    return {
        "admin": admin_auth_headers,
        "pm": {"Authorization": f"Bearer {create_access_token(data={'sub': pm.username})}"},
        "otro_id": otro.id,
        "sin_pares": {
            "Authorization": f"Bearer {create_access_token(data={'sub': _user(db, rol_ventas, 'pm_sin_pares').username})}"
        },
    }


def _audit(client, headers, **params) -> dict:
    response = client.get(URL, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _ids(body: dict) -> list[int]:
    return sorted(row["product_item_id"] for row in body["rows"])


def test_a_pm_sees_only_the_products_of_his_pairs_rows_total_and_kpis(client, world) -> None:
    body = _audit(client, world["pm"])

    assert _ids(body) == [100, 130]
    assert body["total"] == 2
    admin = _audit(client, world["admin"])
    assert body["kpis"]["total"]["usd"] < admin["kpis"]["total"]["usd"]
    assert body["kpis"]["productos"] == 2


def test_a_pm_cannot_widen_it_with_another_pms_filter(client, world) -> None:
    body = _audit(client, world["pm"], pms=str(world["otro_id"]))

    assert body["rows"] == []
    assert body["total"] == 0


def test_a_full_view_caller_still_sees_every_product(client, world) -> None:
    assert _ids(_audit(client, world["admin"])) == [100, 111, 130, 140]


def _facets(client, headers) -> dict:
    response = client.get(f"{URL}/facets", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["product"]


def test_the_filter_offers_a_pm_the_brands_of_his_pairs(client, world) -> None:
    assert _facets(client, world["pm"])["marcas"] == ["Marca"]


def test_the_filter_offers_a_pm_without_pairs_no_brand(client, world) -> None:
    assert _facets(client, world["sin_pares"])["marcas"] == []
    assert _facets(client, world["admin"])["marcas"] == ["Marca"]
