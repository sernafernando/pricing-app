"""A product the ERP query stops returning still gets its ABM fields from `tb_item`.

`PRODUCTOS_LOCAL_SQL` drops items of the excluded categories (1, 67, 72). When a GBP ABM moved a product there
(item 3443, code 2611 -> NBD4-16, to PRODUCCIÓN), `sincronizar_erp` never touched its `productos_erp` row again: the
old code, description, brand, category and subcategory stayed forever.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.constants import SYSTEM_USERNAME
from app.models.producto import ProductoERP
from app.models.tb_brand import TBBrand
from app.models.tb_category import TBCategory
from app.models.tb_item import TBItem
from app.models.tb_subcategory import TBSubCategory
from app.models.usuario import Usuario
from app.services import erp_sync
from app.services.erp_sync import abm_desactualizados, sincronizar_erp
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)

pytestmark = [*globals().get("pytestmark", []), pytest.mark.usefixtures("costo_si_lista")]


@pytest.fixture()
def sistema_user(db) -> Usuario:
    usuario = Usuario(username=SYSTEM_USERNAME, nombre="Sistema")
    db.add(usuario)
    db.commit()
    return usuario


@pytest.fixture()
def movido_a_produccion(db) -> None:
    """Item 3443 as GBP has it now (recoded, moved to PRODUCCIÓN) and as `productos_erp` kept it."""
    db.add_all(
        [
            TBBrand(comp_id=1, brand_id=239, brand_desc="GAUSS"),
            TBCategory(comp_id=1, cat_id=72, cat_desc="PRODUCCIÓN"),
            TBSubCategory(comp_id=1, cat_id=72, subcat_id=3971, subcat_desc="MEMORIAS"),
            TBItem(
                comp_id=1,
                item_id=3443,
                item_code='"NBD4-16"',
                item_desc="Memoria sodimm DDR4 16GB",
                cat_id=72,
                subcat_id=3971,
                brand_id=239,
            ),
            ProductoERP(
                item_id=3443,
                codigo="2611",
                descripcion="MEMORIA SODIMM DDR4 16GB 3200 MHZ",
                marca="GAUSS",
                categoria="MEMORIAS RAM",
                subcategoria_id=3834,
                costo=50.0,
                stock=3,
                hash_datos="h",
            ),
        ]
    )
    db.commit()


def _emitido(item_id: int) -> dict:
    return {
        "Item_ID": item_id,
        "Código": "OTRO",
        "coslis_price": 10,
        "Descripción": "OTRO",
        "Envío": 0,
        "IVA": 21,
        "Precio_Publicado": None,
        "Moneda_Costo": "ARS",
        "subcat_id": 1,
        "Categoría": "CAT",
        "Marca": "MARCA",
    }


def _run_sync(db, productos: list[dict]) -> dict:
    with (
        patch.object(erp_sync, "fetch_productos_local", return_value=productos),
        patch.object(erp_sync, "fetch_stock_erp", new=AsyncMock(return_value={})),
        patch(
            "app.scripts.sync_price_list_items.sync_price_list_items_incremental",
            new=MagicMock(return_value=None),
        ),
    ):
        return asyncio.run(sincronizar_erp(db))


def test_sync_refreshes_abm_of_product_the_query_no_longer_returns(db, sistema_user, movido_a_produccion):
    stats = _run_sync(db, [_emitido(100)])

    assert stats["errores"] == []
    assert stats["productos_abm_refrescados"] == 1
    db.expire_all()
    producto = db.get(ProductoERP, 3443)
    assert producto.codigo == "NBD4-16"
    assert producto.descripcion == "MEMORIA SODIMM DDR4 16GB"
    assert producto.marca == "GAUSS"
    assert producto.categoria == "PRODUCCIÓN"
    assert producto.subcategoria_id == 3971
    # Only the ABM fields: cost, stock and the hash keep what the main sync wrote.
    assert (producto.costo, producto.stock, producto.hash_datos, producto.activo) == (50.0, 3, "h", True)


def test_second_sync_finds_nothing_to_refresh(db, sistema_user, movido_a_produccion):
    _run_sync(db, [_emitido(100)])

    assert _run_sync(db, [_emitido(100)])["productos_abm_refrescados"] == 0


def test_empty_query_result_refreshes_nothing(db, sistema_user, movido_a_produccion):
    """An empty fetch means the mirror is broken, not that every product left the query."""
    stats = _run_sync(db, [])

    assert stats["productos_abm_refrescados"] == 0
    db.expire_all()
    assert db.get(ProductoERP, 3443).codigo == "2611"


def test_product_without_tb_item_row_is_left_alone(db, sistema_user):
    db.add(ProductoERP(item_id=555, codigo="X", descripcion="VIEJO", categoria="C", hash_datos="h"))
    db.commit()

    stats = _run_sync(db, [_emitido(100)])

    assert stats["productos_abm_refrescados"] == 0
    db.expire_all()
    assert db.get(ProductoERP, 555).descripcion == "VIEJO"


def test_dry_run_lists_the_drift_without_writing(db, movido_a_produccion):
    cambios = abm_desactualizados(db, emitidos={100})

    assert cambios == [
        {
            "item_id": 3443,
            "cambios": {
                "codigo": ("2611", "NBD4-16"),
                "descripcion": ("MEMORIA SODIMM DDR4 16GB 3200 MHZ", "MEMORIA SODIMM DDR4 16GB"),
                "categoria": ("MEMORIAS RAM", "PRODUCCIÓN"),
                "subcategoria_id": (3834, 3971),
            },
        }
    ]
    db.expire_all()
    assert db.get(ProductoERP, 3443).codigo == "2611"


def test_product_the_query_returns_is_not_listed(db, movido_a_produccion):
    assert abm_desactualizados(db, emitidos={3443}) == []


def test_script_dry_run_prints_and_writes_nothing(db, movido_a_produccion, capsys):
    from app.scripts.resync_abm_productos_erp import run

    with patch("app.scripts.resync_abm_productos_erp.fetch_productos_local", return_value=[_emitido(100)]):
        assert [d["item_id"] for d in run(db, apply=False)] == [3443]

    salida = capsys.readouterr().out
    assert "item 3443: codigo: '2611' -> 'NBD4-16'" in salida
    assert "1 productos con ABM desactualizado" in salida
    db.expire_all()
    assert db.get(ProductoERP, 3443).codigo == "2611"


def test_script_apply_writes_the_drift(db, movido_a_produccion, capsys):
    from app.scripts.resync_abm_productos_erp import run

    with patch("app.scripts.resync_abm_productos_erp.fetch_productos_local", return_value=[_emitido(100)]):
        run(db, apply=True)

    assert "1 productos actualizados" in capsys.readouterr().out
    db.expire_all()
    assert db.get(ProductoERP, 3443).codigo == "NBD4-16"
