"""Rentabilidad of Ventas por fuera and of Tienda Nube leave out the stored rows of a GBP document flagged as gone from GBP
(odd/tasks/metricas-fuera-borrado-en-gbp.md S4; live-GBP study §7.2): the guid sync sets `borrado_en_gbp_at` on a
sale document GBP deleted or redid; the metric rows already written for it stay in the table and count nowhere.

Same throwaway world as `test_rentabilidad_sin_costo_postgres`. Invented data.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.endpoints import rentabilidad_fuera as rentabilidad_fuera_ep
from app.api.endpoints import rentabilidad_tienda_nube as rentabilidad_tn_ep
from tests.rentabilidad.test_rentabilidad_sin_costo_postgres import (  # noqa: F401 (db is a fixture)
    DESDE,
    HASTA,
    _card,
    _figures,
    _fuera,
    _tn,
    _user,
    db,
)

pytestmark = pytest.mark.postgres


def test_fuera_rows_of_a_document_gone_from_gbp_are_left_out(db: Session, monkeypatch) -> None:  # noqa: F811
    """odd/tasks/metricas-fuera-borrado-en-gbp.md S4: the rows already written for a GBP document the guid sync flagged
    `borrado_en_gbp_at` stay in the table but count nowhere: cards, product search, filter options."""
    # brand visibility reads stock tables this schema does not have; brands are not what this test checks
    monkeypatch.setattr(rentabilidad_fuera_ep, "filter_visible_brands", lambda db, marcas, keep: marcas)
    before = _figures(_card(_fuera(db), "ACME"))
    db.execute(
        text(
            "INSERT INTO tb_commercial_transactions (ct_transaction, ct_date, borrado_en_gbp_at)"
            " VALUES (990001, '2026-01-15 12:00:00', '2026-12-02 03:00:00')"
        )
    )
    db.execute(
        text(
            "INSERT INTO ventas_fuera_ml_metricas (it_transaction, ct_transaction, fecha_venta, item_id, codigo,"
            " descripcion, marca, categoria, cantidad, signo, monto_total, costo_total) VALUES (990, 990001,"
            " '2026-01-15 12:00:00', 1990, 'BORRADA', 'Producto', 'ACME', 'SOLO_BORRADA', 1, 1, 99999, 1)"
        )
    )
    db.commit()

    assert _figures(_card(_fuera(db), "ACME")) == before
    found = rentabilidad_fuera_ep.buscar_productos_fuera(
        sm_alcance=None,
        q="BORRADA",
        fecha_desde=DESDE,
        fecha_hasta=HASTA,
        sucursal=None,
        vendedor=None,
        db=db,
        current_user=_user(),
    )
    assert found == []
    filtros = rentabilidad_fuera_ep.obtener_filtros_disponibles_fuera(
        sm_alcance=None,
        fecha_desde=DESDE,
        fecha_hasta=HASTA,
        sucursal=None,
        vendedor=None,
        marcas=None,
        categorias=None,
        subcategorias=None,
        db=db,
        current_user=_user(),
    )
    assert "SOLO_BORRADA" not in filtros["categorias"]
    assert "Cat" in filtros["categorias"]


def test_tienda_nube_rows_of_a_document_gone_from_gbp_are_left_out(db: Session, monkeypatch) -> None:  # noqa: F811
    """S4 for Tienda Nube: the TN rows already written for a flagged GBP document stay in the table but count nowhere:
    cards, product search, filter options."""
    monkeypatch.setattr(rentabilidad_tn_ep, "filter_visible_brands", lambda db, marcas, keep: marcas)
    # a user who may see the ganancia (without `ventas_tn.ver_ganancia` it comes blank)
    monkeypatch.setattr(rentabilidad_tn_ep.PermisosService, "tiene_permiso", lambda *_: True)
    before = _figures(_card(_tn(db), "ACME"))
    db.execute(
        text(
            "INSERT INTO tb_commercial_transactions (ct_transaction, ct_date, borrado_en_gbp_at)"
            " VALUES (990002, '2026-01-15 12:00:00', '2026-12-02 03:00:00')"
        )
    )
    db.execute(
        text(
            "INSERT INTO ventas_tienda_nube_metricas (it_transaction, ct_transaction, fecha_venta, item_id, codigo,"
            " descripcion, marca, categoria, cantidad, signo, monto_total, costo_total) VALUES (991, 990002,"
            " '2026-01-15 12:00:00', 1991, 'BORRADA', 'Producto', 'ACME', 'SOLO_BORRADA', 1, 1, 99999, 1)"
        )
    )
    db.commit()

    assert _figures(_card(_tn(db), "ACME")) == before
    found = rentabilidad_tn_ep.buscar_productos_tienda_nube(
        q="BORRADA", fecha_desde=DESDE, fecha_hasta=HASTA, db=db, current_user=_user()
    )
    assert found == []
    filtros = rentabilidad_tn_ep.obtener_filtros_tienda_nube(
        fecha_desde=DESDE,
        fecha_hasta=HASTA,
        marcas=None,
        categorias=None,
        subcategorias=None,
        db=db,
        current_user=_user(),
    )
    assert "SOLO_BORRADA" not in filtros["categorias"]
    assert "Cat" in filtros["categorias"]
