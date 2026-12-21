"""Unit tests for ml_publicar_padron (tb_item mirror, keyset cursor, no SOAP)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.models.tb_item import TBItem
from app.services.ml_publicar_padron import (
    InvalidCursorError,
    decode_cursor,
    encode_cursor,
    list_padron_page,
)


def _add(db, item_id: int, stamp: datetime | None, comp_id: int = 1) -> None:
    db.add(
        TBItem(
            comp_id=comp_id,
            item_id=item_id,
            item_code=f"C-{item_id}",
            item_lastUpdate_byProcess=stamp,
            raw={},
        )
    )
    db.commit()


def test_cursor_roundtrip_and_null_watermark():
    stamp = datetime(2026, 1, 2, 3, 4, 5)
    assert decode_cursor(encode_cursor(stamp, 7)) == (stamp, 7)
    assert decode_cursor(encode_cursor(None, 9)) == (None, 9)
    with pytest.raises(InvalidCursorError):
        decode_cursor("not-a-cursor")


def test_updated_since_aware_is_converted_to_art(db):
    _add(db, 1, datetime(2026, 6, 1, 10, 0))  # 10:00 ART == 13:00 UTC
    since_before = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)  # 09:00 ART -> included
    since_after = datetime(2026, 6, 1, 14, 0, tzinfo=timezone.utc)  # 11:00 ART -> excluded
    assert [i.item_id for i in list_padron_page(db, updated_since=since_before).items] == [1]
    assert list_padron_page(db, updated_since=since_after).items == []


def test_keyset_does_not_skip_rows_when_an_item_updates_mid_sync(db):
    for i in range(1, 5):
        _add(db, i, datetime(2026, 1, i))
    page1 = list_padron_page(db, page_size=2)
    assert [i.item_id for i in page1.items] == [1, 2]
    # item 1 is updated during the sync: with OFFSET this shifts every row and item 3 would be skipped
    db.query(TBItem).filter(TBItem.item_id == 1).update({"item_lastUpdate_byProcess": datetime(2026, 2, 1)})
    db.commit()
    page2 = list_padron_page(db, page_size=2, cursor=page1.next_cursor)
    assert [i.item_id for i in page2.items] == [3, 4]


def test_null_watermark_rows_come_last_and_stay_reachable(db):
    _add(db, 1, None)
    _add(db, 2, datetime(2026, 1, 1))
    _add(db, 3, None)
    page1 = list_padron_page(db, page_size=2)
    assert [i.item_id for i in page1.items] == [2, 1]
    page2 = list_padron_page(db, page_size=2, cursor=page1.next_cursor)
    assert [i.item_id for i in page2.items] == [3]
    assert page2.has_more is False
    assert list_padron_page(db, updated_since=datetime(2025, 1, 1)).items[0].item_id == 2


def test_active_sums_both_flags_and_keeps_them(db):
    db.add(TBItem(comp_id=1, item_id=1, item_code="C-1", raw={"item_disabled": "0", "item_not4Sale": "0"}))
    db.add(TBItem(comp_id=1, item_id=2, item_code="C-2", raw={"item_disabled": "1", "item_not4Sale": "0"}))
    db.add(TBItem(comp_id=1, item_id=3, item_code="C-3", raw={"item_disabled": "0", "item_not4sale": "1"}))
    db.commit()
    got = {i.item_id: (i.active, i.item_disabled, i.item_not4sale) for i in list_padron_page(db).items}
    assert got == {1: (True, False, False), 2: (False, True, False), 3: (False, False, True)}


def test_only_company_one_and_page_size_bounds(db):
    _add(db, 1, datetime(2026, 1, 1))
    _add(db, 99, datetime(2026, 1, 1), comp_id=2)
    assert [i.item_id for i in list_padron_page(db).items] == [1]
    for bad in (0, 1001):
        with pytest.raises(ValueError, match="page_size"):
            list_padron_page(db, page_size=bad)
