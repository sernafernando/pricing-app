"""metricas-vendedor-scope S2 on the old por fuera profitability tab (`/rentabilidad-fuera` and its filters; the
product search narrows with the same `y_alcance`, its ILIKE does not run on this SQLite harness): without `ventas_fuera.ver_todos_vendedores` a seller sees only the rows of their own GBP seller
(`usuarios.sm_id`), 403 with the reason without one. Invented data only (the repo is public)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.offset_grupo_consumo import OffsetGrupoConsumo, OffsetGrupoResumen
from app.models.offset_individual_consumo import OffsetIndividualConsumo, OffsetIndividualResumen
from app.models.producto import ProductoERP
from app.models.venta_fuera_ml_metrica import VentaFueraMLMetrica

PERIOD = {"fecha_desde": "2026-11-01", "fecha_hasta": "2026-11-12"}
SOLD_AT = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
SIN_LINK = "Tu usuario no tiene un vendedor de GBP vinculado (Admin > Usuarios)"


@pytest.fixture(autouse=True)
def _ve_el_dashboard(rol_admin, grant_permiso) -> None:
    """The dashboard's own permission: whose sales it shows is what these tests check."""
    grant_permiso(rol_admin, "ventas_fuera.ver_dashboard")


def _seed(db) -> None:
    """Seller 1 sold a Marca Uno product; seller 2 a Marca Dos one."""
    for n, (sm_id, marca) in enumerate(((1, "Marca Uno"), (2, "Marca Dos"))):
        # In stock: the brand filter hides brands without stock.
        db.add(
            ProductoERP(
                item_id=500 + n,
                codigo=f"R{n}",
                descripcion=f"Producto {marca}",
                marca=marca,
                categoria="Impresoras",
                subcategoria_id=10,
                activo=True,
                stock=4,
            )
        )
        db.add(
            VentaFueraMLMetrica(
                it_transaction=800 + n,
                fecha_venta=SOLD_AT,
                item_id=500 + n,
                codigo=f"R{n}",
                descripcion=f"Producto {marca}",
                cantidad=Decimal("1"),
                monto_total=Decimal("10"),
                costo_total=Decimal("5"),
                signo=1,
                marca=marca,
                categoria="Impresoras",
                sm_id=sm_id,
                vendedor=f"Vendedor {sm_id}",
            )
        )
    db.flush()


def test_a_linked_seller_sees_only_their_own_rows(db, client, admin_user, admin_auth_headers) -> None:
    _seed(db)
    admin_user.sm_id = 1
    db.flush()

    cards = client.get("/api/rentabilidad-fuera", params=PERIOD, headers=admin_auth_headers)
    filtros = client.get("/api/rentabilidad-fuera/filtros", params=PERIOD, headers=admin_auth_headers)

    assert cards.status_code == 200, cards.text
    assert {c["nombre"] for c in cards.json()["cards"]} == {"Marca Uno"}
    assert filtros.status_code == 200, filtros.text
    assert {m for m in filtros.json()["marcas"] if m.startswith("Marca")} == {"Marca Uno"}


def test_without_a_linked_seller_it_is_403_with_the_reason(db, client, admin_auth_headers) -> None:
    _seed(db)
    for path in ("", "/filtros"):
        response = client.get(f"/api/rentabilidad-fuera{path}", params=PERIOD, headers=admin_auth_headers)
        assert response.status_code == 403, path
        assert SIN_LINK in response.text


def test_the_see_all_permission_sees_every_seller(db, client, admin_auth_headers, rol_admin, grant_permiso) -> None:
    _seed(db)
    grant_permiso(rol_admin, "ventas_fuera.ver_todos_vendedores")
    cards = client.get("/api/rentabilidad-fuera", params=PERIOD, headers=admin_auth_headers)
    assert cards.status_code == 200, cards.text
    assert {c["nombre"] for c in cards.json()["cards"]} == {"Marca Uno", "Marca Dos"}


