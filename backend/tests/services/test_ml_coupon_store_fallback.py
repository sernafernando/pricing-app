"""The store of a coupon sale whose publication is missing from the published-items mirror (gbs 23/12: 19 "Cupón pagado
por ML" sales with no store, all of missing publications): the one `ml_ventas_metricas` recorded with the sale. A
publication the mirror has is never overridden. Invented data."""

from __future__ import annotations

from typing import Optional

import pytest

from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_venta_metrica import MLVentaMetrica
from app.services.ml_ads.cupones import cupones_report
from app.services.ml_coupon_campaigns import ml_paid, report
from tests.services.test_ml_coupon_campaigns_ml_mirror import GAUSS_STORE, RANGE, SOLD, TP_STORE, campaign, sale, stores

ML_PAID = ("0", "5000")


def recorded(db, order_id: int, *store_ids: Optional[int]) -> None:
    """The sale's rows of `ml_ventas_metricas`, one per order line."""
    for index, store_id in enumerate(store_ids):
        db.add(
            MLVentaMetrica(
                id_operacion=order_id * 10 + index,
                ml_order_id=str(order_id),
                fecha_venta=SOLD,
                cantidad=1,
                monto_total=1,
                mlp_official_store_id=store_id,
            )
        )


def missing(db, mla: str) -> None:
    db.flush()
    db.query(MercadoLibreItemPublicado).filter_by(mlp_publicationID=mla).delete()


def paid_stores(db) -> dict[int, Optional[str]]:
    db.commit()
    return {s.order_id: s.tienda for s in ml_paid.ml_paid_detail(db, *RANGE).sales}


def test_a_missing_publication_takes_the_store_recorded_with_the_sale(db) -> None:
    stores(db)
    for order_id in (1, 2, 3, 4):
        sale(db, order_id, [(f"MLA{order_id}", 1, "100000")], None, line=ML_PAID)
        missing(db, f"MLA{order_id}")
    recorded(db, 1, GAUSS_STORE, GAUSS_STORE)
    recorded(db, 2, GAUSS_STORE, TP_STORE)  # two stores: not decided, as with the mirror
    recorded(db, 3, None)
    # 4 has no recorded sale.
    assert paid_stores(db) == {1: "Gauss", 2: None, 3: None, 4: None}


@pytest.mark.parametrize(
    ("mirror_store", "expected"), [(TP_STORE, "TP-Link"), (None, None), (99999, None)], ids=["known", "null", "unknown"]
)
def test_a_publication_in_the_mirror_is_never_overridden(db, mirror_store, expected) -> None:
    stores(db)
    sale(db, 1, [("MLA1", 1, "100000")], None, line=ML_PAID, store=mirror_store)
    recorded(db, 1, GAUSS_STORE)
    assert paid_stores(db) == {1: expected}


def test_a_cart_with_one_known_publication_keeps_its_store(db) -> None:
    stores(db)
    sale(db, 1, [("MLA1", 1, "100000"), ("MLA2", 1, "50000")], None, line=ML_PAID)
    missing(db, "MLA2")
    recorded(db, 1, GAUSS_STORE, GAUSS_STORE)
    assert paid_stores(db) == {1: "TP-Link"}


def test_a_sale_with_our_coupon_goes_to_its_stores_campaign_and_the_tables_agree(db) -> None:
    """Both campaigns match by percentage. With no store the sale could go to either; recorded as TP-Link's it is only a
    candidate of TP-Link's, and a TP-Link-only user sees it in both tables."""
    stores(db)
    campaign(db, 9001, "15", "1", "30000", tienda="Gauss")
    campaign(db, 9002, "15", "1", "30000")
    sale(db, 1, [("MLA1", 1, "100000")], "15000", line=("15000", "15000"))
    missing(db, "MLA1")
    recorded(db, 1, TP_STORE)
    sale(db, 2, [("MLA2", 1, "100000")], "15000", line=("15000", "15000"), store=GAUSS_STORE)
    db.commit()

    got = report.campaigns_report(db, *RANGE, "TP-Link")
    assert [(c.campaign_id, c.our_orders) for c in got.campaigns] == [(9002, 1)]
    tab = cupones_report(db, *RANGE, "tienda", {TP_STORE})
    assert [(g.label, g.ventas, g.amount_seller) for g in tab.grupos] == [("TP-Link", 1, got.sections[0].total.amount)]
