"""`20270177_ml_coupon_seed_used` (cupones-oct-nov S1): the "Cantidad de ventas" of ML's coupon screen stored as the
`used_coupons` of the ten hand-loaded October/November 2026 campaigns, only where it is NULL; the live campaigns are
never touched, and the downgrade clears only a row that still holds our value. Runs in a throwaway Postgres schema."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270177_ml_coupon_seed_used"
_VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
_PATH = _VERSIONS / f"{REVISION}.py"

# The owner's paste of ML's screen, 21/12/2026; ML shows "-" for a campaign nobody used.
PASTED = {
    -202610001: 164,
    -202610002: 0,
    -202610003: 17,
    -202610004: 97,
    -202610005: 756,
    -202610006: 4,
    -202611001: 474,
    -202611002: 41,
    -202611003: 0,
    -202611004: 1,
}
LIVE = {1996251: 209, 1996291: None}


def _module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _table(eng) -> None:
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE ml_coupon_campaigns (campaign_id BIGINT PRIMARY KEY, ml_id VARCHAR(40) NOT NULL UNIQUE,"
                " used_coupons INTEGER)"
            )
        )


def _seeded(eng) -> None:
    _table(eng)
    with eng.begin() as conn:
        rows = [(n, f"SEED-{abs(n)}", None) for n in PASTED] + [(n, f"C-MLA{n}", used) for n, used in LIVE.items()]
        for number, ml_id, used in rows:
            conn.execute(
                text("INSERT INTO ml_coupon_campaigns VALUES (:n, :ml, :used)"),
                {"n": number, "ml": ml_id, "used": used},
            )


def _used(eng) -> dict[int, int | None]:
    with eng.begin() as conn:
        return dict(conn.execute(text("SELECT campaign_id, used_coupons FROM ml_coupon_campaigns")).tuples().all())


def test_chains_after_the_tn_orders_migration_and_covers_every_seeded_campaign() -> None:
    module = _module(_PATH)
    assert (module.revision, module.down_revision) == (REVISION, "20270176_tn_pedidos_gbp")
    assert len(REVISION) <= 32
    seed = _module(_VERSIONS / "20270164_ml_coupon_campaigns_tienda.py").SEED
    assert module.USED == PASTED
    assert set(module.USED) == {row[0] for row in seed}


@pytest.mark.postgres
def test_stores_the_pasted_counts_and_never_touches_the_live_campaigns() -> None:
    with throwaway_schema(_seeded) as eng:
        run_migration(eng, "upgrade", _PATH)
        assert _used(eng) == {**PASTED, **LIVE}
        run_migration(eng, "downgrade", _PATH)
        assert _used(eng) == {**{n: None for n in PASTED}, **LIVE}


@pytest.mark.postgres
def test_a_count_already_there_is_kept_both_ways() -> None:
    with throwaway_schema(_seeded) as eng:
        with eng.begin() as conn:
            conn.execute(text("UPDATE ml_coupon_campaigns SET used_coupons = 500 WHERE campaign_id = -202611001"))
        run_migration(eng, "upgrade", _PATH)
        assert _used(eng) == {**PASTED, **LIVE, -202611001: 500}
        with eng.begin() as conn:
            conn.execute(text("UPDATE ml_coupon_campaigns SET used_coupons = 42 WHERE campaign_id = -202611002"))
        run_migration(eng, "downgrade", _PATH)
        kept = {-202611001: 500, -202611002: 42}
        assert _used(eng) == {**{n: None for n in PASTED}, **LIVE, **kept}


@pytest.mark.postgres
def test_a_database_without_the_seeded_campaigns_changes_nothing() -> None:
    with throwaway_schema(_table) as eng:
        run_migration(eng, "upgrade", _PATH)
        run_migration(eng, "downgrade", _PATH)
        assert _used(eng) == {}
