"""`tb_tiendanube_orders.tno_orderid` goes from int4 to BIGINT (TN order ids crossed 2**31 - 1 on 2026-12-10). The
downgrade refuses while a stored id does not fit int4, and narrows the column back when every id fits."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270165_tn_orders_mirror_bigint"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
BIG_ID = 2_153_740_153
_STUB = (
    "CREATE TABLE tb_tiendanube_orders (comp_id INTEGER NOT NULL, tno_id BIGINT NOT NULL, tno_orderid INTEGER, "
    "soh_id BIGINT, PRIMARY KEY (comp_id, tno_id))",
    "CREATE INDEX ix_tb_tiendanube_orders_tno_orderid ON tb_tiendanube_orders (tno_orderid)",
    "INSERT INTO tb_tiendanube_orders (comp_id, tno_id, tno_orderid) VALUES (1, 1, 1802267737)",
)
_TYPE = (
    "SELECT data_type FROM information_schema.columns WHERE table_name = 'tb_tiendanube_orders' "
    "AND column_name = 'tno_orderid' AND table_schema = current_schema()"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUB:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def _type(eng) -> str:
    with eng.connect() as conn:
        return conn.execute(text(_TYPE)).scalar_one()


def test_one_parent_and_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270164_ml_coupon_campaigns_tienda"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_widens_the_column_keeping_rows_and_index() -> None:
    with throwaway_schema(_build) as eng:
        assert _type(eng) == "bigint"
        with eng.begin() as conn:
            conn.execute(
                text(f"INSERT INTO tb_tiendanube_orders (comp_id, tno_id, tno_orderid) VALUES (1, 2, {BIG_ID})")
            )
            rows = conn.execute(text("SELECT tno_orderid FROM tb_tiendanube_orders ORDER BY tno_id")).scalars().all()
            assert rows == [1802267737, BIG_ID]
            plan = (
                conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes WHERE tablename = 'tb_tiendanube_orders' AND schemaname = current_schema()"
                    )
                )
                .scalars()
                .all()
            )
            assert "ix_tb_tiendanube_orders_tno_orderid" in plan


@pytest.mark.postgres
def test_downgrade_refuses_while_an_id_does_not_fit_int4() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(
                text(f"INSERT INTO tb_tiendanube_orders (comp_id, tno_id, tno_orderid) VALUES (1, 2, {BIG_ID})")
            )
        with pytest.raises(RuntimeError, match="above int4"):
            run_migration(eng, "downgrade", _PATH)
        assert _type(eng) == "bigint"


@pytest.mark.postgres
def test_downgrade_narrows_back_when_every_id_fits() -> None:
    with throwaway_schema(_build) as eng:
        run_migration(eng, "downgrade", _PATH)
        assert _type(eng) == "integer"
