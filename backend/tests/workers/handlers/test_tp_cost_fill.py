"""`tp_cost.fill` (metricas-ml-tplink-mode P2): when a list-8 price shows up,
the sales still flagged without a TP cost are filled once, by the worker, with
the same resolver and rules as `app/scripts/backfill_tp_cost.py`.

Postgres only: the queue is fed by triggers on the ERP cost tables, claimed
with `FOR UPDATE SKIP LOCKED`, and woken by `pg_notify`.
"""

from __future__ import annotations

import itertools
import select
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Iterator, List, Optional, Sequence
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, Row, create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.item_cost_list import ItemCostList
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.ml_costo_si import MlOrderItemCostoBackup
from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrdersOps
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.combo_componente import ComboComponente
from app.models.tipo_cambio import TipoCambio
from app.services.combos.componentes import CombosNoSincronizados
from app.services.ml_orders_ingestion import tp_cost_resolver as resolver
from app.services.ml_orders_ingestion import tp_cost_fill
from app.workers.context import WorkerContext
from app.workers.handlers.tp_cost_fill import fill as handler
from app.workers.registry import REGISTRY
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

_TABLES = [
    MlOrdersOps.__table__,
    MlOrderItemCosto.__table__,
    ItemCostList.__table__,
    ItemCostListHistory.__table__,
    ComboComponente.__table__,
    TipoCambio.__table__,
    # The GBP list fallback's TP-store lookup (`tp_cost_resolver.mlas_en_tienda_tp`).
    MlTiendaOficial.__table__,
    MercadoLibreItemPublicado.__table__,
    MlOrderItemCostoBackup.__table__,
]
_ids = itertools.count(1)
_COMBO_AJENO = 99_000


def _install_queue(engine: Engine) -> bool:
    """Installs the queue and its triggers unless the migration (or an earlier
    run) already did: returns whether THIS call installed them, so teardown
    only drops what the fixture created."""
    with engine.begin() as conn:
        if conn.execute(text("SELECT to_regclass('tp_cost_fill_queue')")).scalar() is not None:
            return False
        for statement in tp_cost_fill.UPGRADE_SQL:
            conn.execute(text(statement))
    return True


def _triggers(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'trg_tp_cost_fill%'")).scalar()


def _queue_row(engine: Engine, item_id: int) -> Optional[Row]:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT attempts, last_error FROM tp_cost_fill_queue WHERE item_id = :i"), {"i": item_id}
        ).one_or_none()


@pytest.fixture(scope="module")
def pg_tp_engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    engine = create_engine(POSTGRES_TEST_URL)
    existing = set(inspect(engine).get_table_names())
    created = [t for t in _TABLES if t.name not in existing]
    for table in created:
        table.create(bind=engine)
    installed = _install_queue(engine)
    yield engine
    if installed:
        with engine.begin() as conn:
            for statement in tp_cost_fill.DOWNGRADE_SQL:
                conn.execute(text(statement))
    for table in reversed(created):
        table.drop(bind=engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def _db(monkeypatch: pytest.MonkeyPatch, pg_tp_engine: Engine) -> Iterator[None]:
    monkeypatch.setattr("app.core.database.SessionLocal", sessionmaker(bind=pg_tp_engine))
    # The combos sync has run: an empty `combo_componentes` makes the fill
    # refuse (see `TestBomNotSynced`). An unrelated combo no test touches.
    with _session(pg_tp_engine) as s:
        s.add(ComboComponente(combo_item_id=_COMBO_AJENO, componente_item_id=_COMBO_AJENO + 1, cantidad=1))
        s.commit()
    yield
    with pg_tp_engine.begin() as conn:
        for table in [*_TABLES, "tp_cost_fill_queue"]:
            name = table if isinstance(table, str) else table.name
            conn.execute(text(f"DELETE FROM {name}"))


def _session(engine: Engine) -> Session:
    return sessionmaker(bind=engine)()


def _queued(engine: Engine) -> List[int]:
    with engine.connect() as conn:
        return [r[0] for r in conn.execute(text("SELECT item_id FROM tp_cost_fill_queue ORDER BY item_id"))]


def _clear_queue(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM tp_cost_fill_queue"))


def _venta(session: Session, order_id: int, producto_item_id: int, when: date = date(2026, 10, 1), **tp: Any) -> None:
    moment = datetime.combine(when, datetime.min.time(), tzinfo=timezone.utc)
    session.add(MlOrdersOps(order_id=order_id, seller_id=1, date_created=moment, ml_last_updated=moment))
    session.add(
        MlOrderItemCosto(
            order_id=order_id,
            item_id=f"MLA{order_id}",
            costo_origen=Decimal("100"),
            moneda="ARS",
            costo_unitario_ars=Decimal("100"),
            iva_pct=Decimal("21"),
            precio_unitario=Decimal("1000"),
            fuente="erp_publicacion",
            producto_item_id=producto_item_id,
            **tp,
        )
    )


def _hist(session: Session, item_id: int, price: float, when: date, coslis_id: int = 8, curr_id: int = 1) -> None:
    session.add(
        ItemCostListHistory(
            iclh_id=next(_ids),
            comp_id=1,
            coslis_id=coslis_id,
            item_id=item_id,
            iclh_price=price,
            curr_id=curr_id,
            iclh_cd=datetime.combine(when, datetime.min.time()),
        )
    )


def _lista(session: Session, item_id: int, price: float, coslis_id: int = 8, curr_id: int = 1) -> None:
    session.add(ItemCostList(comp_id=1, coslis_id=coslis_id, item_id=item_id, coslis_price=price, curr_id=curr_id))


def _tp(engine: Engine, order_id: int) -> Row:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT costo_tp_unitario_ars, costo_tp_fuente FROM ml_order_item_costos WHERE order_id = :o"),
            {"o": order_id},
        ).one()


def _ctx() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(timezone.utc) + timedelta(seconds=30), worker_name="w")


