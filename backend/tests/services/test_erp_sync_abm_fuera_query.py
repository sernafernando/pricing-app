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
    assert (producto.costo, producto.stock, producto.hash_datos) == (50.0, 3, "h")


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
        resultado = run(db, apply=False)
    assert [d["item_id"] for d in resultado["abm"]] == [3443]
    assert (resultado["ocultar"], resultado["mostrar"]) == ([3443], [])

    salida = capsys.readouterr().out
    assert "item 3443: codigo: '2611' -> 'NBD4-16'" in salida
    assert "1 productos con ABM desactualizado" in salida
    assert "ocultar item 3443: publicaciones abiertas: ninguna" in salida
    assert "1 productos a ocultar (0 con publicaciones abiertas)" in salida
    db.expire_all()
    assert (db.get(ProductoERP, 3443).codigo, db.get(ProductoERP, 3443).oculto_por_categoria) == ("2611", False)


def test_script_apply_writes_the_drift(db, movido_a_produccion, capsys):
    from app.scripts.resync_abm_productos_erp import run

    with patch("app.scripts.resync_abm_productos_erp.fetch_productos_local", return_value=[_emitido(100)]):
        run(db, apply=True)

    assert "1 productos actualizados, 1 ocultados, 0 mostrados de nuevo" in capsys.readouterr().out
    db.expire_all()
    assert (db.get(ProductoERP, 3443).codigo, db.get(ProductoERP, 3443).oculto_por_categoria) == ("NBD4-16", True)


def test_script_dry_run_lists_the_open_publications_of_a_product_to_hide(db, movido_a_produccion, capsys):
    from app.models.publicacion_ml import PublicacionML
    from app.scripts.resync_abm_productos_erp import run

    db.add(PublicacionML(item_id=3443, mla="MLA111", activo=True))
    db.commit()
    with patch("app.scripts.resync_abm_productos_erp.fetch_productos_local", return_value=[_emitido(100)]):
        run(db, apply=False)

    salida = capsys.readouterr().out
    assert "ocultar item 3443: publicaciones abiertas: ML MLA111" in salida
    assert "1 productos a ocultar (1 con publicaciones abiertas)" in salida


# --- Products moved to an excluded category are hidden from sale (owner, #2738) -------------------------------------


def test_sync_hides_a_product_moved_to_an_excluded_category(db, sistema_user, movido_a_produccion):
    stats = _run_sync(db, [_emitido(100)])

    assert stats["productos_ocultados"] == 1
    assert stats["productos_reactivados"] == 0
    db.expire_all()
    producto = db.get(ProductoERP, 3443)
    assert (producto.oculto_por_categoria, producto.activo) == (True, True)  # activo is never touched


def test_sync_shows_again_a_product_moved_back_out_of_the_excluded_category(db, sistema_user, movido_a_produccion):
    _run_sync(db, [_emitido(100)])
    db.add(TBCategory(comp_id=1, cat_id=10, cat_desc="MEMORIAS RAM"))
    db.query(TBItem).filter(TBItem.item_id == 3443).update({"cat_id": 10})
    db.commit()

    stats = _run_sync(db, [_emitido(100), _emitido(3443)])

    assert stats["productos_reactivados"] == 1
    db.expire_all()
    assert db.get(ProductoERP, 3443).oculto_por_categoria is False


def test_sync_leaves_visible_a_product_outside_the_excluded_categories(db, sistema_user):
    db.add_all(
        [
            TBItem(comp_id=1, item_id=100, item_code="OTRO", item_desc="Otro", cat_id=10),
            ProductoERP(item_id=100, codigo="OTRO", descripcion="OTRO", hash_datos="h"),
        ]
    )
    db.commit()

    stats = _run_sync(db, [_emitido(100)])

    assert (stats["productos_ocultados"], stats["productos_reactivados"]) == (0, 0)
    db.expire_all()
    assert db.get(ProductoERP, 100).oculto_por_categoria is False


def test_empty_query_result_hides_nothing(db, sistema_user, movido_a_produccion):
    assert _run_sync(db, [])["productos_ocultados"] == 0
    db.expire_all()
    assert db.get(ProductoERP, 3443).oculto_por_categoria is False


def test_query_excludes_the_same_categories_the_sync_hides():
    assert f"tc.cat_id NOT IN ({', '.join(map(str, erp_sync.CATEGORIAS_EXCLUIDAS))})" in erp_sync.PRODUCTOS_LOCAL_SQL
    assert erp_sync.CATEGORIAS_EXCLUIDAS == (1, 67, 72)


def test_open_publications_of_hidden_products_are_listed_not_touched(db, movido_a_produccion):
    from app.models.publicacion_ml import PublicacionML
    from app.models.tienda_nube_producto import TiendaNubeProducto

    db.add_all(
        [
            PublicacionML(item_id=3443, mla="MLA111", activo=True),
            TiendaNubeProducto(product_id=9, variant_id=91, item_id=3443, activo=True, published=True),
        ]
    )
    db.commit()

    publicaciones = erp_sync.publicaciones_abiertas(db, [3443])

    assert publicaciones == {3443: ["ML MLA111", "TN 9/91"]}
    db.expire_all()
    assert db.query(PublicacionML).filter_by(mla="MLA111").one().activo is True
    assert db.query(TiendaNubeProducto).filter_by(variant_id=91).one().published is True


def test_a_manually_inactive_product_keeps_activo_false(db, sistema_user):
    """`activo` is not the sync's: a row someone made inactive stays inactive, in a category for sale or not."""
    db.add_all(
        [
            TBItem(comp_id=1, item_id=100, item_code="OTRO", item_desc="Otro", cat_id=10),
            ProductoERP(item_id=100, codigo="OTRO", descripcion="OTRO", activo=False, hash_datos="h"),
        ]
    )
    db.commit()

    _run_sync(db, [_emitido(100)])

    db.expire_all()
    producto = db.get(ProductoERP, 100)
    assert (producto.activo, producto.oculto_por_categoria) == (False, False)


def test_a_product_out_of_the_query_for_another_reason_is_untouched(db, sistema_user):
    """Out of the query for depot 17 or price list 4, but in a category for sale: not hidden, activo unchanged."""
    db.add_all(
        [
            TBItem(comp_id=1, item_id=600, item_code="DEP17", item_desc="Solo deposito 17", cat_id=10),
            ProductoERP(item_id=600, codigo="DEP17", descripcion="SOLO DEPOSITO 17", hash_datos="h"),
        ]
    )
    db.commit()

    stats = _run_sync(db, [_emitido(100)])

    assert (stats["productos_ocultados"], stats["productos_abm_refrescados"]) == (0, 0)
    db.expire_all()
    producto = db.get(ProductoERP, 600)
    assert (producto.activo, producto.oculto_por_categoria) == (True, False)


def test_the_abm_refresh_rolls_back_when_the_flag_step_fails(db, sistema_user, movido_a_produccion):
    """One transaction: if hiding fails, the ABM refresh of the same run is not committed either."""
    with patch.object(erp_sync, "sincronizar_visibilidad", side_effect=RuntimeError("boom")):
        stats = _run_sync(db, [_emitido(100)])

    assert any("boom" in e for e in stats["errores"])
    assert stats["productos_abm_refrescados"] == 0
    db.expire_all()
    producto = db.get(ProductoERP, 3443)
    assert (producto.codigo, producto.oculto_por_categoria) == ("2611", False)
