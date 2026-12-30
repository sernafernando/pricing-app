"""GBP's product codes are stored without the spaces they bring at the start or end (owner 30/12): Postgres does not
ignore them, so a scan or a SKU match missed the product. A space in the middle is part of the code."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from app.models.tb_item import TBItem
from app.scripts.sync_ageing import _build_upsert_rows, _resolve_codigo_map
from app.services.tb_item_row import upsert_tb_item
from app.utils.text import CODE_EDGES, clean_code

EAN = "7790000000017"


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        (f"{EAN}    ", EAN),
        (f" {EAN}", EAN),
        (f"\t{EAN}\r\n", EAN),
        (f"\u00a0{EAN}\u00a0", EAN),
        (f"\ufeff{EAN}\u200b", EAN),
        ("MGN-000 BK ", "MGN-000 BK"),
        ("NN00 - DESHABILITADO", "NN00 - DESHABILITADO"),
        ("AB\u00a0C", "AB\u00a0C"),
        ("   ", ""),
        ("", ""),
        (None, None),
        (17, 17),
    ],
)
def test_only_the_edges_are_cleaned(raw, clean) -> None:
    assert clean_code(raw) == clean


def test_the_item_copy_stores_it_clean_keeps_gbps_row_and_a_second_run_changes_nothing(db) -> None:
    row = {"comp_id": 1, "item_id": 91, "item_code": f"{EAN}    ", "item_desc": "Demo"}

    assert upsert_tb_item(db, row) == "nuevo"
    db.flush()

    item = db.query(TBItem).filter(TBItem.item_id == 91).one()
    assert (item.item_code, item.raw["item_code"]) == (EAN, f"{EAN}    ")
    assert upsert_tb_item(db, row) == "sin_cambios"


def test_a_code_stored_with_spaces_is_cleaned_the_next_time_gbp_sends_the_item(db) -> None:
    row = {"comp_id": 1, "item_id": 92, "item_code": f"{EAN} "}
    db.add(TBItem(comp_id=1, item_id=92, item_code=f"{EAN} ", raw=dict(row)))
    db.flush()

    assert upsert_tb_item(db, row) == "actualizado"
    assert db.query(TBItem).filter(TBItem.item_id == 92).one().item_code == EAN


@pytest.mark.parametrize("stored", [EAN, f"{EAN} "], ids=["product already clean", "product not clean yet"])
def test_the_ageing_finds_the_product_whatever_side_has_the_spaces(stored) -> None:
    row = {"Código": f"{EAN}    ", "Ageing": "12"}
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = [(stored, 501)]

    codigos = _resolve_codigo_map(db, {row["Código"]})
    rows, skipped = _build_upsert_rows([row], codigos, sync_ts=datetime.now(UTC))

    assert db.execute.call_args.args[1] == {"codigos": [EAN], "bordes": CODE_EDGES}
    assert (rows[0]["item_id"], rows[0]["ageing_dias"], skipped) == (501, 12, 0)