@pytest.mark.postgres
class TestTrigger:
    def test_a_list8_insert_enqueues_the_item_and_other_lists_do_not(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _lista(s, 500, 80)
            _lista(s, 501, 80, coslis_id=1)
            s.commit()

        assert _queued(pg_tp_engine) == [500]

    def test_a_price_or_currency_change_enqueues_and_a_no_op_update_does_not(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _lista(s, 500, 80)
            _lista(s, 501, 80)
            _lista(s, 502, 80)
            _lista(s, 503, 80, coslis_id=1)
            s.commit()
        _clear_queue(pg_tp_engine)

        with pg_tp_engine.begin() as conn:
            conn.execute(text("UPDATE tb_item_cost_list SET coslis_price = 90 WHERE item_id = 500"))
            conn.execute(text("UPDATE tb_item_cost_list SET curr_id = 2 WHERE item_id = 501"))
            conn.execute(text("UPDATE tb_item_cost_list SET coslis_price = 80, coslis_cd = now() WHERE item_id = 502"))
            conn.execute(text("UPDATE tb_item_cost_list SET coslis_price = 99 WHERE item_id = 503"))

        assert _queued(pg_tp_engine) == [500, 501]

    def test_a_list8_history_row_enqueues_its_item(self, pg_tp_engine: Engine) -> None:
        """The resolver reads the HISTORY, and the ERP sync writes the current
        list before the history: the history insert must wake the fill too."""
        with _session(pg_tp_engine) as s:
            _hist(s, 600, 80, date(2026, 10, 1))
            _hist(s, 601, 80, date(2026, 10, 1), coslis_id=1)
            s.commit()

        assert _queued(pg_tp_engine) == [600]

    def test_a_list8_history_price_correction_enqueues_and_others_do_not(self, pg_tp_engine: Engine) -> None:
        """`sync_item_cost_history` corrects existing history rows with UPDATE:
        a fixed list-8 price must re-queue its item."""
        with _session(pg_tp_engine) as s:
            _hist(s, 700, 80, date(2026, 9, 1))
            _hist(s, 701, 80, date(2026, 9, 1))
            _hist(s, 702, 80, date(2026, 9, 1))
            _hist(s, 703, 80, date(2026, 9, 1), coslis_id=1)
            s.commit()
        _clear_queue(pg_tp_engine)

        with pg_tp_engine.begin() as conn:
            conn.execute(text("UPDATE tb_item_cost_list_history SET iclh_price = 85 WHERE item_id = 700"))
            conn.execute(text("UPDATE tb_item_cost_list_history SET curr_id = 2 WHERE item_id = 701"))
            conn.execute(
                text("UPDATE tb_item_cost_list_history SET iclh_price = 80, iclh_lote = 'x' WHERE item_id = 702")
            )
            conn.execute(text("UPDATE tb_item_cost_list_history SET iclh_price = 99 WHERE item_id = 703"))

        assert _queued(pg_tp_engine) == [700, 701]

    def test_the_trigger_notifies_the_channel(self, pg_tp_engine: Engine) -> None:
        raw = pg_tp_engine.raw_connection()
        try:
            raw.driver_connection.autocommit = True
            cursor = raw.cursor()
            cursor.execute(f"LISTEN {tp_cost_fill.CHANNEL}")
            with _session(pg_tp_engine) as s:
                _lista(s, 500, 80)
                s.commit()
            select.select([raw.driver_connection], [], [], 5)
            raw.driver_connection.poll()
            channels = [n.channel for n in raw.driver_connection.notifies]
        finally:
            # Never hand an autocommit connection back to the pool: the next
            # session would run without a transaction (and without savepoints).
            raw.invalidate()

        assert tp_cost_fill.CHANNEL in channels


@pytest.mark.postgres
class TestHandler:
    def test_it_is_registered_and_woken_by_its_channel(self) -> None:
        assert handler in REGISTRY
        assert handler.channels == (tp_cost_fill.CHANNEL,)
        assert handler.interval is None and handler.run_at_local is None

    def test_it_fills_null_rows_of_the_item_and_leaves_set_ones_alone(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500)
            _venta(
                s,
                2,
                500,
                costo_tp_origen=Decimal("11"),
                costo_tp_moneda="ARS",
                costo_tp_unitario_ars=Decimal("11"),
                costo_tp_fuente="lista8_ingesta",
                costo_tp_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
            )
            _venta(s, 3, 777)  # another item, not queued: untouched
            _hist(s, 500, 80, date(2026, 9, 1))
            _hist(s, 777, 80, date(2026, 9, 1))
            s.commit()
        with pg_tp_engine.begin() as conn:
            conn.execute(text("DELETE FROM tp_cost_fill_queue WHERE item_id = 777"))

        result = handler.run(_ctx())

        assert result.success
        assert _tp(pg_tp_engine, 1) == (Decimal("80.0000"), resolver.FUENTE_TP_HISTORIA)
        assert _tp(pg_tp_engine, 2) == (Decimal("11.0000"), "lista8_ingesta")
        assert _tp(pg_tp_engine, 3) == (None, None)
        assert _queued(pg_tp_engine) == []
        assert result.detail["items"] == 1
        assert result.detail["written"] == 1

    def test_a_list8_price_loaded_later_replaces_the_gbp_list_fallback(self, pg_tp_engine: Engine) -> None:
        """'lista_gbp' is the one TP cost the worker rewrites: list 8 wins."""
        with _session(pg_tp_engine) as s:
            _venta(
                s,
                5,
                500,
                costo_tp_origen=Decimal("90"),
                costo_tp_moneda="ARS",
                costo_tp_unitario_ars=Decimal("90"),
                costo_tp_fuente=resolver.FUENTE_TP_LISTA_GBP,
                costo_tp_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
            )
            _hist(s, 500, 80, date(2026, 9, 1))
            s.commit()

        result = handler.run(_ctx())

        assert _tp(pg_tp_engine, 5) == (Decimal("80.0000"), resolver.FUENTE_TP_HISTORIA)
        assert result.detail["written"] == 1

    def test_a_later_first_price_fills_with_the_approximate_fuente(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 4, 500, when=date(2026, 9, 1))
            _hist(s, 500, 80, date(2026, 10, 15))
            s.commit()

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 4) == (Decimal("80.0000"), resolver.FUENTE_TP_PRIMER_PRECIO)

    def test_a_combo_containing_the_queued_component_is_filled(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 5, 900)
            s.add(ComboComponente(combo_item_id=900, componente_item_id=901, cantidad=2))
            s.add(ComboComponente(combo_item_id=900, componente_item_id=902, cantidad=1))
            _hist(s, 902, 5, date(2026, 9, 1))
            s.commit()
        _clear_queue(pg_tp_engine)
        with _session(pg_tp_engine) as s:
            _hist(s, 901, 30, date(2026, 9, 1))  # the missing component arrives
            s.commit()

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 5) == (Decimal("65.0000"), resolver.FUENTE_TP_HISTORIA_COMBO)

    def test_an_item_still_without_a_price_is_dequeued_and_stays_null(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 6, 500)
            _hist(s, 500, 0, date(2026, 9, 1))
            s.commit()

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 6) == (None, None)
        assert _queued(pg_tp_engine) == []

    def test_it_drains_the_queue_in_batches(self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(tp_cost_fill, "BATCH_ITEMS", 1)
        with _session(pg_tp_engine) as s:
            for order_id, item in ((7, 500), (8, 501), (9, 502)):
                _venta(s, order_id, item)
                _hist(s, item, 80, date(2026, 9, 1))
            s.commit()

        result = handler.run(_ctx())

        assert result.detail["batches"] == 3
        assert result.detail["items"] == 3
        assert [_tp(pg_tp_engine, o)[0] for o in (7, 8, 9)] == [Decimal("80.0000")] * 3

    def test_an_empty_queue_costs_one_query(self, pg_tp_engine: Engine) -> None:
        statements: List[str] = []

        def _record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
            statements.append(statement)

        event.listen(pg_tp_engine, "before_cursor_execute", _record)
        try:
            result = handler.run(_ctx())
        finally:
            event.remove(pg_tp_engine, "before_cursor_execute", _record)

        assert result.success
        assert result.detail == {"items": 0, "batches": 0, "written": 0, "failed": 0, "combo_failed": 0}
        queries = [s for s in statements if "tp_cost_fill_queue" in s]
        assert len(queries) == 1
        assert not [s for s in statements if "ml_order_item_costos" in s]


def test_the_migration_carries_the_live_definition() -> None:
    """The migration is a frozen copy of `tp_cost_fill.UPGRADE_SQL`/`DOWNGRADE_SQL`."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "20261029_tp_cost_fill_queue.py"
    spec = importlib.util.spec_from_file_location("tp_cost_fill_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module._UPGRADE == tp_cost_fill.UPGRADE_SQL
    assert module._DOWNGRADE == tp_cost_fill.DOWNGRADE_SQL
    assert module.down_revision == "20261029_ml_ads_campaigns"


@pytest.mark.postgres
class TestFixture:
    def test_installing_again_over_an_installed_schema_is_a_no_op(self, pg_tp_engine: Engine) -> None:
        assert _install_queue(pg_tp_engine) is False
        assert _triggers(pg_tp_engine) == 4


def _poison(monkeypatch: pytest.MonkeyPatch, bad_item: int, *, after_writing: bool = False) -> None:
    """Makes the fill raise for `bad_item`'s rows -- after writing them when
    `after_writing`, to prove the write is rolled back."""
    original = tp_cost_fill.resolver_y_escribir

    def _maybe_raise(
        db: Session, rows: Sequence[Any], datos: Any, dry_run: bool, result: resolver.BackfillTpResult
    ) -> None:
        if any(row.producto_item_id == bad_item for row in rows):
            if after_writing:
                original(db, rows, datos, dry_run, result)
            raise RuntimeError(f"boom {bad_item}")
        return original(db, rows, datos, dry_run, result)

    monkeypatch.setattr(tp_cost_fill, "resolver_y_escribir", _maybe_raise)


@pytest.mark.postgres
class TestPoisonedItems:
    def _seed(self, engine: Engine, items: Sequence[int]) -> None:
        with _session(engine) as s:
            for order_id, item in enumerate(items, start=100):
                _venta(s, order_id, item)
                _hist(s, item, 80, date(2026, 9, 1))
            s.commit()

    def test_a_failing_item_is_charged_and_the_others_in_its_batch_are_filled(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._seed(pg_tp_engine, [500, 501, 502])
        _poison(monkeypatch, 501)

        result = handler.run(_ctx())

        assert result.success
        assert _tp(pg_tp_engine, 100)[0] == Decimal("80.0000")
        assert _tp(pg_tp_engine, 102)[0] == Decimal("80.0000")
        assert _tp(pg_tp_engine, 101) == (None, None)
        attempts, last_error = _queue_row(pg_tp_engine, 501)
        assert attempts == 1 and "boom 501" in last_error
        assert _queued(pg_tp_engine) == [501]
        assert result.detail["failed"] == 1

    def test_a_failure_after_writing_rolls_the_item_back(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._seed(pg_tp_engine, [500])
        _poison(monkeypatch, 500, after_writing=True)

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 100) == (None, None)
        assert _queue_row(pg_tp_engine, 500)[0] == 1

    def test_an_item_failing_on_every_run_is_parked_and_never_starves_new_ones(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._seed(pg_tp_engine, [500])
        _poison(monkeypatch, 500)
        monkeypatch.setattr(tp_cost_fill, "BATCH_ITEMS", 1)

        for run in range(tp_cost_fill.MAX_ATTEMPTS + 2):
            with _session(pg_tp_engine) as s:  # a new item arrives every run
                _venta(s, 200 + run, 600 + run)
                _hist(s, 600 + run, 80, date(2026, 9, 1))
                s.commit()
            handler.run(_ctx())
            assert _tp(pg_tp_engine, 200 + run)[0] == Decimal("80.0000")

        assert _queue_row(pg_tp_engine, 500)[0] == tp_cost_fill.MAX_ATTEMPTS
        assert _queued(pg_tp_engine) == [500]

    def test_a_parked_item_is_not_claimed_and_costs_one_query(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._seed(pg_tp_engine, [500])
        with pg_tp_engine.begin() as conn:
            conn.execute(text("UPDATE tp_cost_fill_queue SET attempts = :n"), {"n": tp_cost_fill.MAX_ATTEMPTS})
        statements: List[str] = []

        def _record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
            statements.append(statement)

        event.listen(pg_tp_engine, "before_cursor_execute", _record)
        try:
            result = handler.run(_ctx())
        finally:
            event.remove(pg_tp_engine, "before_cursor_execute", _record)

        assert result.detail["items"] == 0
        assert len([s for s in statements if "tp_cost_fill_queue" in s]) == 1
        assert _tp(pg_tp_engine, 100) == (None, None)

    def test_a_new_list8_change_unparks_the_item(self, pg_tp_engine: Engine) -> None:
        self._seed(pg_tp_engine, [500])
        with pg_tp_engine.begin() as conn:
            conn.execute(
                text("UPDATE tp_cost_fill_queue SET attempts = :n, last_error = 'x'"),
                {"n": tp_cost_fill.MAX_ATTEMPTS},
            )
        with _session(pg_tp_engine) as s:
            _hist(s, 500, 90, date(2026, 9, 2))
            s.commit()

        assert _queue_row(pg_tp_engine, 500) == (0, None)

    def test_an_error_outside_any_item_rolls_the_whole_batch_back(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._seed(pg_tp_engine, [500])

        def _boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("combo lookup failed")

        monkeypatch.setattr(tp_cost_fill, "_combos_de", _boom)

        with pytest.raises(RuntimeError):
            handler.run(_ctx())

        assert _queue_row(pg_tp_engine, 500) == (0, None)
        assert _tp(pg_tp_engine, 100) == (None, None)


@pytest.mark.postgres
class TestBrokenCombo:
    def test_a_broken_combo_never_charges_or_undoes_its_component(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 300, 901)  # the component's own sale
            _venta(s, 301, 900)  # a sale of the combo that contains it
            s.add(ComboComponente(combo_item_id=900, componente_item_id=901, cantidad=1))
            _hist(s, 901, 30, date(2026, 9, 1))
            s.commit()
        _poison(monkeypatch, 900, after_writing=True)

        result = handler.run(_ctx())

        assert _tp(pg_tp_engine, 300) == (Decimal("30.0000"), resolver.FUENTE_TP_HISTORIA)
        assert _tp(pg_tp_engine, 301) == (None, None)
        assert _queue_row(pg_tp_engine, 901) is None
        assert result.detail["failed"] == 0
        assert result.detail["combo_failed"] == 1


@pytest.mark.postgres
class TestRowsResolvedOnce:
    def test_an_item_that_is_also_a_combo_of_another_queued_item_is_examined_once(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 400, 900)  # a sale of the combo
            _venta(s, 401, 901)  # a sale of its component
            s.add(ComboComponente(combo_item_id=900, componente_item_id=901, cantidad=1))
            _hist(s, 900, 50, date(2026, 9, 1))  # queues the combo itself
            _hist(s, 901, 30, date(2026, 9, 1))  # queues the component
            s.commit()
        assert _queued(pg_tp_engine) == [900, 901]

        with _session(pg_tp_engine) as s:
            batch = tp_cost_fill.fill_batch(s, limit=10)
            s.commit()

        assert batch.items == 2
        assert batch.result.examined == 2
        assert _tp(pg_tp_engine, 400)[0] == Decimal("50.0000")
        assert _tp(pg_tp_engine, 401)[0] == Decimal("30.0000")


def test_the_worker_never_imports_a_script_module() -> None:
    """Importing a script runs its `load_dotenv`: the worker must reach the
    resolver through the service module only."""
    import subprocess
    import sys

    code = (
        "import sys, app.workers.handlers.tp_cost_fill; "
        "print(sorted(m for m in sys.modules if m.startswith('app.scripts')))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)

    assert out.stdout.strip().splitlines()[-1] == "[]"


@pytest.mark.postgres
class TestClaimedItemsFirst:
    def test_a_failing_combo_that_is_itself_queued_is_charged_not_dropped(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 500, 500)  # the component's own sale
            _venta(s, 501, 900)  # a sale of the combo, which is queued too
            s.add(ComboComponente(combo_item_id=900, componente_item_id=500, cantidad=1))
            _hist(s, 500, 30, date(2026, 9, 1))
            _hist(s, 900, 50, date(2026, 9, 1))
            s.commit()
        assert _queued(pg_tp_engine) == [500, 900]
        _poison(monkeypatch, 900)

        result = handler.run(_ctx())

        assert _tp(pg_tp_engine, 500)[0] == Decimal("30.0000")
        assert _tp(pg_tp_engine, 501) == (None, None)
        attempts, last_error = _queue_row(pg_tp_engine, 900)
        assert attempts == 1 and "boom 900" in last_error
        assert _queued(pg_tp_engine) == [900]
        assert result.detail["failed"] == 1


def _count_statements(engine: Engine, run: Callable[[], Any]) -> List[str]:
    statements: List[str] = []

    def _record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _record)
    try:
        run()
    finally:
        event.remove(engine, "before_cursor_execute", _record)
    return statements


@pytest.mark.postgres
class TestBoundedReads:
    def _batch(self, engine: Engine, first_item: int, n: int) -> List[str]:
        with _session(engine) as s:
            for i in range(n):
                item = first_item + i
                _venta(s, item, item)
                _hist(s, item, 80, date(2026, 9, 1))
            s.commit()
        return _count_statements(engine, lambda: handler.run(_ctx()))

    def test_a_batch_reads_the_same_number_of_times_whatever_its_size(self, pg_tp_engine: Engine) -> None:
        small = self._batch(pg_tp_engine, 1000, 2)
        large = self._batch(pg_tp_engine, 2000, 6)

        def reads(statements: List[str]) -> int:
            return len([s for s in statements if s.lstrip().upper().startswith("SELECT")])

        def cost_updates(statements: List[str]) -> int:
            return len([s for s in statements if s.lstrip().upper().startswith("UPDATE ML_ORDER_ITEM_COSTOS")])

        assert reads(small) == reads(large)
        assert cost_updates(small) == 2
        assert cost_updates(large) == 6


@pytest.mark.postgres
class TestBomNotSynced:
    """An empty `combo_componentes` is "not synced yet", not "no combos": the
    resolver would freeze a combo at its own approximate first price instead
    of its component sum, and a TP cost is never rewritten. The fill writes
    nothing and leaves the queue as it was, uncharged, for the next wake."""

    def test_an_empty_bom_writes_nothing_and_keeps_the_item_queued(self, pg_tp_engine: Engine) -> None:
        with pg_tp_engine.begin() as conn:
            conn.execute(text("DELETE FROM combo_componentes"))
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500)
            _hist(s, 500, 80, date(2026, 10, 15))  # a later first price: the approximate path
            s.commit()

        result = handler.run(_ctx())

        assert _tp(pg_tp_engine, 1) == (None, None)
        assert _queued(pg_tp_engine) == [500]
        assert tuple(_queue_row(pg_tp_engine, 500)) == (0, None)
        assert result.detail["written"] == 0

        # Once the sync fills the table, the next run fills the item.
        with _session(pg_tp_engine) as s:
            s.add(ComboComponente(combo_item_id=_COMBO_AJENO, componente_item_id=_COMBO_AJENO + 1, cantidad=1))
            s.commit()
        handler.run(_ctx())
        assert _tp(pg_tp_engine, 1) == (Decimal("80.0000"), resolver.FUENTE_TP_PRIMER_PRECIO)
        assert _queued(pg_tp_engine) == []

    def test_a_bom_wiped_between_the_reads_is_the_same_uncharged_skip(
        self, pg_tp_engine: Engine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The reverse lookup saw rows, then `leer_datos` finds the table empty
        (wiped in between): still a skip, never an error charged to the item."""

        def _vaciada(db, rows):
            raise CombosNoSincronizados()

        monkeypatch.setattr(tp_cost_fill, "leer_datos", _vaciada)
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500)
            _hist(s, 500, 80, date(2026, 9, 1))
            s.commit()

        result = handler.run(_ctx())

        assert _tp(pg_tp_engine, 1) == (None, None)
        assert _queued(pg_tp_engine) == [500]
        assert tuple(_queue_row(pg_tp_engine, 500)) == (0, None)
        assert result.success and result.detail["failed"] == 0


