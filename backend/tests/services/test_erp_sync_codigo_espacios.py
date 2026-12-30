"""The product sync stores GBP's code without the spaces at its edges, once: the same data again changes nothing."""

from __future__ import annotations

import pytest

from app.models.producto import ProductoERP
from app.models.tb_item import TBItem
from app.services.erp_sync import abm_desactualizados, calcular_hash
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)
from tests.services.test_erp_sync_hash_campos import _producto, _run_sync, sistema_user  # noqa: F401  (fixture)

pytestmark = [pytest.mark.usefixtures("costo_si_lista", "sistema_user")]

EAN = "7790000000017"


def _codigos(db) -> dict[int, str]:
    db.expire_all()
    return dict(db.query(ProductoERP.item_id, ProductoERP.codigo))


@pytest.mark.parametrize(
    "con", ["{}    ", '"{}    "', "\t{}\u00a0"], ids=["spaces", "spaces inside the quotes", "other spaces"]
)
def test_a_code_stored_with_spaces_is_rewritten_by_the_first_run_and_not_by_the_second(db, con) -> None:
    con_espacio = {"Código": con.format(EAN)}
    db.add_all(
        [
            ProductoERP(
                item_id=1,
                codigo=con.format(EAN).replace('"', ""),
                descripcion="PRODUCTO",
                stock=4,
                hash_datos=calcular_hash({**_producto(1, **con_espacio), "Stock": 4}),
            ),
        ]
    )
    db.commit()

    primera = _run_sync(db, [_producto(1, **con_espacio), _producto(2, **{"Código": "MGN-000 BK "})], {1: 4, 2: 0})
    assert _codigos(db) == {1: EAN, 2: "MGN-000 BK"}
    assert (primera["productos_nuevos"], primera["productos_actualizados"]) == (1, 1)

    segunda = _run_sync(db, [_producto(1, **con_espacio), _producto(2, **{"Código": "MGN-000 BK "})], {1: 4, 2: 0})
    assert _codigos(db) == {1: EAN, 2: "MGN-000 BK"}
    assert (segunda["productos_nuevos"], segunda["productos_actualizados"]) == (0, 0)


def test_a_clean_code_keeps_its_hash(db) -> None:
    """Only the products with spaces are rewritten when this is deployed."""
    db.add(
        ProductoERP(item_id=1, codigo=EAN, descripcion="PRODUCTO", stock=4, hash_datos=calcular_hash(_hash_row(EAN)))
    )
    db.commit()

    assert _run_sync(db, [_producto(1, **{"Código": EAN})], {1: 4})["productos_actualizados"] == 0


def _hash_row(codigo: str) -> dict:
    return {**_producto(1, **{"Código": codigo}), "Stock": 4}


def test_a_product_out_of_the_query_is_compared_with_the_clean_code(db) -> None:
    db.add_all(
        [
            TBItem(comp_id=1, item_id=7, item_code=f"{EAN} ", item_desc="producto"),
            ProductoERP(item_id=7, codigo=EAN, descripcion="PRODUCTO"),
        ]
    )
    db.commit()

    assert abm_desactualizados(db, {999}) == []
