"""The backlog comparison (tn-pedidos-gbp S7): for every TN order since 01/10, the shadow against what GBP did, with
the differences split into explained (the owner's decisions, informational fields) and unexplained, before and after
30/11 (from then on GBP's TN module created almost every order). Read-only, from `tn_order_gbp`."""

from __future__ import annotations

from datetime import UTC, datetime

from app.services.tn_pedidos_gbp import reporte
from tests.services.tn_pedidos_sombra.conftest import seed_order
from tests.services.tn_pedidos_sombra.test_api import shadow_row

OCT = datetime(2026, 10, 15, 15, 0, tzinfo=UTC)
DIC = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
SEP = datetime(2026, 9, 20, 15, 0, tzinfo=UTC)


def campo(equal: bool, expected: bool = False, informational: bool = False) -> dict:
    entry = {"ours": 1, "gbp": 1 if equal else 2, "equal": equal, "expected": expected}
    if informational:
        entry["informational"] = True
    return entry


def test_counts_per_period_and_per_field_with_the_unexplained_list(db) -> None:
    filas = [
        (1, OCT, {"comparison_status": "gbp_missing"}),
        (2, DIC, {"comparison_status": "match", "comparison": {"fields": {"ssos_id": campo(False, expected=True)}}}),
        (
            3,
            DIC,
            {
                "comparison_status": "diff",
                "comparison": {
                    "fields": {
                        "seller": campo(False),
                        "ssos_id": campo(False, expected=True),
                        "coupon": campo(False, informational=True),
                        "total": campo(True),
                    }
                },
            },
        ),
        (4, DIC, {"state": "review", "review_reasons": ["item_link_duda"]}),
        (5, SEP, {"comparison_status": "diff", "comparison": {"fields": {"seller": campo(False)}}}),
    ]
    for tn_id, creado, over in filas:
        seed_order(db, tn_id, lines=(), number=3000 + tn_id, tn_created_at=creado)
        db.add(shadow_row(tn_id, **over))
    db.flush()

    datos = reporte.comparacion_backlog(db)

    assert datos["total"] == 4  # the September order is before the backlog start
    assert datos["por_estado"] == {"match": 1, "diff": 1, "gbp_missing": 1, "pending": 1, "review": 1}
    antes, despues = datos["periodos"]
    assert (antes["nombre"], antes["total"], antes["por_estado"]["gbp_missing"]) == ("antes_30_11", 1, 1)
    assert (despues["nombre"], despues["total"], despues["por_estado"]["diff"]) == ("desde_30_11", 3, 1)
    assert {c["campo"]: (c["iguales"], c["explicadas"], c["sin_explicar"]) for c in datos["campos"]} == {
        "seller": (0, 0, 1),
        "ssos_id": (0, 2, 0),
        "coupon": (0, 1, 0),
        "total": (1, 0, 0),
    }
    assert datos["sin_explicar"] == [
        {"tn_order_id": 3, "number": 3003, "tn_created_at": DIC, "campos": ["seller"]},
    ]
