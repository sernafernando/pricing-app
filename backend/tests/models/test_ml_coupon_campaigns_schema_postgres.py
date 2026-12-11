"""`20270127_ml_coupon_campaigns` on Postgres (ml-coupon-campaigns T1): the stored copy of ML's seller coupon campaigns
(`ml_coupon_campaigns`, one row per campaign, never deleted) and the contributions' new channel `coupon`, so a coupon
campaign gets its aportes in the same table as the Ads ones. The downgrade removes both. Invented data."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.postgres

_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20270127_ml_coupon_campaigns.py"
PARENT = "20270126_costo_d_constante"

# The contributions table as `20261231_ml_ads_contribution_soft_delete` leaves it (only what this migration touches).
_STUBS = [
    "CREATE TABLE ml_ads_campaign_contributions (id BIGSERIAL PRIMARY KEY, advertiser_id BIGINT NOT NULL, "
    "campaign_id BIGINT, channel VARCHAR(16) NOT NULL DEFAULT 'product_ads', kind VARCHAR(16) NOT NULL, "
    "value NUMERIC(16,2) NOT NULL, date_from DATE NOT NULL, date_to DATE NOT NULL, settlement VARCHAR(24), "
    "created_by_id INTEGER NOT NULL, updated_by_id INTEGER NOT NULL, "
    "CONSTRAINT ck_ml_ads_campaign_contributions_channel CHECK (channel IN ('product_ads', 'display')))",
]


def _module(name: str = "migration_ml_coupon_campaigns"):
    spec = importlib.util.spec_from_file_location(name, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(engine, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    module = _module()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(module, step)()


@pytest.fixture()
def engine():
    from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"ml_coupon_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            for statement in _STUBS:
                conn.execute(text(statement))
        _step(eng, "upgrade")
        yield eng
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _run(engine, sql: str, **params) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def _rejects(engine, sql: str, **params) -> None:
    with pytest.raises(IntegrityError):
        _run(engine, sql, **params)


CAMPAIGN = (
    "INSERT INTO ml_coupon_campaigns (campaign_id, ml_id, seller_id, name, status, start_date, finish_date, "
    "budget, remaining_budget, used_coupons, synced_at) VALUES (:cid, :ml_id, 111, 'TO DEMO', 'started', "
    "'2026-12-03T03:00:00Z', '2027-01-01T02:59:59Z', 6000000, :remaining, 81, now())"
)
CONTRIBUTION = (
    "INSERT INTO ml_ads_campaign_contributions (advertiser_id, campaign_id, channel, kind, value, date_from, date_to, "
    "created_by_id, updated_by_id) VALUES (111, :cid, :channel, 'percentage', 50, '2026-12-01', '2026-12-31', 7, 7)"
)


def test_chains_after_costo_d():
    """Merge order: VFG -> Costo D (`20270126_costo_d_constante`) -> this one."""
    module = _module("migration_ml_coupon_campaigns_meta")
    assert (module.revision, module.down_revision) == ("20270127_ml_coupon_campaigns", PARENT)


@pytest.mark.skipif(
    not (_PATH.parent / f"{PARENT}.py").exists(), reason="provisional: the parent has not merged into this branch yet"
)
def test_its_parent_exists_and_it_is_the_single_head():
    script = ScriptDirectory(str(_PATH.parents[1]))
    assert script.get_revision(PARENT) is not None
    # Not `get_heads() == [this]`: later revisions chain on top; there is still a single head and this is in it.
    [head] = script.get_heads()
    assert "20270127_ml_coupon_campaigns" in {r.revision for r in script.walk_revisions(base="base", head=head)}


def test_a_campaign_is_stored_once_by_its_number_and_by_its_ml_id(engine):
    _run(engine, CAMPAIGN, cid=1996251, ml_id="C-MLA1996251", remaining=4969351)
    _rejects(engine, CAMPAIGN, cid=1996251, ml_id="C-MLA9", remaining=1)
    _rejects(engine, CAMPAIGN, cid=9, ml_id="C-MLA1996251", remaining=1)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT budget - remaining_budget, used_coupons FROM ml_coupon_campaigns")).one()
    assert (int(row[0]), row[1]) == (1030649, 81)


def test_a_campaign_keeps_null_figures_when_ml_sends_none(engine):
    _run(
        engine,
        "INSERT INTO ml_coupon_campaigns (campaign_id, ml_id, seller_id, name, synced_at) "
        "VALUES (1, 'C-MLA1', 111, 'Sin datos', now())",
    )
    with engine.connect() as conn:
        assert conn.execute(text("SELECT budget, remaining_budget, used_coupons FROM ml_coupon_campaigns")).one() == (
            None,
            None,
            None,
        )


def test_contributions_accept_the_coupon_channel_and_still_refuse_others(engine):
    _run(engine, CONTRIBUTION, cid=1996251, channel="coupon")
    _run(engine, CONTRIBUTION, cid=5, channel="product_ads")
    _rejects(engine, CONTRIBUTION, cid=5, channel="otro")


def test_downgrade_drops_the_table_and_the_channel(engine):
    _run(engine, CONTRIBUTION, cid=5, channel="display")
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('ml_coupon_campaigns')")).scalar() is None
    _rejects(engine, CONTRIBUTION, cid=5, channel="coupon")


PICK = (
    "INSERT INTO ml_coupon_assignments (order_id, detail_index, item_index, campaign_id, assigned_by_id) "
    "VALUES (:oid, 0, 0, :cid, 7)"
)


def test_manual_picks_are_kept_one_row_per_pick_as_their_audit_trail(engine):
    """Every pick is a new row (who and when); the newest one of a line is the current one."""
    _run(engine, PICK, oid=2000001, cid=1996251)
    _run(engine, PICK, oid=2000001, cid=None)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT campaign_id, assigned_by_id, assigned_at IS NOT NULL FROM ml_coupon_assignments ORDER BY id")
        ).all()
    assert rows == [(1996251, 7, True), (None, 7, True)]


def test_downgrade_drops_the_picks(engine):
    _run(engine, PICK, oid=2000001, cid=1996251)
    _step(engine, "downgrade")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('ml_coupon_assignments')")).scalar() is None
