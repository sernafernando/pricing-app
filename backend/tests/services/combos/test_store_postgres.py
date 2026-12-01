"""Apply a reconcile plan to `combo_componentes` on a real Postgres
(combos-propios C1): `updated_at`, the advisory lock and the real row counts
are Postgres behaviour the in-memory SQLite fixture does not prove. The CHECK
(cantidad > 0) and the primary key are proven on the migrated table in
`tests/migrations/test_migration_combo_componentes_postgres.py`."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.models.combo_componente import ComboComponente
from app.models.costo_si import CostoSiDirty, CostoSiPaso
from app.models.ml_orders_ops import MlOrderItemOps
from app.models.ml_sale_line import MlSaleLine
from app.models.sell_dirty import SellDirty
from app.models.venta_tienda_nube_metrica import VentaTiendaNubeMetrica
from app.services.combos import store
from app.services.combos.reconcile import plan_combo, plan_full
from app.services.costo_si import queue as costo_si_queue
from app.services.costo_si.fuentes import INICIO_SIN_SELL_IN
from tests.services.sell._schema import PDF_TABLES, USUARIOS
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

D = Decimal
# Plus the sale sources and `sell_dirty`: a changed combo re-queues its sales (`store.apply`).
_TABLES = [
    ComboComponente.__table__,
    *PDF_TABLES,  # the fuera sales since VPF T4
    VentaTiendaNubeMetrica.__table__,
    MlOrderItemOps.__table__,
    MlSaleLine.__table__,
    SellDirty.__table__,
    # A changed combo also queues its costo SI follow-ups (`costo_si_dirty.bom_desde`), from its components' first step.
    CostoSiPaso.__table__,
    CostoSiDirty.__table__,
]


@pytest.fixture()
def pg_sessions() -> Iterator[sessionmaker]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"combo_store_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            conn.execute(text(USUARIOS))  # referenced by `ventas_fuera_pdf_cargas`
            for table in _TABLES:
                table.create(bind=conn)
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture()
def pg_session(pg_sessions: sessionmaker) -> Iterator[Session]:
    session = pg_sessions()
    try:
        yield session
    finally:
        session.close()


def _seed(db: Session, rows) -> None:
    for combo, componente, cantidad in rows:
        db.add(ComboComponente(combo_item_id=combo, componente_item_id=componente, cantidad=cantidad))
    db.commit()


@pytest.mark.postgres
class TestApply:
    def test_full_snapshot_round_trip(self, pg_session: Session) -> None:
        _seed(pg_session, [(100, 500, 1), (100, 600, 1), (200, 700, 1)])
        db = pg_session
        before = db.execute(text("SELECT updated_at FROM combo_componentes WHERE componente_item_id = 500")).scalar()

        plan = plan_full({100: {500: D("2"), 601: D("1")}, 200: {700: D("1")}}, store.load_current(db))
        counts = store.apply(db, plan)
        db.commit()

        assert counts == {"inserted": 1, "updated": 1, "deleted": 1}
        assert store.load_current(db) == {100: {500: D("2"), 601: D("1")}, 200: {700: D("1")}}
        after = db.execute(text("SELECT updated_at FROM combo_componentes WHERE componente_item_id = 500")).scalar()
        assert after > before

    def test_a_second_run_with_the_same_snapshot_changes_nothing(self, pg_session: Session) -> None:
        db = pg_session
        snapshot = {100: {500: D("1.5")}}
        store.apply(db, plan_full(snapshot, store.load_current(db)))
        db.commit()
        assert plan_full(snapshot, store.load_current(db)).is_empty

    def test_load_combo_and_per_combo_apply_leave_other_combos_alone(self, pg_session: Session) -> None:
        _seed(pg_session, [(100, 500, 1), (100, 600, 1), (200, 700, 1)])
        db = pg_session

        plan = plan_combo(100, {500: D("1")}, store.load_combo(db, 100))
        store.apply(db, plan)
        db.commit()

        assert store.load_current(db) == {100: {500: D("1")}, 200: {700: D("1")}}

    def test_counts_are_the_rows_actually_written(self, pg_sessions: sessionmaker) -> None:
        # The plan is computed, then an out-of-band writer gets there first: the counts must
        # say what this apply changed, and a pair that is already there must not raise.
        db = pg_sessions()
        other = pg_sessions()
        try:
            _seed(db, [(100, 500, 1), (100, 600, 1), (200, 700, 1)])
            plan = plan_full({100: {500: D("2"), 601: D("1"), 602: D("1")}, 200: {}}, store.load_current(db))
            db.commit()
            assert len(plan.inserts) == 2 and len(plan.updates) == 1 and len(plan.deletes) == 2

            other.execute(
                text("INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (100, 601, 1)")
            )
            other.execute(text("UPDATE combo_componentes SET cantidad = 2 WHERE componente_item_id = 500"))
            other.execute(text("DELETE FROM combo_componentes WHERE componente_item_id = 700"))
            other.commit()

            counts = store.apply(db, plan)
            db.commit()

            assert counts == {"inserted": 1, "updated": 0, "deleted": 1}
            assert store.load_current(db) == {100: {500: D("2"), 601: D("1"), 602: D("1")}}
        finally:
            db.close()
            other.close()

    def test_load_takes_the_reconcile_lock_until_the_transaction_ends(self, pg_sessions: sessionmaker) -> None:
        # load + apply must be one critical section: a second reconcile waits for the first to commit.
        db = pg_sessions()
        other = pg_sessions()
        try:
            store.load_current(db)
            assert other.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": store.LOCK_KEY}).scalar() is False
            other.rollback()
            db.commit()
            store.load_combo(db, 100)
            assert other.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": store.LOCK_KEY}).scalar() is False
            other.rollback()
            db.rollback()
            assert other.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": store.LOCK_KEY}).scalar() is True
        finally:
            db.close()
            other.close()


def _paso(db: Session, item_id: int, fecha: date) -> None:
    """A costo SI step of `item_id` in force from `fecha` (only the columns the queue reads matter)."""
    db.execute(
        text(
            "INSERT INTO costo_si_pasos (item_id, orden, tipo, fecha, cantidad, stock_antes, stock_base, stock_despues)"
            " VALUES (:i, (SELECT count(*) FROM costo_si_pasos WHERE item_id = :i), 'inicio', :f, 0, 0, 0, 0)"
        ),
        {"i": item_id, "f": fecha},
    )
    db.commit()


def _encolados(db: Session) -> list:
    return [tuple(r) for r in db.execute(text("SELECT item_id, bom_desde FROM costo_si_dirty ORDER BY item_id"))]


@pytest.mark.postgres
class TestApplyQueuesCostoSi:
    """A combo's costo SI is its components' sum read with the CURRENT bill of materials on every date, so a BOM
    change moves it from the first date any of its components has a costo SI. `apply` queues the combo in
    `costo_si_dirty` with that date as `bom_desde`, and the drain dispatches what follows a costo SI change (ML
    re-freeze, stored markups, metrics: `costo_si.despues`), the same path a component's history change takes."""

    def test_a_new_negative_row_queues_the_combo_from_its_components_first_step(self, pg_session: Session) -> None:
        db = pg_session
        _seed(db, [(100, 500, 1), (100, 600, 1)])
        _paso(db, 500, date(2026, 11, 1))
        _paso(db, 500, date(2026, 11, 20))
        _paso(db, 600, date(2026, 10, 15))
        _paso(db, 700, date(2026, 11, 5))

        store.apply(db, plan_combo(100, {500: D("1"), 600: D("1"), 700: D("-1")}, store.load_combo(db, 100)))
        db.commit()

        assert _encolados(db) == [(100, date(2026, 10, 15))]

    def test_an_update_and_a_delete_queue_the_combo_counting_the_removed_component(self, pg_session: Session) -> None:
        db = pg_session
        _seed(db, [(100, 500, 1), (100, 700, -1), (200, 600, 1), (200, 800, 1)])
        _paso(db, 500, date(2026, 11, 1))
        _paso(db, 600, date(2026, 11, 1))
        _paso(db, 800, date(2026, 9, 1))  # the removed component: the old sum carried it from 09-01

        store.apply(db, plan_full({100: {500: D("1"), 700: D("-2")}, 200: {600: D("1")}}, store.load_current(db)))
        db.commit()

        assert _encolados(db) == [(100, date(2026, 11, 1)), (200, date(2026, 9, 1))]

    def test_a_combo_whose_components_have_no_costo_si_is_queued_from_the_costo_si_start(
        self, pg_session: Session
    ) -> None:
        db = pg_session
        store.apply(db, plan_combo(100, {500: D("1"), 4772: D("-1")}, store.load_combo(db, 100)))
        db.commit()

        assert _encolados(db) == [(100, INICIO_SIN_SELL_IN)]

    def test_a_nested_combo_counts_its_inner_components(self, pg_session: Session) -> None:
        db = pg_session
        _seed(db, [(300, 900, 1), (100, 500, 1)])
        _paso(db, 500, date(2026, 11, 1))
        _paso(db, 900, date(2026, 10, 1))

        store.apply(db, plan_combo(100, {500: D("1"), 300: D("1")}, store.load_combo(db, 100)))
        db.commit()

        assert _encolados(db) == [(100, date(2026, 10, 1))]

    def test_no_double_queue_the_earliest_date_wins(self, pg_session: Session) -> None:
        db = pg_session
        _paso(db, 500, date(2026, 11, 10))
        _paso(db, 600, date(2026, 10, 20))
        store.apply(db, plan_combo(100, {500: D("1")}, store.load_combo(db, 100)))
        db.commit()
        store.apply(db, plan_combo(100, {500: D("1"), 600: D("-1")}, store.load_combo(db, 100)))
        db.commit()
        store.apply(db, plan_combo(100, {500: D("2"), 600: D("-1")}, store.load_combo(db, 100)))
        db.commit()

        assert _encolados(db) == [(100, date(2026, 10, 20))]

    def test_an_empty_plan_queues_nothing(self, pg_session: Session) -> None:
        db = pg_session
        _seed(db, [(100, 500, 1)])
        _paso(db, 500, date(2026, 11, 1))

        store.apply(db, plan_full({100: {500: D("1")}}, store.load_current(db)))
        db.commit()

        assert _encolados(db) == []

    def test_an_already_queued_combo_keeps_its_recompute_date(self, pg_session: Session) -> None:
        db = pg_session
        _paso(db, 500, date(2026, 11, 1))
        db.execute(text("INSERT INTO costo_si_dirty (item_id, desde) VALUES (100, DATE '2026-11-20')"))
        db.commit()

        store.apply(db, plan_combo(100, {500: D("1")}, store.load_combo(db, 100)))
        db.commit()

        assert [tuple(r) for r in db.execute(text("SELECT item_id, desde, bom_desde FROM costo_si_dirty"))] == [
            (100, date(2026, 11, 20), date(2026, 11, 1))
        ]

    def test_a_combo_row_held_by_the_drain_fails_fast_and_writes_nothing(
        self, pg_sessions: sessionmaker, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The drain holds a queued row `FOR UPDATE` for a whole recompute: the sync waits at most
        `LOCK_TIMEOUT_COMBOS`, then rolls back (bill of materials included) and retries next interval, never a BOM
        written without its follow-ups queued. A queue that succeeds restores the caller's lock_timeout."""
        monkeypatch.setattr(costo_si_queue, "LOCK_TIMEOUT_COMBOS", "200ms")
        db, drain = pg_sessions(), pg_sessions()
        try:
            drain.execute(text("INSERT INTO costo_si_dirty (item_id, desde) VALUES (100, NULL)"))
            drain.commit()
            drain.execute(text("SELECT 1 FROM costo_si_dirty WHERE item_id = 100 FOR UPDATE"))

            with pytest.raises(OperationalError, match="lock timeout"):
                store.apply(db, plan_combo(100, {500: D("1")}, store.load_combo(db, 100)))
            db.rollback()
            drain.rollback()

            assert store.load_combo(db, 100) == {}
            db.execute(text("SET lock_timeout = '7s'"))
            store.apply(db, plan_combo(100, {500: D("1")}, store.load_combo(db, 100)))
            assert db.execute(text("SHOW lock_timeout")).scalar() == "7s"
            db.commit()
            assert _encolados(db) == [(100, INICIO_SIN_SELL_IN)]
        finally:
            db.close()
            drain.close()
