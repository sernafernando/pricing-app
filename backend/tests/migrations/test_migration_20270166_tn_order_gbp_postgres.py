"""`20270166_tn_order_gbp` (tn-pedidos-sombra S1): one shadow row per Tienda Nube order, holding the GBP order Pricing
would send and its comparison with the order GBP's own TN module created. A NEW table, nothing existing changes; the
downgrade drops it. Runs in a throwaway Postgres schema."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270166_tn_order_gbp"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
BIG_ID = 2_153_740_153
_INSERT = (
    "INSERT INTO tn_order_gbp (tn_order_id, state, built_at, tn_updated_at_seen) VALUES (:id, :state, now(), now())"
)


def _build(eng) -> None:
    run_migration(eng, "upgrade", _PATH)


def _columns(conn) -> dict[str, tuple[str, str]]:
    rows = conn.execute(
        text(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'tn_order_gbp'"
        )
    ).all()
    return {name: (kind, nullable) for name, kind, nullable in rows}


def test_chains_after_the_orders_mirror_fix_and_keeps_a_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270165_tn_orders_mirror_bigint"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_upgrade_creates_the_table_with_english_columns() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert _columns(conn) == {
                "tn_order_id": ("bigint", "NO"),
                "state": ("character varying", "NO"),
                "review_reasons": ("jsonb", "NO"),
                "target_ssos_id": ("integer", "YES"),
                "payment_kind": ("character varying", "YES"),
                "payload": ("jsonb", "YES"),
                "built_at": ("timestamp with time zone", "NO"),
                "tn_updated_at_seen": ("timestamp with time zone", "NO"),
                "gbp_soh_id": ("bigint", "YES"),
                "gbp_bra_id": ("integer", "YES"),
                "comparison_status": ("character varying", "NO"),
                "comparison": ("jsonb", "YES"),
                "compared_at": ("timestamp with time zone", "YES"),
                "would_actions": ("jsonb", "NO"),
                "error": ("text", "YES"),
            }


@pytest.mark.postgres
def test_a_big_tn_id_fits_the_primary_key_and_the_defaults_are_pending_and_empty_lists() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), {"id": BIG_ID, "state": "built"})
            row = conn.execute(
                text("SELECT tn_order_id, comparison_status, review_reasons, would_actions FROM tn_order_gbp")
            ).one()
        assert tuple(row) == (BIG_ID, "pending", [], [])
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text(_INSERT), {"id": BIG_ID, "state": "built"})


@pytest.mark.postgres
@pytest.mark.parametrize("state", ["built", "review", "skipped"])
def test_every_state_is_accepted(state: str) -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), {"id": 1, "state": state})


@pytest.mark.postgres
def test_an_unknown_state_or_comparison_status_is_refused() -> None:
    with throwaway_schema(_build) as eng:
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text(_INSERT), {"id": 1, "state": "sent"})
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text(_INSERT), {"id": 2, "state": "built"})
                conn.execute(text("UPDATE tn_order_gbp SET comparison_status = 'done' WHERE tn_order_id = 2"))


@pytest.mark.postgres
def test_the_lists_the_worker_and_the_tab_filter_on_are_indexed() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            indexes = (
                conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE tablename = 'tn_order_gbp' AND schemaname = current_schema()"
                    )
                )
                .scalars()
                .all()
            )
    assert {"ix_tn_order_gbp_state", "ix_tn_order_gbp_comparison_status", "ix_tn_order_gbp_tn_updated_at_seen"} <= set(
        indexes
    )


@pytest.mark.postgres
def test_downgrade_drops_the_table() -> None:
    with throwaway_schema(_build) as eng:
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert _columns(conn) == {}
