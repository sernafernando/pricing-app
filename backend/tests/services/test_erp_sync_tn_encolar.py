"""`sincronizar_erp` and the TN push outbox (tn-vinculaciones): only items whose `productos_erp.stock` actually
changed are enqueued (motivo `stock`), in the same transaction as the batch that wrote them, and only if they have a
TN link. Other changes (description, cost) or an unchanged stock enqueue nothing; the sync's stats and rows are as
before. The ERP ingress is faked as in `test_erp_sync_batch_prefetch.py`. Invented data on the SQLite `db`."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.constants import SYSTEM_USERNAME
from app.models.producto import ProductoERP
from app.models.tn_vinculaciones import TnPushPendiente, TnVinculoVariante
from app.models.usuario import Usuario
from app.services import erp_sync
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)

pytestmark = [*globals().get("pytestmark", []), pytest.mark.usefixtures("costo_si_lista")]


def _producto(item_id: int, *, descripcion: str = "DESC", coslis_price: float = 100) -> dict:
    return {
        "Item_ID": item_id,
        "Código": f"C{item_id}",
        "coslis_price": coslis_price,
        "Descripción": descripcion,
        "Envío": 0,
        "IVA": 21,
        "Precio_Publicado": None,
        "Moneda_Costo": "ARS",
        "subcat_id": 1,
        "Categoría": "CAT",
        "Marca": "MARCA",
    }


def _existente(db, producto: dict, stock: int) -> None:
    db.add(
        ProductoERP(
            item_id=producto["Item_ID"],
            codigo=producto["Código"],
            descripcion=producto["Descripción"],
            marca="MARCA",
            categoria="CAT",
            subcategoria_id=1,
            moneda_costo="ARS",
            costo=producto["coslis_price"],
            iva=21,
            stock=stock,
            envio=0,
            hash_datos=erp_sync.calcular_hash({**producto, "Stock": stock}),
        )
    )


@pytest.fixture()
def mundo(db):
    db.add(Usuario(username=SYSTEM_USERNAME, nombre="Sistema"))
    for variant_id, item_id in ((101, 1), (201, 2), (301, 3), (401, 4), (501, 5)):
        db.add(TnVinculoVariante(tn_variant_id=variant_id, tn_product_id=1, item_id=item_id, origen="gbp", estado="ok"))
    db.commit()
    return db


def _sync(db, productos: list[dict], stock: dict[int, int]) -> dict:
    with (
        patch.object(erp_sync, "fetch_productos_local", return_value=productos),
        patch.object(erp_sync, "fetch_stock_erp", new=AsyncMock(return_value=stock)),
        patch(
            "app.scripts.sync_price_list_items.sync_price_list_items_incremental",
            new=MagicMock(return_value=None),
        ),
    ):
        return asyncio.run(erp_sync.sincronizar_erp(db))


def _pendientes(db) -> dict[int, str]:
    db.expire_all()
    return {fila.item_id: fila.motivo for fila in db.query(TnPushPendiente).all()}


def test_only_items_whose_stock_changed_are_enqueued(mundo) -> None:
    solo_stock = _producto(1)
    _existente(mundo, solo_stock, 5)
    con_hash = _producto(2, descripcion="Nueva")  # hash changed AND stock changed
    _existente(mundo, {**con_hash, "Descripción": "Vieja"}, 3)
    hash_sin_stock = _producto(3, descripcion="Otra")  # hash changed, same stock
    _existente(mundo, {**hash_sin_stock, "Descripción": "Antes"}, 7)
    igual = _producto(4)  # nothing changed
    _existente(mundo, igual, 2)
    nuevo = _producto(5)  # new product: its stock is new
    sin_vinculo = _producto(6)  # stock changed, no TN link
    _existente(mundo, sin_vinculo, 1)
    mundo.commit()

    stats = _sync(
        mundo,
        [solo_stock, con_hash, hash_sin_stock, igual, nuevo, sin_vinculo],
        {1: 9, 2: 4, 3: 7, 4: 2, 5: 6, 6: 8},
    )

    # The sync's own counters, unchanged by the outbox (other keys belong to other sync steps).
    assert {
        clave: stats[clave] for clave in ("productos_nuevos", "productos_actualizados", "productos_sin_cambios")
    } == {
        "productos_nuevos": 1,
        "productos_actualizados": 4,
        "productos_sin_cambios": 1,
    }
    assert stats["errores"] == []
    mundo.expire_all()
    stocks = dict(mundo.query(ProductoERP.item_id, ProductoERP.stock).all())
    assert stocks == {1: 9, 2: 4, 3: 7, 4: 2, 5: 6, 6: 8}
    assert _pendientes(mundo) == {1: "stock", 2: "stock", 5: "stock"}


def test_a_failing_tn_enqueue_never_stops_the_stock_sync(mundo) -> None:
    """The outbox is secondary: a broken enqueue (e.g. its table not migrated yet) is logged, the stock still lands
    and the nightly review catches the item."""
    cambia = _producto(1)
    _existente(mundo, cambia, 5)
    mundo.commit()

    with patch(
        "app.services.tn_vinculaciones.encolar.encolar_tn", side_effect=RuntimeError("tn_push_pendiente no existe")
    ):
        stats = _sync(mundo, [cambia], {1: 9})

    assert stats["productos_actualizados"] == 1 and stats["errores"] == []
    mundo.expire_all()
    assert mundo.query(ProductoERP.stock).filter(ProductoERP.item_id == 1).scalar() == 9
    assert _pendientes(mundo) == {}


def test_a_sync_without_stock_changes_enqueues_nothing(mundo) -> None:
    igual = _producto(1)
    _existente(mundo, igual, 2)
    mundo.commit()

    stats = _sync(mundo, [igual], {1: 2})

    assert stats["productos_sin_cambios"] == 1 and stats["errores"] == []
    assert _pendientes(mundo) == {}
