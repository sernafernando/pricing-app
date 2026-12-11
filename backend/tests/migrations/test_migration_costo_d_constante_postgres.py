"""`20270126_costo_d_constante` (owner 11/12: Costo D "en % como el resto y con fecha"): `pricing_constants` gets
`costo_d_porcentaje`, 6.5 on every existing version and by default on a new one, so nothing changes until the owner
loads a new value. It also creates the `costo_d_dirty` queue and `costo_manual` on both metrics tables, backfilled
from the manual cost audit rows. The downgrade drops all of it. Runs in a throwaway Postgres schema next to bare
stand-ins of the tables it touches; every value is invented."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270126_costo_d_constante"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE pricing_constants (id SERIAL PRIMARY KEY, varios_porcentaje NUMERIC(5, 2) NOT NULL, "
    "fecha_desde DATE NOT NULL, fecha_hasta DATE)",
    "INSERT INTO pricing_constants (varios_porcentaje, fecha_desde, fecha_hasta) VALUES "
    "(6.5, '2025-01-01', '2026-05-31'), (7, '2026-06-01', NULL)",
    "CREATE TABLE ventas_fuera_ml_metricas (id SERIAL PRIMARY KEY, it_transaction BIGINT NOT NULL)",
    "CREATE TABLE ventas_tienda_nube_metricas (id SERIAL PRIMARY KEY, it_transaction BIGINT NOT NULL)",
    "INSERT INTO ventas_fuera_ml_metricas (it_transaction) VALUES (101), (102)",
    "INSERT INTO ventas_tienda_nube_metricas (it_transaction) VALUES (101), (201)",
    "CREATE TABLE auditoria (id SERIAL PRIMARY KEY, tipo_accion VARCHAR(50), valores_nuevos JSONB)",
    # 101 edited by hand on the fuera ML row (not on the TN one with the same number), 201 on the TN row; 102 only
    # through the PDF list (another origin): not a metrics row cost.
    "INSERT INTO auditoria (tipo_accion, valores_nuevos) VALUES "
    '(\'VENTA_COSTO_EDITADO\', \'{"venta": {"origen": "metrica", "it_transaction": 101}}\'), '
    '(\'VENTA_COSTO_EDITADO\', \'{"venta": {"origen": "tn_metrica", "it_transaction": 201}}\'), '
    '(\'VENTA_COSTO_EDITADO\', \'{"venta": {"origen": "pdf", "it_transaction": 102}}\')',
]
_COLUMNA = (
    "SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'pricing_constants' AND column_name = 'costo_d_porcentaje'"
)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_after_ventas_fuera_doc_identidad_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    # Assigned by the orchestrator: ... 0125 ventas fuera doc identidad -> 0126 this.
    assert script.get_revision(REVISION).down_revision == "20270125_ventas_fuera_doc_identidad"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_every_version_gets_6_5_a_new_one_too_and_the_downgrade_drops_only_the_column() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            existentes = conn.execute(text("SELECT costo_d_porcentaje FROM pricing_constants ORDER BY id")).scalars()
            assert list(existentes) == [Decimal("6.50"), Decimal("6.50")]
            conn.execute(
                text("INSERT INTO pricing_constants (varios_porcentaje, fecha_desde) VALUES (7, '2027-01-01')")
            )
            nueva = conn.execute(text("SELECT costo_d_porcentaje FROM pricing_constants WHERE id = 3")).scalar_one()
            assert nueva == Decimal("6.50")
            conn.execute(text("UPDATE pricing_constants SET costo_d_porcentaje = 8.25 WHERE id = 3"))
            cargada = conn.execute(text("SELECT costo_d_porcentaje FROM pricing_constants WHERE id = 3")).scalar_one()
            assert cargada == Decimal("8.25")
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text(_COLUMNA)).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM pricing_constants")).scalar_one() == 3


@pytest.mark.postgres
def test_the_manual_costs_are_backfilled_from_the_audit_and_the_downgrade_drops_them_and_the_queue() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            fuera = conn.execute(
                text("SELECT it_transaction, costo_manual FROM ventas_fuera_ml_metricas ORDER BY it_transaction")
            ).all()
            tn = conn.execute(
                text("SELECT it_transaction, costo_manual FROM ventas_tienda_nube_metricas ORDER BY it_transaction")
            ).all()
            assert [tuple(f) for f in fuera] == [(101, True), (102, False)]
            assert [tuple(f) for f in tn] == [(101, False), (201, True)]
            conn.execute(text("INSERT INTO costo_d_dirty (item_id, desde) VALUES (5, '2026-06-01')"))
            assert conn.execute(text("SELECT attempts FROM costo_d_dirty")).scalar_one() == 0
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            restantes = conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
                    "AND column_name = 'costo_manual'"
                )
            ).scalar_one()
            assert restantes == 0
            assert conn.execute(text("SELECT to_regclass('costo_d_dirty')")).scalar() is None