_ZONA = ZoneInfo("America/Argentina/Buenos_Aires")
_PRIMERA = datetime(2026, 11, 30, 13, 55, 18)  # GBP local time, as the ERP stores it
_VIEJA = date(2026, 11, 1)


@pytest.mark.postgres
class TestFirstPriceCorrected:
    """A first price is taken only once it is 24 hours old, as corrected in that
    time, and a cost taken from a price replaced in those hours is rewritten."""

    @pytest.fixture(autouse=True)
    def _reloj(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self._son(_PRIMERA + timedelta(days=30))

    def _son(self, ahora: datetime) -> None:
        self._monkeypatch.setattr(resolver, "ahora_local", lambda: ahora, raising=False)

    @staticmethod
    def _precio(session: Session, item_id: int, price: float, cuando: datetime) -> None:
        session.add(
            ItemCostListHistory(
                iclh_id=next(_ids), comp_id=1, coslis_id=8, item_id=item_id, iclh_price=price, curr_id=1, iclh_cd=cuando
            )
        )

    @staticmethod
    def _actual(session: Session, item_id: int, price: float, cuando: datetime) -> None:
        session.add(
            ItemCostList(comp_id=1, coslis_id=8, item_id=item_id, coslis_price=price, curr_id=1, coslis_cd=cuando)
        )

    @staticmethod
    def _congelado(precio: float, fuente: str = resolver.FUENTE_TP_PRIMER_PRECIO) -> dict:
        return dict(
            costo_tp_origen=precio,
            costo_tp_moneda="ARS",
            costo_tp_unitario_ars=precio,
            costo_tp_fuente=fuente,
            costo_tp_at=datetime(2026, 11, 30, 16, 55, 40, tzinfo=timezone.utc),
        )

    def _espera(self, engine: Engine, item_id: int) -> datetime:
        with engine.connect() as conn:
            return conn.execute(
                text("SELECT enqueued_at FROM tp_cost_fill_queue WHERE item_id = :i"), {"i": item_id}
            ).scalar_one()

    def test_a_first_price_just_loaded_waits_a_day_in_the_queue(self, pg_tp_engine: Engine) -> None:
        cargado = datetime.now(_ZONA).replace(microsecond=0, tzinfo=None) - timedelta(minutes=1)
        self._son(cargado + timedelta(minutes=1))
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500, when=_VIEJA)
            _venta(s, 2, 501, when=_VIEJA)
            self._precio(s, 500, 5890, cargado)
            self._precio(s, 501, 80, _PRIMERA)
            s.commit()

        result = handler.run(_ctx())

        assert _tp(pg_tp_engine, 1) == (None, None)
        assert _tp(pg_tp_engine, 2)[0] == Decimal("80.0000")
        assert _queued(pg_tp_engine) == [500]
        assert tuple(_queue_row(pg_tp_engine, 500)) == (0, None)
        espera = self._espera(pg_tp_engine, 500)
        assert espera == (cargado + timedelta(days=1)).replace(tzinfo=_ZONA)
        assert result.success and result.detail["failed"] == 0
        # Not claimed again while it waits, then filled by an ordinary run.
        assert handler.run(_ctx()).detail["items"] == 0
        self._son(cargado + timedelta(days=1, minutes=1))
        with pg_tp_engine.begin() as conn:
            conn.execute(text("UPDATE tp_cost_fill_queue SET enqueued_at = now() - interval '1 minute'"))
        handler.run(_ctx())
        assert _tp(pg_tp_engine, 1) == (Decimal("5890.0000"), resolver.FUENTE_TP_PRIMER_PRECIO)
        assert _queued(pg_tp_engine) == []

    def test_it_waits_even_with_no_sale_to_fill_and_then_corrects_an_old_cost(self, pg_tp_engine: Engine) -> None:
        cargado = datetime.now(_ZONA).replace(microsecond=0, tzinfo=None) - timedelta(minutes=5)
        self._son(cargado + timedelta(minutes=5))
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500, when=_VIEJA, **self._congelado(5890))
            self._precio(s, 500, 5890, cargado)
            self._precio(s, 500, 58.9, cargado + timedelta(minutes=4))
            self._precio(s, 501, 80, cargado)
            s.commit()

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 1)[0] == Decimal("5890.0000")
        assert _queued(pg_tp_engine) == [500, 501]
        assert self._espera(pg_tp_engine, 501) == (cargado + timedelta(days=1)).replace(tzinfo=_ZONA)
        self._son(cargado + timedelta(days=1, minutes=1))
        with pg_tp_engine.begin() as conn:
            conn.execute(text("UPDATE tp_cost_fill_queue SET enqueued_at = now() - interval '1 minute'"))
        handler.run(_ctx())
        assert _tp(pg_tp_engine, 1)[0] == Decimal("58.9000")
        assert _queued(pg_tp_engine) == []

    def test_a_combo_waits_for_the_first_price_of_its_component(self, pg_tp_engine: Engine) -> None:
        cargado = datetime.now(_ZONA).replace(microsecond=0, tzinfo=None) - timedelta(minutes=1)
        self._son(cargado + timedelta(minutes=1))
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 900, when=_VIEJA)
            s.add(ComboComponente(combo_item_id=900, componente_item_id=901, cantidad=2))
            self._precio(s, 901, 589, cargado)
            s.commit()

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 1) == (None, None)
        assert _queued(pg_tp_engine) == [901]
        assert self._espera(pg_tp_engine, 901) == (cargado + timedelta(days=1)).replace(tzinfo=_ZONA)

    def test_the_first_price_is_the_one_left_after_its_first_day(self, pg_tp_engine: Engine) -> None:
        self._son(_PRIMERA + timedelta(hours=25))
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500, when=_VIEJA)
            _venta(s, 2, 501, when=_VIEJA)
            self._precio(s, 500, 5890, _PRIMERA)
            self._precio(s, 500, 58.9, _PRIMERA + timedelta(minutes=4))
            self._precio(s, 500, 61, _PRIMERA + timedelta(hours=24, minutes=30))  # an ordinary change
            # GBP corrected this one without leaving a history row (read when it settles).
            self._precio(s, 501, 589, _PRIMERA)
            self._actual(s, 501, 58.9, _PRIMERA + timedelta(minutes=4))
            s.commit()

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 1) == (Decimal("58.9000"), resolver.FUENTE_TP_PRIMER_PRECIO)
        assert _tp(pg_tp_engine, 2) == (Decimal("58.9000"), resolver.FUENTE_TP_PRIMER_PRECIO)

    @pytest.mark.parametrize("pasaron", [timedelta(hours=30), timedelta(days=42)])
    def test_a_change_that_keeps_the_date_of_the_current_price_is_not_a_correction(
        self, pg_tp_engine: Engine, pasaron: timedelta
    ) -> None:
        """GBP keeps the date the current row was CREATED when its price changes,
        and that list is synced before the change's own history row."""
        self._son(_PRIMERA + pasaron)
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500, when=_VIEJA, **self._congelado(58.9))
            self._precio(s, 500, 58.9, _PRIMERA)
            self._actual(s, 500, 64, _PRIMERA + timedelta(minutes=4))
            if pasaron > timedelta(days=2):
                _venta(s, 2, 500, when=_VIEJA)
            s.commit()

        handler.run(_ctx())

        assert _tp(pg_tp_engine, 1)[0] == Decimal("58.9000")
        if pasaron > timedelta(days=2):
            assert _tp(pg_tp_engine, 2)[0] == Decimal("58.9000")
        with _session(pg_tp_engine) as s:
            self._precio(s, 500, 64, _PRIMERA + pasaron)
            s.commit()
        handler.run(_ctx())
        assert _tp(pg_tp_engine, 1)[0] == Decimal("58.9000")

    def test_a_correction_rewrites_the_costs_taken_from_the_wrong_price(self, pg_tp_engine: Engine) -> None:
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500, when=_VIEJA, **self._congelado(5890))
            _venta(s, 2, 900, when=_VIEJA, **self._congelado(11785, resolver.FUENTE_TP_PRIMER_PRECIO_COMBO))
            s.add(ComboComponente(combo_item_id=900, componente_item_id=500, cantidad=2))
            s.add(ComboComponente(combo_item_id=900, componente_item_id=502, cantidad=1))
            self._precio(s, 502, 5, datetime(2026, 9, 1))
            self._precio(s, 500, 5890, _PRIMERA)
            self._precio(s, 500, 58.9, _PRIMERA + timedelta(minutes=4))
            s.commit()

        result = handler.run(_ctx())

        assert _tp(pg_tp_engine, 1) == (Decimal("58.9000"), resolver.FUENTE_TP_PRIMER_PRECIO)
        assert _tp(pg_tp_engine, 2) == (Decimal("122.8000"), resolver.FUENTE_TP_PRIMER_PRECIO_COMBO)
        assert result.detail["written"] == 2
        with pg_tp_engine.connect() as conn:
            respaldo = conn.execute(
                text(
                    "SELECT order_id, (fila->>'costo_tp_unitario_ars')::numeric FROM ml_order_item_costos_backups"
                    " ORDER BY order_id"
                )
            ).all()
        assert [tuple(r) for r in respaldo] == [(1, Decimal("5890")), (2, Decimal("11785"))]

    def test_a_later_change_never_rewrites_an_old_sale(self, pg_tp_engine: Engine) -> None:
        """Neither the day after, nor when that change overwrites the current
        price that was the only trace of an earlier correction, nor a cost the
        replaced price does not explain or one that is not a first price."""
        with _session(pg_tp_engine) as s:
            _venta(s, 1, 500, when=_VIEJA, **self._congelado(80))
            _venta(s, 2, 501, when=_VIEJA, **self._congelado(58.9))
            _venta(s, 3, 502, when=_VIEJA, **self._congelado(77))
            _venta(s, 4, 502, when=_VIEJA, **self._congelado(5890, "lista8_ingesta"))
            self._precio(s, 500, 80, _PRIMERA)
            self._precio(s, 500, 95, _PRIMERA + timedelta(hours=25))
            self._actual(s, 500, 95, _PRIMERA + timedelta(hours=25))
            self._precio(s, 501, 589, _PRIMERA)
            self._precio(s, 501, 64, _PRIMERA + timedelta(days=9))
            self._actual(s, 501, 64, _PRIMERA + timedelta(days=9))
            self._precio(s, 502, 5890, _PRIMERA)
            self._precio(s, 502, 58.9, _PRIMERA + timedelta(minutes=4))
            s.commit()

        result = handler.run(_ctx())

        costos = [_tp(pg_tp_engine, n)[0] for n in (1, 2, 3, 4)]
        assert costos == [Decimal("80"), Decimal("58.9"), Decimal("77"), Decimal("5890")]
        assert result.detail["written"] == 0
        assert _queued(pg_tp_engine) == []
