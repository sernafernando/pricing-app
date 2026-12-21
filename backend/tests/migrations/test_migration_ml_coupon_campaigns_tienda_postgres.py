"""`20270164_ml_coupon_campaigns_tienda` (cupones-ml-espejo S4, S5): a nullable `ml_coupon_campaigns.tienda`, the four
live December 2026 campaigns marked TP-Link's, and the ten finished October/November campaigns of the owner's ML
screen seeded with their store, dates, %, minimum and cap. A database without the stores or the synced campaigns
(a test or dev one) gets the column only. Runs in a throwaway Postgres schema next to bare stand-ins of the tables."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270164_ml_coupon_campaigns_tienda"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"


def _tables(conn) -> None:
    conn.execute(
        text(
            "CREATE TABLE ml_tiendas_oficiales (store_id BIGINT PRIMARY KEY, nombre VARCHAR(100) NOT NULL,"
            " clave VARCHAR(50), orden INTEGER NOT NULL DEFAULT 0)"
        )
    )
    conn.execute(
        text(
            "CREATE TABLE ml_coupon_campaigns (campaign_id BIGINT PRIMARY KEY, ml_id VARCHAR(40) NOT NULL UNIQUE,"
            " seller_id BIGINT NOT NULL, name VARCHAR(200) NOT NULL, status VARCHAR(40), sub_type VARCHAR(40),"
            " percentage NUMERIC(6,2), max_discount NUMERIC(14,2), min_purchase_amount NUMERIC(14,2),"
            " start_date TIMESTAMPTZ, finish_date TIMESTAMPTZ, synced_at TIMESTAMPTZ NOT NULL)"
        )
    )


def _with_stores(eng) -> None:
    with eng.begin() as conn:
        _tables(conn)
        conn.execute(
            text(
                "INSERT INTO ml_tiendas_oficiales VALUES (57997, 'Gauss', NULL, 0), (2645, 'TP-Link', 'tplink', 1),"
                " (471846, 'TP-Link', 'tplink', 2)"
            )
        )
        for number in (1996291, 1996251, 1996242, 1996224):
            conn.execute(
                text(
                    "INSERT INTO ml_coupon_campaigns (campaign_id, ml_id, seller_id, name, synced_at)"
                    " VALUES (:n, :ml, 413, 'x', now())"
                ),
                {"n": number, "ml": f"C-MLA{number}"},
            )
    run_migration(eng, "upgrade", _PATH)


def _empty(eng) -> None:
    with eng.begin() as conn:
        _tables(conn)
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_the_main_head() -> None:
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == (REVISION, "20270163_permisos_propios_modulos")


@pytest.mark.postgres
def test_marks_december_tp_link_and_seeds_the_finished_campaigns_with_their_store() -> None:
    with throwaway_schema(_with_stores) as eng:
        with eng.begin() as conn:
            december = conn.execute(text("SELECT DISTINCT tienda FROM ml_coupon_campaigns WHERE campaign_id > 0")).all()
            assert december == [("TP-Link",)]
            seeded = conn.execute(
                text(
                    "SELECT tienda, count(*) FROM ml_coupon_campaigns WHERE ml_id LIKE 'SEED-%'"
                    " AND seller_id = 413 AND status = 'finished' GROUP BY tienda ORDER BY tienda"
                )
            ).all()
            assert seeded == [("Gauss", 4), ("TP-Link", 6)]
            foll = conn.execute(
                text(
                    "SELECT percentage, min_purchase_amount, max_discount, start_date AT TIME ZONE"
                    " 'America/Argentina/Buenos_Aires', finish_date AT TIME ZONE 'America/Argentina/Buenos_Aires'"
                    " FROM ml_coupon_campaigns WHERE name = 'TO TP-LINK FOLL'"
                )
            ).one()
            assert [str(v) for v in foll] == [
                "12.00",
                "45000.00",
                "24000.00",
                "2026-11-04 00:00:00",
                "2026-11-30 23:59:59",
            ]
        run_migration(eng, "downgrade", _PATH)
        with eng.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM ml_coupon_campaigns")).scalar() == 4


@pytest.mark.postgres
def test_without_stores_nor_synced_campaigns_it_only_adds_the_column() -> None:
    with throwaway_schema(_empty) as eng:
        with eng.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM ml_coupon_campaigns")).scalar() == 0
            assert conn.execute(text("SELECT tienda FROM ml_coupon_campaigns")).all() == []