def test_a_sellers_offset_counts_only_their_own_units(
    db, client, admin_user, admin_auth_headers, rol_admin, grant_permiso, offset_ganancia_factory
) -> None:
    """A per-unit brand offset on the card of a seller who sees only their own sales counts only their units, never
    the other sellers' volume of the same brand."""
    _seed(db)
    db.add(
        VentaFueraMLMetrica(
            it_transaction=900,
            fecha_venta=SOLD_AT,
            item_id=500,
            codigo="R0",
            descripcion="Producto Marca Uno",
            cantidad=Decimal("3"),
            monto_total=Decimal("30"),
            costo_total=Decimal("15"),
            signo=1,
            marca="Marca Uno",
            categoria="Impresoras",
            sm_id=2,
            vendedor="Vendedor 2",
        )
    )
    offset_ganancia_factory(marca="Marca Uno", tipo_offset="monto_por_unidad", monto=10.0, aplica_fuera=True)
    grant_permiso(rol_admin, "ventas_fuera.ver_ganancia")
    admin_user.sm_id = 1
    db.flush()

    cards = client.get("/api/rentabilidad-fuera", params=PERIOD, headers=admin_auth_headers)

    assert cards.status_code == 200, cards.text
    (uno,) = [c for c in cards.json()["cards"] if c["nombre"] == "Marca Uno"]
    assert uno["offset_total"] == 10.0


COMPANY_OFFSETS = {
    "fixed amount": {"tipo_offset": "monto_fijo", "monto": 50.0},
    "unit limit": {"tipo_offset": "monto_por_unidad", "monto": 10.0, "max_unidades": 100},
    "group": {"tipo_offset": "monto_por_unidad", "monto": 10.0, "max_unidades": 100, "grupo": True},
}


@pytest.mark.parametrize("kind", COMPANY_OFFSETS)
def test_a_company_wide_offset_is_left_out_of_a_sellers_own_cards(
    db,
    client,
    admin_user,
    admin_auth_headers,
    rol_admin,
    grant_permiso,
    offset_ganancia_factory,
    offset_grupo_factory,
    kind,
) -> None:
    """Fixed, limited and group offsets are agreements on the whole company's volume (their consumption has no
    seller): a seller who sees only their own sales does not get them on their cards, fail closed; whoever sees every
    seller keeps them."""
    _seed(db)
    campos = dict(COMPANY_OFFSETS[kind])
    grupo = offset_grupo_factory().id if campos.pop("grupo", False) else None
    offset = offset_ganancia_factory(marca="Marca Uno", aplica_fuera=True, grupo_id=grupo, **campos)
    if campos.get("max_unidades"):
        # A limited offset reads the company's consumption (the worker's table), not the sales.
        consumo = {"tipo_venta": "fuera_pdf", "fecha_venta": SOLD_AT, "cantidad": 4, "monto_offset_aplicado": 40}
        if grupo:
            db.add(OffsetGrupoResumen(grupo_id=grupo))
            db.add(OffsetGrupoConsumo(grupo_id=grupo, offset_id=offset.id, **consumo))
        else:
            db.add(OffsetIndividualResumen(offset_id=offset.id))
            db.add(OffsetIndividualConsumo(offset_id=offset.id, **consumo))
    grant_permiso(rol_admin, "ventas_fuera.ver_ganancia")
    admin_user.sm_id = 1
    db.flush()

    def offset_de_marca_uno() -> float:
        cards = client.get("/api/rentabilidad-fuera", params=PERIOD, headers=admin_auth_headers)
        assert cards.status_code == 200, cards.text
        (uno,) = [c for c in cards.json()["cards"] if c["nombre"] == "Marca Uno"]
        return uno["offset_total"]

    assert offset_de_marca_uno() == 0.0
    grant_permiso(rol_admin, "ventas_fuera.ver_todos_vendedores")
    db.flush()
    assert offset_de_marca_uno() != 0.0
