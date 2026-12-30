"""
Shared test fixtures for the Pricing App backend.

Provides:
- In-memory SQLite database with all tables created.
- FastAPI TestClient wired to the test DB.
- Helper fixtures to create users and obtain auth tokens.

Usage:
    def test_something(client, auth_headers):
        response = client.get("/api/auth/me", headers=auth_headers)
        assert response.status_code == 200
"""

import os
import re
from contextlib import contextmanager

# Must be set before `from app.main import app` below, since app.core.rate_limit
# reads RATE_LIMIT_STORAGE_URI at import time (design §9). Tests never hit a
# real Redis; in-memory storage keeps limiter tests deterministic and isolated.
os.environ.setdefault("RATE_LIMIT_STORAGE_URI", "memory://")
from datetime import date
from typing import Optional

import bcrypt
import fakeredis
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import (
    CheckConstraint,
    Column,
    MetaData,
    Table,
    UniqueConstraint,
    create_engine,
    event,
    BigInteger,
    Integer,
    JSON,
    String,
)
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY, JSONB, UUID as PG_UUID
from pgvector.sqlalchemy import Vector

from tests import pg_worker_db

# bcrypt's default cost (12) takes ~200 ms per hash, and the user fixtures plus ~120 direct
# get_password_hash() calls hash on every test: most of the suite's setup time. Cost 4 takes ~1 ms.
# Tests only: app.core.security calls bcrypt.gensalt() at hash time, so production keeps cost 12,
# and verify_password reads the cost from each stored hash.
_bcrypt_gensalt = bcrypt.gensalt


def _cheap_gensalt(rounds: int = 4, prefix: bytes = b"2b") -> bytes:
    return _bcrypt_gensalt(rounds, prefix)


bcrypt.gensalt = _cheap_gensalt

from app.core.database import Base, get_async_db, get_db
from app.core.security import get_password_hash, create_access_token, create_refresh_token
from tests.ingresos_fijos import ingresos_fijos  # noqa: F401,E402  (D3d arrivals reader stand-in, any test may ask for it)
from app.core import token_revocation
from app.main import app
from app.models.rma_caso import RmaCaso
from app.models.rma_caso_historial import RmaCasoHistorial
from app.models.rma_caso_item import RmaCasoItem
from app.models.rma_seguimiento_opcion import RmaSeguimientoOpcion
from app.models.usuario import Usuario, RolUsuario, AuthProvider
from app.models.rol import Rol
from app.models.ml_bot_answer_history import MlBotAnswerHistory  # noqa: F401 — registers table for create_all
from app.models.precio_gremio_override import PrecioGremioOverride  # noqa: F401 — registers table for create_all
from app.models.ml_orders_ops import (  # noqa: F401 — registers tables for create_all
    MlOperationLink,
    MlOrderItemOps,
    MlOrdersOps,
    MlOpsDivergence,
    MlOpsSyncCursor,
    MlShipmentOps,
)
from app.models.ml_billing import (  # noqa: F401 — registers tables for create_all
    MlBillingCharge,
    MlBillingChargeOrder,
    MlBillingPeriodStat,
)
from app.models.ml_order_item_costo import MlOrderItemCosto  # noqa: F401 — registers table for create_all
from app.models.ml_order_metrics import MlOrderMetrics, MlOrderMetricsDirty  # noqa: F401 — registers tables for create_all
from app.models.ml_group_metrics import MlGroupMetrics  # noqa: F401 — registers table for create_all
from app.models.worker_job_state import WorkerJobState  # noqa: F401 — registers table for create_all
from app.models.pedido_factura_documento import PedidoFacturaDocumento  # noqa: F401 — registers table for create_all
from app.models.pedido_compra_oc import PedidoCompraOc  # noqa: F401 — registers table for create_all
from app.models.pedido_compra_factura import PedidoCompraFactura  # noqa: F401 — registers table for create_all
from app.models.item_transaction import ItemTransaction  # noqa: F401 — registers table for create_all
from app.models.ml_venta_impuesto_tratamiento import ImpuestoTratamientoVenta  # noqa: F401 — registers table for create_all

# ---------------------------------------------------------------------------
# Token revocation test seam
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fake_revocation_redis():
    """Back the token denylist with an in-memory fakeredis for every test.

    Raw redis-py can't use memory:// (that's a limits-lib scheme used by the
    rate limiter), so we inject a FakeRedis instead. Fresh instance per test
    => no cross-test leakage of revoked jtis. Reset to None afterwards so
    nothing holds a stale client.
    """
    fake = fakeredis.FakeStrictRedis()
    token_revocation._set_client_for_tests(fake)
    yield fake
    token_revocation._set_client_for_tests(None)


@pytest.fixture(autouse=True)
def _no_status_reader_enqueue(monkeypatch):
    """Pin the publication status reader's queue write to a no-op for every test.

    `fetch_publication_status_by_mla` queues each MLA without an `ml_items` row for a direct fetch, through
    `queue.enqueue` on its OWN `get_background_db()` session: the app's real database, never the test one.
    Every reader of the status (promotions tree, banner, product modal) would otherwise write there. Tests of
    the queueing itself re-patch `_enqueue` locally."""
    from app.services import ml_publication_status_service

    monkeypatch.setattr(ml_publication_status_service, "_enqueue", lambda entries, session=None: len(entries))


@pytest.fixture(scope="session", autouse=True)
def _own_write_turns():
    """The turn to write a table belongs to the whole machine, and CI runs the tests in four processes at once: any
    test that runs the orders sync or the export would wait for another process's. Each process gets its own."""
    from app.scripts import _single_run

    real = _single_run._turn_address
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_single_run, "_turn_address", lambda table: f"{real(table)}-{os.getpid()}")
        yield


@pytest.fixture(autouse=True)
def _no_pxq_shipping_proxy(monkeypatch):
    """Pin the PxQ shipping auto-fetch to the proxy-absent contract for every
    test.

    Slice B wired `refresh_tier_shipping` into the markup read path, and any
    `MlPxqTier` built straight through the ORM has `costo_envio_fetched_at`
    NULL -- which triggers one REAL outbound call to the ml-webhook proxy per
    tier. Today that host answers 404 and the client collapses it to `None`,
    so everything "passes" while silently depending on the network. Pin the
    singleton's method to `None` (identical to today's production reality)
    instead; tests that exercise the fetch itself re-patch it locally.
    """
    from unittest.mock import AsyncMock

    from app.services import pxq_markup_service

    monkeypatch.setattr(
        pxq_markup_service.ml_webhook_client,
        "get_pxq_seller_shipping_cost",
        AsyncMock(return_value=None),
    )


# ---------------------------------------------------------------------------
# Database fixtures
# ---------------------------------------------------------------------------

TEST_DB_URL = "sqlite://"  # in-memory

# Map PostgreSQL-specific types to SQLite-compatible equivalents
_PG_TYPE_MAP = {
    JSONB: lambda: JSON(),
    PG_UUID: lambda: String(36),
    # pgvector's `Vector(dim)` compiles to a Postgres-only `VECTOR(n)` column
    # type with no SQLite equivalent; remap to JSON so the test DB can build
    # the table and round-trip a plain list[float] (ml-bot-dynamic-fewshot).
    # `none_as_null=True` is required so a Python `None` binds as real SQL
    # NULL (and trips a NOT NULL constraint) instead of JSON's default
    # behavior of storing the JSON "null" literal, which would silently
    # satisfy a NOT NULL column.
    Vector: lambda: JSON(none_as_null=True),
    # `ARRAY(BigInteger)` (`ml_group_metrics.member_order_ids`, ventas-ml
    # PR20) has no SQLite equivalent -- remap to JSON, same pattern as
    # JSONB/UUID/Vector above. A Python `list[int]` round-trips fine through
    # JSON for the SQLite test suite's purposes (equality on the list, not
    # on Postgres array operators).
    PG_ARRAY: lambda: JSON(),
}

# Snapshot of the real PostgreSQL column types, captured at import time —
# i.e. before any fixture (including the SQLite `engine` fixture below) has
# a chance to mutate `Base.metadata` in place via `_patch_pg_types_for_sqlite`.
# `Column` objects override `__eq__` to build SQL expressions, not booleans,
# but dict/set membership still works correctly here: CPython's dict lookup
# short-circuits on `is` (identity) before ever calling `__eq__`, and every
# key here is the exact same Column object being looked up later.
#
# Postgres-only session fixtures (`pg_tickets_engine`, ...) call
# `_restore_pristine_pg_types()` on their own tables right before building
# DDL, so the DDL they create always matches production — regardless of
# whether the SQLite fixture already patched the same shared Column objects
# earlier in this test session. Without this, a full-suite run and an
# isolated single-file run of the same `@pytest.mark.postgres` test can see
# two different column types (e.g. JSONB vs plain JSON) depending on
# fixture execution order — a real bug caught in tickets-ai-triage PR 2b's
# `valor_propuesto` JSONB round-trip test.
_PRISTINE_PG_COLUMN_TYPES = {
    column: column.type
    for table in Base.metadata.tables.values()
    for column in table.columns
    if isinstance(column.type, tuple(_PG_TYPE_MAP.keys()))
    # `_patch_pg_types_for_sqlite()` ALSO downgrades every BigInteger PK
    # column to `Integer` (below), separately from the `_PG_TYPE_MAP`
    # remaps above -- snapshot those too, or `_restore_pristine_pg_types()`
    # can never undo that downgrade once it has happened. Without this, a
    # Postgres-only fixture built AFTER anything called
    # `_patch_pg_types_for_sqlite()` earlier in the session (e.g. the
    # SQLite `engine` fixture, or another Postgres fixture's own
    # "leave it patched for SQLite" step) emits `SERIAL` instead of
    # `BIGSERIAL` for e.g. `ml_orders_ops.order_id`, and a real ML order id
    # above 2**31-1 overflows with `NumericValueOutOfRange` --
    # order-dependent across test files.
    or (column.primary_key and isinstance(column.type, BigInteger))
}


def _restore_pristine_pg_types(tables) -> None:
    """Force real PostgreSQL types back onto `tables`' columns before a
    Postgres-only fixture builds DDL from them, undoing
    `_patch_pg_types_for_sqlite()` for just those columns."""
    for table in tables:
        for column in table.columns:
            if column in _PRISTINE_PG_COLUMN_TYPES:
                column.type = _PRISTINE_PG_COLUMN_TYPES[column]


def _patch_pg_types_for_sqlite() -> None:
    """Replace PostgreSQL-only column types with SQLite equivalents in metadata.

    Also downgrades `BigInteger` PK columns to `Integer` so that SQLite's
    AUTOINCREMENT behaviour kicks in — SQLite only autoincrements INTEGER PKs,
    so tables whose IDs are declared as BigInteger (e.g. imputaciones,
    cc_proveedor_movimientos) fail with `NOT NULL constraint failed: <tbl>.id`
    at INSERT time. This mirrors the existing JSONB/UUID remapping pattern.
    """
    for table in Base.metadata.tables.values():
        for column in table.columns:
            for pg_type, factory in _PG_TYPE_MAP.items():
                if isinstance(column.type, pg_type):
                    # A JSONB column that stores None as SQL NULL (`none_as_null`) keeps doing so here, or
                    # `IS NULL` would miss the JSON "null" literal SQLite stored instead.
                    none_as_null = getattr(column.type, "none_as_null", False)
                    column.type = JSON(none_as_null=True) if none_as_null else factory()
                    break
            # BigInteger PKs → Integer under SQLite so autoincrement works.
            if column.primary_key and isinstance(column.type, BigInteger):
                column.type = Integer()


@pytest.fixture(scope="session")
def engine():
    """Create a single in-memory engine for the whole test session."""
    eng = create_engine(
        TEST_DB_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    # Enable FK support for SQLite
    @event.listens_for(eng, "connect")
    def _set_sqlite_pragma(dbapi_conn, connection_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
        # Postgres' `'deleted' = ANY(ml_items.sub_status)` (`filters.deleted`) over the JSON text of the column. Only for
        # 'deleted': any other value compared through it reads as absent
        dbapi_conn.create_function("ANY", 1, lambda array: "deleted" if "deleted" in (array or "") else None)

    _patch_pg_types_for_sqlite()
    Base.metadata.create_all(bind=eng)
    yield eng
    Base.metadata.drop_all(bind=eng)


@pytest.fixture()
def db(engine):
    """Provide a transactional database session that rolls back after each test.

    Wraps every test in a SAVEPOINT (the standard SQLAlchemy "join a Session
    into an external transaction" recipe) and auto-restarts a fresh SAVEPOINT
    after each `session.commit()`/`session.rollback()`. Without this, a plain
    `db.rollback()` called by application code under test (e.g. an
    IntegrityError handler) cascades past any SAVEPOINT to the true root of
    the connection's transaction, silently wiping out ALL prior test fixture
    data — not just the failed operation's own pending changes. This makes
    application-level rollback paths correctly test-isolated: a rollback
    inside the code under test only undoes that operation, exactly as it
    would against a real per-request session in production.
    """
    connection = engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()

    # Standard SQLAlchemy "join a Session into an external transaction"
    # recipe: SAVEPOINT at the CONNECTION level, restarted after each one
    # ends. Tracked in an outer-scope list (not a plain closure variable)
    # so the `after_transaction_end` listener can rebind it.
    nested = [connection.begin_nested()]

    @event.listens_for(session, "after_transaction_end")
    def _restart_savepoint(sess, trans):
        if not nested[0].is_active:
            nested[0] = connection.begin_nested()

    _ensure_global_equipo(session)

    yield session

    session.close()
    transaction.rollback()
    connection.close()


def _ensure_global_equipo(session) -> None:
    """Seeds the singleton global ("U") `Equipo` row for every test.

    Production DBs get this row from the productos-color-teams migration
    backfill (PR1). Read-side helpers (`resolver_layer_activo`,
    `get_global_equipo_id`) hard-require it to exist, so tests that never
    touch the color-teams feature explicitly still need it present —
    otherwise any read that resolves the default color layer 500s.
    """
    from app.models.equipo import Equipo

    if session.query(Equipo).filter(Equipo.es_global.is_(True)).first() is None:
        session.add(Equipo(nombre="Global", es_global=True))
        session.flush()


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """Reset the login rate limiter's in-memory counters before/after each test.

    `memory://` storage (see RATE_LIMIT_STORAGE_URI above) persists across
    tests within the same process, so without this reset, login attempts made
    by one test file (e.g. test_login_rate_limit.py) leak quota into any other
    test that also calls POST /api/auth/login (test_auth_flows.py,
    test_error_contract.py), causing flaky 429s unrelated to what's being
    tested. Function-scoped + autouse so no test file needs to opt in.
    """
    app.state.limiter.reset()
    yield
    app.state.limiter.reset()


@pytest.fixture()
def client(db):
    """FastAPI TestClient using the test database session."""

    def _override_get_db():
        yield db

    async def _override_get_async_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_async_db] = _override_get_async_db
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Query counting fixture (shared across suites)
# ---------------------------------------------------------------------------


class _QueryCounter:
    """Records SQL statements executed on a connection during a `with` block."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    @property
    def total(self) -> int:
        return len(self.statements)

    def matching(self, needle: str) -> int:
        """Count executed statements that SELECT/JOIN the table named `needle`.

        Uses a precise `\\b(from|join)\\s+<table>\\b` regex instead of a bare
        substring match. A plain substring match over-counts: e.g. matching
        "offsets_ganancia" against raw SQL text would also match unrelated
        occurrences (column names, other tables sharing a prefix, etc.), which
        silently pads the observed count and can mask the difference between
        "genuinely bounded" and "grows with N" queries. Requiring the table
        name to appear right after `FROM`/`JOIN` (word-bounded) ties the count
        to actual query targets against that table.
        """
        pattern = re.compile(rf"\b(from|join)\s+{re.escape(needle.lower())}\b")
        return sum(1 for s in self.statements if pattern.search(s))


# ---------------------------------------------------------------------------
# PostgreSQL fixtures (productos-costo-ppp perf round — LATERAL resolver)
# ---------------------------------------------------------------------------
#
# The PPP resolver (`app.services.costo_ppp_service.resolver_ppp_batch`) uses
# a PostgreSQL-only LATERAL join for its fast path (see that module's
# docstring for the production EXPLAIN ANALYZE numbers). Tests that must
# prove that exact path — not the portable SQLite ROW_NUMBER() fallback —
# are marked `@pytest.mark.postgres` and use the fixtures below instead of
# the SQLite-backed `db`/`engine` fixtures used by the rest of the suite.
#
# CI runs a `postgres` service for the backend test job (see
# .github/workflows/ci.yml) and points POSTGRES_TEST_URL at it. Locally, a
# developer with no PostgreSQL running simply gets these tests skipped with
# a clear message — the rest of the suite (~3700 tests) is unaffected and
# keeps running on the in-memory SQLite `db` fixture above.

# Under pytest-xdist each worker gets its own database (`<base>_gw0`, ...) and
# `os.environ["POSTGRES_TEST_URL"]` is rewritten here, at import time, so every
# other reader (module-level `os.environ.get(...)` in test files, subprocesses)
# sees the same per-worker URL. Without xdist this is the unchanged base URL.
POSTGRES_TEST_URL = pg_worker_db.configure_environment(os.environ)


def _postgres_reachable() -> bool:
    try:
        probe_engine = create_engine(POSTGRES_TEST_URL)
        with probe_engine.connect():
            pass
        probe_engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def pg_engine():
    """Session-scoped PostgreSQL engine with only `tb_item_transactions` created.

    Only the one table the PPP resolver needs is created (not the full
    `Base.metadata`, which includes pgvector/JSONB tables requiring
    extensions this test DB doesn't need to have installed).
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    eng = create_engine(POSTGRES_TEST_URL)
    ItemTransaction.__table__.create(bind=eng, checkfirst=True)
    yield eng
    ItemTransaction.__table__.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture()
def pg_db(pg_engine):
    """Transactional PostgreSQL session, rolled back after each test."""
    connection = pg_engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="session")
def pg_tickets_engine():
    """Session-scoped PostgreSQL engine with only the tables the tickets
    severidad/urgencia CHECK constraints (tickets-ai-triage PR 2a) and the
    `tickets_propuestas_ia` side table (PR 2b) need: roles, usuarios,
    tickets_sectores, tickets_workflows, tickets_estados, tickets_tipos,
    tickets, tickets_propuestas_ia.

    Deliberately ONE session-scoped engine for every tickets-related
    Postgres-only table, not one engine per PR slice: `tickets_propuestas_ia`
    has an FK to `tickets`, and two independent session-scoped engines each
    creating/dropping their own copy of `tickets` against the same physical
    `POSTGRES_TEST_URL` database race on teardown order — whichever engine
    drops `tickets` first fails with `DependentObjectsStillExist` if the
    other engine's FK-dependent table is still there.

    Not the full `Base.metadata` — same rationale as `pg_engine` above: that
    would also create pgvector-backed tables whose extension isn't installed
    on the CI postgres service.
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.rol import Rol as _Rol
    from app.tickets.models.propuesta_ia import PropuestaIA as _PropuestaIA
    from app.tickets.models.sector import Sector as _Sector
    from app.tickets.models.tipo_ticket import TipoTicket as _TipoTicket
    from app.tickets.models.ticket import Ticket as _Ticket
    from app.tickets.models.workflow import EstadoTicket as _EstadoTicket, Workflow as _Workflow

    tables = [
        _Rol.__table__,
        Usuario.__table__,
        _Sector.__table__,
        _Workflow.__table__,
        _EstadoTicket.__table__,
        _TipoTicket.__table__,
        _Ticket.__table__,
        _PropuestaIA.__table__,
    ]

    # `Ticket.campos_metadata` (JSONB) and `PropuestaIA.valor_propuesto`
    # (JSONB) / `.run_id` (UUID) are shared Column objects with the ORM
    # models used by the SQLite-backed `db` fixture. If that fixture's
    # `engine()` already ran in this test session, `_patch_pg_types_for_sqlite`
    # already rewrote those types to plain JSON/String for SQLite — restore
    # the real Postgres types just for building this engine's DDL, so this
    # fixture reproduces production's actual schema regardless of test
    # execution order.
    _restore_pristine_pg_types(tables)
    eng = create_engine(POSTGRES_TEST_URL)
    Base.metadata.create_all(bind=eng, tables=tables)
    # Leave the shared Column objects patched for SQLite again, in case the
    # `db` fixture is used by a later test in this same session.
    _patch_pg_types_for_sqlite()
    yield eng
    Base.metadata.drop_all(bind=eng, tables=tables)
    eng.dispose()


@pytest.fixture()
def pg_tickets_db(pg_tickets_engine):
    """Transactional PostgreSQL session (tickets + propuestas_ia tables), rolled back after each test."""
    connection = pg_tickets_engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="session")
def _pg_payments_session():
    """Session-scoped PostgreSQL engine with only `ml_payments_ops` and
    `ml_payment_charges` (ml-ventas-desglose-costos corte 5, post-review
    fix): the duplicate `(name, type)` `ON CONFLICT DO UPDATE` crash this
    exists to reproduce is Postgres-only -- SQLite's `INSERT OR REPLACE`
    based emulation does not raise `cannot affect row a second time`, so
    a SQLite-backed test of this would stay green while production
    crashes the whole batch transaction."""
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.ml_payments import MlPaymentCharge as _MlPaymentCharge
    from app.models.ml_payments import MlPaymentOps as _MlPaymentOps

    tables = [_MlPaymentOps.__table__, _MlPaymentCharge.__table__]
    eng = create_engine(POSTGRES_TEST_URL)

    def ensure_tables() -> None:
        # Real BigInteger PKs, not the SQLite-patched Integer (see
        # `_restore_pristine_pg_types`): this table lives for the whole session
        # and other Postgres fixtures (`board_pg_engine`) reuse it instead of
        # creating their own, so an INTEGER `payment_id` built here overflows
        # their seeds -- order- and xdist-worker-dependent.
        _restore_pristine_pg_types(tables)
        Base.metadata.create_all(bind=eng, tables=tables)
        # Leave the shared Column objects patched for SQLite again, in case the
        # `db` fixture is used by a later test in this same session.
        _patch_pg_types_for_sqlite()

    yield eng, ensure_tables
    # Per-`Table.drop()`, NOT `Base.metadata.drop_all(tables=...)`: the
    # metadata-level drop still fires every native ENUM's `after_drop` hook on
    # the WHOLE shared `Base.metadata`, so it issued `DROP TYPE rolusuario`
    # while `pg_tickets_engine`'s `usuarios` was still alive on the same
    # worker (see `pg_order_metrics_engine`). Reverse order: charges FK payments.
    for table in reversed(tables):
        table.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture()
def pg_payments_engine(_pg_payments_session):
    """The session engine, with its tables (re)created if missing: the
    module-scoped `pg_order_metrics*` fixtures drop `ml_payments_ops`/
    `ml_payment_charges` on teardown, so a later user on the same xdist worker
    would otherwise find them gone."""
    eng, ensure_tables = _pg_payments_session
    ensure_tables()
    return eng


@pytest.fixture()
def pg_payments_db(pg_payments_engine):
    """Transactional PostgreSQL session (ml_payments_ops/ml_payment_charges), rolled back after each test."""
    connection = pg_payments_engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="session")
def _pg_orders_ops_session():
    """Session-scoped PostgreSQL engine with `ml_orders_ops`,
    `ml_order_items_ops`, `ml_orders_ops_cuarentena` and
    `ml_ops_divergence` (2026-09-14 incident, quarantine isolation).

    Postgres-only, same rationale as `pg_payments_engine`: a single failed
    statement poisons the WHOLE surrounding transaction on real Postgres
    (`current transaction is aborted, commands ignored until end of
    transaction block`) -- SQLite has no equivalent, so a test proving the
    per-order SAVEPOINT actually isolates one order's write failure from
    its siblings can only be trusted against a real Postgres connection.
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.ml_orders_ops import MlOpsDivergence as _MlOpsDivergence
    from app.models.ml_orders_ops import MlOrderItemOps as _MlOrderItemOps
    from app.models.ml_orders_ops import MlOrdersOps as _MlOrdersOps
    from app.models.ml_orders_ops import MlOrdersOpsCuarentena as _MlOrdersOpsCuarentena

    # Deliberately NOT `ProductoERP`/`PublicacionML`/`MlOrderItemCosto`
    # (what `upsert_order`'s `congelar()` call reads): `ProductoERP` owns
    # the `tipomoneda` PostgreSQL ENUM type, and creating/dropping it from
    # a SECOND independent session-scoped engine races the teardown of
    # `pg_payments_engine`'s own copy (same "two engines, same physical
    # DB" hazard `pg_tickets_engine`'s docstring already documents) --
    # `DROP TYPE tipomoneda` fails intermittently depending on run order.
    # The tests using this fixture monkeypatch `congelar` to a no-op
    # instead of standing up its whole dependency chain.
    #
    # `ml_ops_divergence.assigned_to_id` FKs to `usuarios`, which is ALSO
    # created/dropped by `pg_tickets_engine` in the SAME physical DB --
    # two independent session-scoped engines racing to drop the same
    # shared table/enum type is exactly the `DependentObjectsStillExist`
    # hazard that fixture's own docstring documents. Rather than share
    # ownership of `usuarios` across fixtures, this one builds its OWN
    # isolated `MetaData` with a `ml_ops_divergence` mirror that drops the
    # FK entirely -- Postgres does not care which Python object issued the
    # DDL, only that the physical columns the ORM model expects exist.
    local_metadata = MetaData()
    divergence_table = Table(
        "ml_ops_divergence",
        local_metadata,
        *(c._copy() for c in _MlOpsDivergence.__table__.columns if c.name != "assigned_to_id"),
        Column("assigned_to_id", Integer, nullable=True),  # no FK -- see rationale above
    )
    for constraint in _MlOpsDivergence.__table__.constraints:
        if isinstance(constraint, CheckConstraint):
            divergence_table.append_constraint(CheckConstraint(constraint.sqltext, name=constraint.name))

    own_tables = [
        _MlOrdersOps.__table__,
        _MlOrderItemOps.__table__,
        _MlOrdersOpsCuarentena.__table__,
    ]
    # Real BigInteger PKs (16-digit ML order ids), not the SQLite-patched
    # Integer: see `_restore_pristine_pg_types`. The divergence mirror above
    # copies its columns from the ORM table, none of which is a BigInteger PK
    # that the SQLite patch rewrites except `id`, which is a serial either way.
    eng = create_engine(POSTGRES_TEST_URL)

    def ensure_tables() -> None:
        _restore_pristine_pg_types(own_tables)
        Base.metadata.create_all(bind=eng, tables=own_tables)
        local_metadata.create_all(bind=eng)
        # Re-patch for SQLite, as `pg_payments_engine` does: this now runs on
        # every use, so it must not leave the shared Columns un-patched.
        _patch_pg_types_for_sqlite()

    yield eng, ensure_tables
    local_metadata.drop_all(bind=eng)
    # Per-`Table.drop()`, NOT `Base.metadata.drop_all(tables=...)`: same
    # `DROP TYPE rolusuario` hazard as `pg_payments_engine`'s teardown, while
    # `pg_tickets_engine`'s `usuarios` is still alive on the same worker.
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture()
def pg_orders_ops_engine(_pg_orders_ops_session):
    """The session engine, with its tables (re)created if missing -- same
    module-teardown race as `pg_payments_engine`, for `ml_orders_ops`."""
    eng, ensure_tables = _pg_orders_ops_session
    ensure_tables()
    return eng


@pytest.fixture()
def pg_orders_ops_db(pg_orders_ops_engine):
    """Transactional PostgreSQL session (ml_orders_ops + cuarentena + divergence), rolled back after each test."""
    connection = pg_orders_ops_engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="module")
def pg_order_metrics_engine():
    """Module-scoped (not session-scoped) PostgreSQL engine for
    `order_metrics.store`'s upsert race test (ventas-ml-rediseno PR1 review
    fix): `ml_orders_ops`, `ml_order_item_costos`, `ml_payments_ops`,
    `ml_payment_charges`, `ml_venta_varios_pct` (FK to `usuarios` dropped,
    same rationale as `pg_orders_ops_engine`'s `ml_ops_divergence` mirror --
    nothing here needs `creado_por`), `ml_order_metrics`,
    `ml_venta_deducciones`.

    Postgres-only: two concurrent sessions racing an INSERT on the same PK
    is exactly the scenario SQLite's single-writer model cannot reproduce
    -- the whole reason this fixture (and not the SQLite `db` fixture) is
    needed.

    MODULE scope, deliberately narrower than the other `pg_*_engine`
    fixtures above: `ml_order_metrics`/`ml_order_metrics_dirty`/
    `worker_job_state` are the SAME three tables
    `test_migration_ml_order_metrics.py`'s round trip creates with a bare
    `op.create_table` (no `checkfirst`) -- a session-scoped copy of this
    fixture would leave them behind for the rest of the run and collide
    with `DuplicateTable` the moment that migration test executes in the
    same session. Module scope tears them down right after this file's own
    tests finish, before any other file gets a chance to collide.
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.ml_group_metrics import MlGroupMetrics as _MlGroupMetrics
    from app.models.ml_sale_line import MlSaleLine as _MlSaleLine
    from app.models.ml_billing import MlBillingCharge as _MlBillingCharge
    from app.models.ml_billing import MlBillingChargeOrder as _MlBillingChargeOrder
    from app.models.sell_dirty import SellDirty as _SellDirty
    from app.models.ml_order_item_costo import MlOrderItemCosto as _MlOrderItemCosto
    from app.models.ml_order_metrics import MlOrderMetrics as _MlOrderMetrics
    from app.models.ml_order_metrics import MlOrderMetricsDirty as _MlOrderMetricsDirty
    from app.models.ml_orders_ops import MlOrderItemOps as _MlOrderItemOps
    from app.models.ml_orders_ops import MlOrdersOps as _MlOrdersOps
    from app.models.ml_payments import MlPaymentCharge as _MlPaymentCharge
    from app.models.ml_payments import MlPaymentOps as _MlPaymentOps
    from app.models.ml_venta_deduccion import MlVentaDeduccion as _MlVentaDeduccion
    from app.services.order_metrics.triggers import _ENQUEUE_FUNCTIONS_SQL, _ENQUEUE_SYSTEM_FUNCTION_SQL
    from app.models.varios_venta_pct import VariosVentaPct as _VariosVentaPct

    own_tables = [
        _MlOrdersOps.__table__,
        _MlOrderItemOps.__table__,
        _MlOrderItemCosto.__table__,
        _MlPaymentOps.__table__,
        _MlPaymentCharge.__table__,
        _MlOrderMetrics.__table__,
        _MlVentaDeduccion.__table__,
        # ventas-ml-rediseno PR3: `order_metrics.queue`'s claim/release/
        # fenced-store tests need the dirty queue alongside the metrics
        # table in the SAME fixture (fenced_store writes both, fenced by a
        # claim_token that lives only on this table).
        _MlOrderMetricsDirty.__table__,
        # ventas-ml-rediseno PR20: `store_order_metrics` now ALSO recomputes
        # and stores the affected order's CURRENT group in the SAME
        # transaction (T11/T12) -- this fixture must create the group
        # table too, or every real-Postgres store call in this file fails
        # with `UndefinedTable`.
        _MlGroupMetrics.__table__,
        _MlSaleLine.__table__,
        # sell-in-sell-out T4: `store_sale_lines` queues changed lines here.
        _SellDirty.__table__,
        # claims-in-total-gauss: ML's return charge.
        _MlBillingCharge.__table__,
        _MlBillingChargeOrder.__table__,
    ]
    _restore_pristine_pg_types(own_tables)

    # `VariosVentaPct.creado_por` FKs `usuarios`, which this fixture does
    # not create -- same "drop the unused FK, keep the plain column" move
    # as `pg_orders_ops_engine`'s `ml_ops_divergence` mirror above.
    local_metadata = MetaData()
    varios_table = Table(
        "ml_venta_varios_pct",
        local_metadata,
        *(c._copy() for c in _VariosVentaPct.__table__.columns if c.name != "creado_por"),
        Column("creado_por", Integer, nullable=True),
    )
    for constraint in _VariosVentaPct.__table__.constraints:
        if isinstance(constraint, CheckConstraint):
            varios_table.append_constraint(CheckConstraint(constraint.sqltext, name=constraint.name))
    # ventas-ml-impuestos-informativos: the neto paths read the tax treatment versions.
    Table(
        "ml_venta_impuesto_tratamiento",
        local_metadata,
        *(c._copy() for c in ImpuestoTratamientoVenta.__table__.columns if c.name != "creado_por"),
        Column("creado_por", Integer, nullable=True),
    )

    eng = create_engine(POSTGRES_TEST_URL)
    # Drop first: some of these tables (e.g. `ml_order_item_costos`) can
    # already exist in the shared local `POSTGRES_TEST_URL` database with
    # an OLDER schema from a real Alembic run against it -- `create_all`'s
    # default `checkfirst=True` would then silently skip creating the
    # current shape and every query against a column the old table lacks
    # (e.g. `costo_fecha`) fails with `UndefinedColumn`. Safe here: this
    # fixture owns and drops these tables again on teardown.
    #
    # Deliberately per-`Table.drop()`/`.create()`, NOT `Base.metadata.
    # drop_all`/`create_all(tables=...)` (ventas-ml-rediseno PR2 known
    # footgun, `project_precommit_hook_local` memory): `MetaData.drop_all`
    # still walks the WHOLE shared `Base.metadata` to order native-ENUM
    # drops regardless of the `tables=` filter, which collides with an
    # unrelated enum-backed type another module-scoped fixture (e.g.
    # `pg_tickets_engine`'s `rolusuario`) still owns live in the same
    # pytest session -- hit exactly this when PR3 added
    # `MlOrderMetricsDirty` to `own_tables` above.
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    for table in own_tables:
        table.create(bind=eng, checkfirst=True)
    local_metadata.drop_all(bind=eng, checkfirst=True)
    local_metadata.create_all(bind=eng)
    # PR6: `order_metrics.reconcile`/`.divergence` call
    # `order_metrics_enqueue_system` -- these two functions only (never the
    # six per-table trigger functions, which need sibling tables this
    # fixture does not create; `pg_order_metrics_triggers_engine` owns
    # those separately).
    with eng.begin() as conn:
        conn.execute(sa.text(_ENQUEUE_FUNCTIONS_SQL))
        conn.execute(sa.text(_ENQUEUE_SYSTEM_FUNCTION_SQL))
    # Leave the shared Column objects patched for SQLite again, same as
    # `pg_tickets_engine`, in case the `db` fixture runs later this session.
    _patch_pg_types_for_sqlite()
    yield eng
    with eng.begin() as conn:
        conn.execute(sa.text("DROP FUNCTION IF EXISTS order_metrics_enqueue_system(BIGINT[], TEXT)"))
        conn.execute(sa.text("DROP FUNCTION IF EXISTS order_metrics_enqueue(BIGINT[], TEXT)"))
    local_metadata.drop_all(bind=eng)
    # Reverse order on teardown: dependents (e.g. `ml_order_metrics` FKs
    # `ml_orders_ops`) must drop before what they reference.
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture()
def pg_order_metrics_db(pg_order_metrics_engine):
    """Transactional PostgreSQL session for the shared order_metrics
    tables, rolled back after each test. Tests that need TWO independent,
    concurrently-committing sessions (the upsert race) open their own
    `pg_order_metrics_engine.connect()` pairs directly instead of using
    this fixture, exactly like `pg_db`'s own docstring intends for a
    single-session test."""
    connection = pg_order_metrics_engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="module")
def pg_worker_engine():
    """Module-scoped PostgreSQL engine with `worker_job_state` and
    `ml_order_metrics_dirty` (ventas-ml-rediseno PR2: generic worker
    runtime tests -- LISTEN/NOTIFY, heartbeat, lease renewal). Neither
    table has an FK to `ml_orders_ops`, so this fixture stays independent
    of `pg_order_metrics_engine` above.

    Module scope for the same reason as `pg_order_metrics_engine`:
    `worker_job_state` is one of the three tables
    `test_migration_ml_order_metrics.py`'s round trip creates bare (no
    `checkfirst`) -- a session-scoped copy left behind would collide.
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.ml_order_metrics import MlOrderMetricsDirty as _MlOrderMetricsDirty
    from app.models.worker_job_state import WorkerJobState as _WorkerJobState

    own_tables = [_WorkerJobState.__table__, _MlOrderMetricsDirty.__table__]
    _restore_pristine_pg_types(own_tables)

    eng = create_engine(POSTGRES_TEST_URL)
    # Deliberately per-Table `drop`/`create`, NOT `Base.metadata.drop_all`/
    # `create_all(tables=...)`: neither of these two tables owns a native
    # PG ENUM, but `MetaData.drop_all` still walks the WHOLE shared
    # `Base.metadata` to decide enum-type drop order regardless of the
    # `tables=` filter -- when another module-scoped fixture (e.g.
    # `pg_tickets_engine`) is still live in the same pytest session with
    # its own enum-backed tables, that unrelated `DROP TYPE` collides with
    # their still-referenced type (`DependentObjectsStillExist`). Per-table
    # DDL never touches metadata-level enum bookkeeping.
    for table in own_tables:
        table.drop(bind=eng, checkfirst=True)
        table.create(bind=eng, checkfirst=True)
    _patch_pg_types_for_sqlite()
    yield eng
    for table in own_tables:
        table.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture()
def pg_worker_db(pg_worker_engine):
    """Transactional PostgreSQL session for `worker_job_state`/
    `ml_order_metrics_dirty`, rolled back after each test. Tests needing
    the worker's OWN commits (heartbeat ticks run in their own
    `get_background_db()` block) point `DATABASE_URL_DIRECT`/patch
    `SessionLocal` at `pg_worker_engine.connect()` pairs directly instead."""
    connection = pg_worker_engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="module")
def pg_order_metrics_triggers_engine():
    """Module-scoped PostgreSQL engine for the PR4 per-order enqueue
    triggers (ventas-ml-rediseno PR4, design D3, D7, D8): the six INPUT
    tables the row-level triggers are declared on, plus
    `ml_order_metrics_dirty`. The trigger DDL
    (`app/services/order_metrics/triggers.py::create_triggers`/
    `drop_triggers`) is applied EXPLICITLY here, never via a global
    SQLAlchemy metadata event -- `MlOrderMetricsDirty.__table__` is shared
    with the pre-existing PR1/PR3 fixtures below (`pg_order_metrics_engine`,
    `pg_worker_engine`), which do NOT create the six sibling tables this
    DDL references; a global `after_create` listener on that table fired
    for those too and broke with `UndefinedTable`.

    A separate fixture from `pg_order_metrics_engine` (PR1/PR3): that one
    does not include `MlOrderItemOps`/`MlShipmentOps`, and mixing a fixture
    NEW triggers attach to with one PR1/PR3 tests already depend on risks
    a trigger firing (and enqueuing) under an unrelated test's nose.
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.ml_order_item_costo import MlOrderItemCosto as _MlOrderItemCosto
    from app.models.ml_group_metrics import MlGroupMetrics as _MlGroupMetrics
    from app.models.ml_sale_line import MlSaleLine as _MlSaleLine
    from app.models.ml_billing import MlBillingCharge as _MlBillingCharge
    from app.models.ml_billing import MlBillingChargeOrder as _MlBillingChargeOrder
    from app.models.sell_dirty import SellDirty as _SellDirty
    from app.models.ml_order_metrics import MlOrderMetricsDirty as _MlOrderMetricsDirty
    from app.models.ml_orders_ops import MlOrderItemOps as _MlOrderItemOps
    from app.models.ml_orders_ops import MlOrdersOps as _MlOrdersOps
    from app.models.ml_orders_ops import MlShipmentOps as _MlShipmentOps
    from app.models.ml_payments import MlPaymentCharge as _MlPaymentCharge
    from app.models.ml_payments import MlPaymentOps as _MlPaymentOps
    from app.services.order_metrics.triggers import create_triggers, drop_triggers
    from app.services.order_metrics.triggers_pack import create_pack_triggers
    from app.services.order_metrics.triggers_shipment_costs import create_shipment_costs_trigger

    # `ml_order_metrics_dirty` LAST -- the trigger DDL applied right after
    # this list is created references the six tables above.
    own_tables = [
        _MlOrdersOps.__table__,
        _MlOrderItemOps.__table__,
        _MlOrderItemCosto.__table__,
        _MlPaymentOps.__table__,
        _MlPaymentCharge.__table__,
        _MlShipmentOps.__table__,
        # PR20: the pack-aware enqueue function DELETEs orphaned rows from
        # `ml_group_metrics`, so the table must exist wherever the trigger can
        # fire -- a missing table would make every write to `ml_orders_ops` fail,
        # not just the group bookkeeping.
        _MlGroupMetrics.__table__,
        _MlSaleLine.__table__,
        # sell-in-sell-out T4: `store_sale_lines` queues changed lines here.
        _SellDirty.__table__,
        # claims-in-total-gauss: ML's return charge.
        _MlBillingCharge.__table__,
        _MlBillingChargeOrder.__table__,
        _MlOrderMetricsDirty.__table__,
    ]
    _restore_pristine_pg_types(own_tables)

    eng = create_engine(POSTGRES_TEST_URL)
    # Drop in reverse dependency order first (same rationale as
    # `pg_order_metrics_engine`: a stale shared-DB schema from a real
    # Alembic run must never silently survive `checkfirst=True`) -- drop the
    # trigger DDL before the tables, `IF EXISTS`-safe even on a fresh DB.
    with eng.begin() as conn:
        drop_triggers(conn)
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    for table in own_tables:
        table.create(bind=eng, checkfirst=True)
    with eng.begin() as conn:
        create_triggers(conn)
        # PR20: replaces the orders-ops function body with the pack-aware one.
        # MUST run AFTER `create_triggers`, which defines the original version of
        # the same function -- the other order would silently revert the pack
        # fan-out and the orphan cleanup.
        create_pack_triggers(conn)
        # ventas-ml-bonificacion-envio-flex: `raw_costs` joins the watched
        # columns. AFTER `create_triggers`, which creates the trigger it replaces.
        create_shipment_costs_trigger(conn)
    _patch_pg_types_for_sqlite()
    yield eng
    with eng.begin() as conn:
        drop_triggers(conn)
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture()
def pg_order_metrics_triggers_db(pg_order_metrics_triggers_engine):
    """Single-connection, AUTOCOMMITTING session against
    `pg_order_metrics_triggers_engine` -- triggers only enqueue on COMMIT
    (design D3), so a transactional-rollback fixture (like `db`/
    `pg_order_metrics_db`) would never observe a single dirty row. Tests
    clean up their own inserted rows explicitly."""
    connection = pg_order_metrics_triggers_engine.connect()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    connection.close()


@pytest.fixture(scope="module")
def pg_order_metrics_divergence_engine():
    """Module-scoped PostgreSQL engine for `order_metrics.divergence`
    (ventas-ml-rediseno PR6, design D10): the SAME full table set
    `pg_order_metrics_engine` creates (`compute_order_metrics`'s whole read
    set -- costs, payments, deductions, `% de varios` -- the divergence
    handler calls the exact same producer the drain handler does), PLUS
    `ml_ops_divergence` (own FK-stripped mirror, same "drop the unused FK"
    move as `pg_orders_ops_engine`'s copy above) and `worker_job_state`
    (the handler's own summary sink). A separate fixture from
    `pg_order_metrics_engine` (not just a subset of its tables) because
    module-scoped fixtures in the same session cannot share Table objects
    across files without risking a teardown race; this one carries its own
    copies of the SAME table names.
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.ml_group_metrics import MlGroupMetrics as _MlGroupMetrics
    from app.models.ml_sale_line import MlSaleLine as _MlSaleLine
    from app.models.ml_billing import MlBillingCharge as _MlBillingCharge
    from app.models.ml_billing import MlBillingChargeOrder as _MlBillingChargeOrder
    from app.models.sell_dirty import SellDirty as _SellDirty
    from app.models.ml_order_item_costo import MlOrderItemCosto as _MlOrderItemCosto
    from app.models.ml_order_metrics import MlOrderMetrics as _MlOrderMetrics
    from app.models.ml_order_metrics import MlOrderMetricsDirty as _MlOrderMetricsDirty
    from app.models.ml_orders_ops import MlOpsDivergence as _MlOpsDivergence
    from app.models.ml_orders_ops import MlOrderItemOps as _MlOrderItemOps
    from app.models.ml_orders_ops import MlOrdersOps as _MlOrdersOps
    from app.models.ml_payments import MlPaymentCharge as _MlPaymentCharge
    from app.models.ml_payments import MlPaymentOps as _MlPaymentOps
    from app.models.ml_venta_deduccion import MlVentaDeduccion as _MlVentaDeduccion
    from app.models.worker_job_state import WorkerJobState as _WorkerJobState
    from app.services.order_metrics.triggers import _ENQUEUE_FUNCTIONS_SQL, _ENQUEUE_SYSTEM_FUNCTION_SQL
    from app.models.varios_venta_pct import VariosVentaPct as _VariosVentaPct

    own_tables = [
        _MlOrdersOps.__table__,
        _MlOrderItemOps.__table__,
        _MlOrderItemCosto.__table__,
        _MlPaymentOps.__table__,
        _MlPaymentCharge.__table__,
        _MlOrderMetrics.__table__,
        _MlVentaDeduccion.__table__,
        _MlOrderMetricsDirty.__table__,
        _WorkerJobState.__table__,
        # ventas-ml-rediseno PR20: `store_order_metrics` writes the
        # affected order's group row in the SAME transaction (T11/T12).
        _MlGroupMetrics.__table__,
        _MlSaleLine.__table__,
        # sell-in-sell-out T4: `store_sale_lines` queues changed lines here.
        _SellDirty.__table__,
        # claims-in-total-gauss: ML's return charge.
        _MlBillingCharge.__table__,
        _MlBillingChargeOrder.__table__,
    ]
    _restore_pristine_pg_types(own_tables)

    local_metadata = MetaData()
    divergence_table = Table(
        "ml_ops_divergence",
        local_metadata,
        *(c._copy() for c in _MlOpsDivergence.__table__.columns if c.name != "assigned_to_id"),
        Column("assigned_to_id", Integer, nullable=True),  # no FK -- see pg_orders_ops_engine rationale
    )
    for constraint in _MlOpsDivergence.__table__.constraints:
        if isinstance(constraint, CheckConstraint):
            divergence_table.append_constraint(CheckConstraint(constraint.sqltext, name=constraint.name))
        elif isinstance(constraint, UniqueConstraint):
            # The mirror must keep the real table's unique key while the
            # table exists -- the plain Column copy above does
            # NOT carry table-level constraints, so it must be copied
            # explicitly, `postgresql_nulls_not_distinct` included (`field`
            # is nullable, and the real table's constraint treats two NULLs
            # as conflicting, same semantics this mirror must reproduce).
            divergence_table.append_constraint(
                UniqueConstraint(
                    *[c.name for c in constraint.columns],
                    name=constraint.name,
                    postgresql_nulls_not_distinct=constraint.dialect_options["postgresql"]["nulls_not_distinct"],
                )
            )

    # `VariosVentaPct.creado_por` FKs `usuarios`, not created here -- same
    # "drop the unused FK" move `pg_order_metrics_engine` already uses.
    varios_table = Table(
        "ml_venta_varios_pct",
        local_metadata,
        *(c._copy() for c in _VariosVentaPct.__table__.columns if c.name != "creado_por"),
        Column("creado_por", Integer, nullable=True),
    )
    for constraint in _VariosVentaPct.__table__.constraints:
        if isinstance(constraint, CheckConstraint):
            varios_table.append_constraint(CheckConstraint(constraint.sqltext, name=constraint.name))
    # ventas-ml-impuestos-informativos: the neto paths read the tax treatment versions.
    Table(
        "ml_venta_impuesto_tratamiento",
        local_metadata,
        *(c._copy() for c in ImpuestoTratamientoVenta.__table__.columns if c.name != "creado_por"),
        Column("creado_por", Integer, nullable=True),
    )

    eng = create_engine(POSTGRES_TEST_URL)
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    for table in own_tables:
        table.create(bind=eng, checkfirst=True)
    local_metadata.drop_all(bind=eng, checkfirst=True)
    local_metadata.create_all(bind=eng)
    with eng.begin() as conn:
        conn.execute(sa.text(_ENQUEUE_FUNCTIONS_SQL))
        conn.execute(sa.text(_ENQUEUE_SYSTEM_FUNCTION_SQL))
    _patch_pg_types_for_sqlite()
    yield eng
    with eng.begin() as conn:
        conn.execute(sa.text("DROP FUNCTION IF EXISTS order_metrics_enqueue_system(BIGINT[], TEXT)"))
        conn.execute(sa.text("DROP FUNCTION IF EXISTS order_metrics_enqueue(BIGINT[], TEXT)"))
    local_metadata.drop_all(bind=eng)
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture(scope="module")
def pg_order_metrics_config_triggers_engine():
    """Module-scoped PostgreSQL engine for the PR5 config/statement-level
    enqueue triggers (ventas-ml-rediseno PR5, design D3 statement-level
    scope, D11). Same six PR4 input tables as
    `pg_order_metrics_triggers_engine` (`etiquetas_envio`'s row triggers and
    every config table's statement trigger join through `ml_orders_ops`/
    `ml_shipments_ops`), plus the six PR5 tables: `etiquetas_envio`,
    `ml_venta_varios_pct`, `logistica_costo_cordon`, `cp_cordones`,
    `configuracion`, `transportes`.

    FK columns pointing at tables this fixture does not create (`logisticas`,
    `usuarios`, `operadores`, `proveedores`, `proveedor_direcciones`,
    `pedidos_compra`) are stripped to plain columns -- same "drop the unused
    FK, keep the plain column" move `pg_order_metrics_engine` already uses
    for `VariosVentaPct.creado_por`. `etiquetas_envio.transporte_id` keeps
    its FK: this fixture creates `transportes` itself.

    A separate fixture from `pg_order_metrics_triggers_engine` (PR4): mixing
    a fixture the PR5 triggers attach to with one PR4 tests already depend
    on risks a trigger firing under an unrelated test's nose, same reasoning
    that fixture's own docstring gives for staying separate from PR1/PR3's.
    """
    if not _postgres_reachable():
        pytest.skip(
            f"PostgreSQL not reachable at {POSTGRES_TEST_URL} — set POSTGRES_TEST_URL "
            "or start a local PostgreSQL to run @pytest.mark.postgres tests. "
            "CI provides this via the `postgres` service in .github/workflows/ci.yml."
        )

    from app.models.codigo_postal_cordon import CodigoPostalCordon as _CodigoPostalCordon
    from app.models.configuracion import Configuracion as _Configuracion
    from app.models.etiqueta_envio import EtiquetaEnvio as _EtiquetaEnvio
    from app.models.logistica_costo_cordon import LogisticaCostoCordon as _LogisticaCostoCordon
    from app.models.ml_order_item_costo import MlOrderItemCosto as _MlOrderItemCosto
    from app.models.ml_group_metrics import MlGroupMetrics as _MlGroupMetrics
    from app.models.ml_sale_line import MlSaleLine as _MlSaleLine
    from app.models.ml_billing import MlBillingCharge as _MlBillingCharge
    from app.models.ml_billing import MlBillingChargeOrder as _MlBillingChargeOrder
    from app.models.sell_dirty import SellDirty as _SellDirty
    from app.models.ml_order_metrics import MlOrderMetricsDirty as _MlOrderMetricsDirty
    from app.models.ml_orders_ops import MlOrderItemOps as _MlOrderItemOps
    from app.models.ml_orders_ops import MlOrdersOps as _MlOrdersOps
    from app.models.ml_orders_ops import MlShipmentOps as _MlShipmentOps
    from app.models.ml_payments import MlPaymentCharge as _MlPaymentCharge
    from app.models.ml_payments import MlPaymentOps as _MlPaymentOps
    from app.models.transporte import Transporte as _Transporte
    from app.models.varios_venta_pct import VariosVentaPct as _VariosVentaPct
    from app.services.order_metrics.triggers import create_triggers, drop_triggers
    from app.services.order_metrics.triggers_pack import create_pack_triggers
    from app.services.order_metrics.triggers_shipment_costs import create_shipment_costs_trigger
    from app.services.order_metrics.triggers_config import create_config_triggers, drop_config_triggers
    from app.services.order_metrics.triggers_devoluciones import create_claim_triggers, drop_claim_triggers
    from app.services.order_metrics.triggers_flex_cancelado import (
        create_flex_cancelled_triggers,
        drop_flex_cancelled_triggers,
    )
    from app.services.order_metrics.triggers_tax_treatment import (
        create_tax_treatment_triggers,
        drop_tax_treatment_triggers,
    )

    own_tables = [
        _MlOrdersOps.__table__,
        _MlOrderItemOps.__table__,
        _MlOrderItemCosto.__table__,
        _MlPaymentOps.__table__,
        _MlPaymentCharge.__table__,
        _MlShipmentOps.__table__,
        # PR20: the pack-aware enqueue function DELETEs orphaned rows from
        # `ml_group_metrics`, so the table must exist wherever the trigger can
        # fire -- a missing table would make every write to `ml_orders_ops` fail,
        # not just the group bookkeeping.
        _MlGroupMetrics.__table__,
        _MlSaleLine.__table__,
        # sell-in-sell-out T4: `store_sale_lines` queues changed lines here.
        _SellDirty.__table__,
        # claims-in-total-gauss: ML's return charge.
        _MlBillingCharge.__table__,
        _MlBillingChargeOrder.__table__,
        _MlOrderMetricsDirty.__table__,
    ]
    _restore_pristine_pg_types(own_tables)

    def _plain(col):
        return Column(col.name, col.type, nullable=col.nullable)

    local_metadata = MetaData()

    transportes_table = Table(  # noqa: F841 — registers into local_metadata for create_all/drop_all
        "transportes",
        local_metadata,
        *(c._copy() for c in _Transporte.__table__.columns),
    )

    varios_table = Table(  # noqa: F841
        "ml_venta_varios_pct",
        local_metadata,
        *(c._copy() if c.name != "creado_por" else _plain(c) for c in _VariosVentaPct.__table__.columns),
    )

    impuesto_tratamiento_table = Table(  # noqa: F841
        "ml_venta_impuesto_tratamiento",
        local_metadata,
        *(c._copy() if c.name != "creado_por" else _plain(c) for c in ImpuestoTratamientoVenta.__table__.columns),
    )

    logistica_costo_cordon_table = Table(  # noqa: F841
        "logistica_costo_cordon",
        local_metadata,
        *(c._copy() if c.name != "logistica_id" else _plain(c) for c in _LogisticaCostoCordon.__table__.columns),
    )

    cp_cordones_table = Table(  # noqa: F841
        "cp_cordones",
        local_metadata,
        *(c._copy() for c in _CodigoPostalCordon.__table__.columns),
    )

    configuracion_table = Table(  # noqa: F841
        "configuracion",
        local_metadata,
        *(c._copy() for c in _Configuracion.__table__.columns),
    )

    _stripped_etiqueta_fks = {
        "logistica_id",
        "creado_por_usuario_id",
        "flag_envio_usuario_id",
        "retornado_usuario_id",
        "visita_cobrada_usuario_id",
        "pistoleado_operador_id",
        "proveedor_id",
        "proveedor_direccion_id",
        "pedido_compra_id",
        "sale_order_id",
    }
    etiquetas_envio_table = Table(
        "etiquetas_envio",
        local_metadata,
        *(_plain(c) if c.name in _stripped_etiqueta_fks else c._copy() for c in _EtiquetaEnvio.__table__.columns),
    )
    for constraint in _EtiquetaEnvio.__table__.constraints:
        if isinstance(constraint, CheckConstraint):
            etiquetas_envio_table.append_constraint(CheckConstraint(constraint.sqltext, name=constraint.name))

    eng = create_engine(POSTGRES_TEST_URL)
    with eng.begin() as conn:
        drop_claim_triggers(conn)
        drop_flex_cancelled_triggers(conn)
        drop_tax_treatment_triggers(conn)
        drop_config_triggers(conn)
        drop_triggers(conn)
    local_metadata.drop_all(bind=eng, checkfirst=True)
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    for table in own_tables:
        table.create(bind=eng, checkfirst=True)
    local_metadata.create_all(bind=eng)
    with eng.begin() as conn:
        create_triggers(conn)
        # PR20: replaces the orders-ops function body with the pack-aware one.
        # MUST run AFTER `create_triggers`, which defines the original version of
        # the same function -- the other order would silently revert the pack
        # fan-out and the orphan cleanup.
        create_pack_triggers(conn)
        # ventas-ml-bonificacion-envio-flex: `raw_costs` joins the watched
        # columns. AFTER `create_triggers`, which creates the trigger it replaces.
        create_shipment_costs_trigger(conn)
        create_config_triggers(conn)
        create_tax_treatment_triggers(conn)
        create_flex_cancelled_triggers(conn)
        create_claim_triggers(conn)
    _patch_pg_types_for_sqlite()
    yield eng
    with eng.begin() as conn:
        drop_claim_triggers(conn)
        drop_flex_cancelled_triggers(conn)
        drop_tax_treatment_triggers(conn)
        drop_config_triggers(conn)
        drop_triggers(conn)
    local_metadata.drop_all(bind=eng, checkfirst=True)
    for table in reversed(own_tables):
        table.drop(bind=eng, checkfirst=True)
    eng.dispose()


@pytest.fixture()
def pg_order_metrics_config_triggers_db(pg_order_metrics_config_triggers_engine):
    """Single-connection, AUTOCOMMITTING session against
    `pg_order_metrics_config_triggers_engine` -- same reasoning as
    `pg_order_metrics_triggers_db`: triggers only enqueue on COMMIT (design
    D3)."""
    connection = pg_order_metrics_config_triggers_engine.connect()
    Session = sessionmaker(bind=connection)
    session = Session()
    yield session
    session.close()
    connection.close()


@pytest.fixture()
def query_counter(db):
    """
    Count SQL statements on the test connection.

    Usage:
        with query_counter() as counter:
            client.get("/api/offset-grupos-resumen", headers=auth_headers)
        assert counter.matching("offset_grupo_resumen") <= 1

    The listener is attached to `db.connection()`, the same connection the
    `client` fixture's `get_db` override yields, so it observes every query
    the endpoint runs during the request.
    """
    conn = db.connection()

    @contextmanager
    def _run():
        counter = _QueryCounter()

        def _listen(conn_inner, cursor, statement, parameters, context, executemany):
            counter.statements.append(statement.lower())

        sa.event.listen(conn, "before_cursor_execute", _listen)
        try:
            yield counter
        finally:
            sa.event.remove(conn, "before_cursor_execute", _listen)

    return _run


# ---------------------------------------------------------------------------
# User + Auth fixtures
# ---------------------------------------------------------------------------

TEST_PASSWORD = "TestPass123!"


@pytest.fixture()
def rol_admin(db) -> Rol:
    """Create the ADMIN role in test DB."""
    rol = Rol(codigo="ADMIN", nombre="Administrador", es_sistema=True, orden=1, activo=True)
    db.add(rol)
    db.flush()
    return rol


@pytest.fixture()
def rol_ventas(db) -> Rol:
    """Create the VENTAS role in test DB."""
    rol = Rol(codigo="VENTAS", nombre="Ventas", es_sistema=False, orden=10, activo=True)
    db.add(rol)
    db.flush()
    return rol


@pytest.fixture()
def grant_permiso(db):
    """`grant(rol, codigo)`: give a role one permission code (creating the code if
    missing); granting a code the role already has is a no-op."""
    from app.models.permiso import Permiso, RolPermisoBase

    def grant(rol: Rol, codigo: str) -> None:
        permiso = db.query(Permiso).filter(Permiso.codigo == codigo).first()
        if permiso is None:
            permiso = Permiso(codigo=codigo, nombre=codigo, descripcion="", categoria=codigo.split(".")[0], orden=999)
            db.add(permiso)
            db.flush()
        ya_tiene = (
            db.query(RolPermisoBase)
            .filter(RolPermisoBase.rol_id == rol.id, RolPermisoBase.permiso_id == permiso.id)
            .first()
        )
        if ya_tiene is None:
            db.add(RolPermisoBase(rol_id=rol.id, permiso_id=permiso.id))
        db.commit()

    return grant


@pytest.fixture()
def ve_tienda(rol_ventas, grant_permiso) -> None:
    """The test seller may open Tienda (`productos.ver_tienda`, which its list asks for)."""
    grant_permiso(rol_ventas, "productos.ver_tienda")


@pytest.fixture()
def active_user(db, rol_ventas) -> Usuario:
    """Create an active user with VENTAS role."""
    user = Usuario(
        username="testuser",
        email="test@example.com",
        nombre="Test User",
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.VENTAS,
        rol_id=rol_ventas.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def inactive_user(db, rol_ventas) -> Usuario:
    """Create an inactive (disabled) user."""
    user = Usuario(
        username="inactiveuser",
        email="inactive@example.com",
        nombre="Inactive User",
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.VENTAS,
        rol_id=rol_ventas.id,
        auth_provider=AuthProvider.LOCAL,
        activo=False,
    )
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def admin_user(db, rol_admin) -> Usuario:
    """Create an active admin user."""
    user = Usuario(
        username="adminuser",
        email="admin@example.com",
        nombre="Admin User",
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.ADMIN,
        rol_id=rol_admin.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


def make_access_token(user: Usuario) -> str:
    """Helper: create a valid access token for a user."""
    return create_access_token(data={"sub": user.username})


def make_refresh_token(user: Usuario) -> str:
    """Helper: create a valid refresh token for a user."""
    return create_refresh_token(data={"sub": user.username})


@pytest.fixture()
def auth_headers(active_user) -> dict:
    """Authorization headers with a valid access token for the active_user."""
    token = make_access_token(active_user)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def admin_auth_headers(admin_user) -> dict:
    """Authorization headers with a valid access token for the admin_user."""
    token = make_access_token(admin_user)
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# RMA Stats fixtures (T-1)
# ---------------------------------------------------------------------------


@pytest.fixture()
def rma_superadmin_user(db) -> Usuario:
    """User with SUPERADMIN rol — bypasses all permission checks via es_superadmin shortcut."""
    user = Usuario(
        username="rma_superadmin",
        email="rma_super@test.com",
        nombre="RMA Superadmin",
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.SUPERADMIN,
        rol_id=None,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def rma_no_ver_user(db, rol_ventas) -> Usuario:
    """User with VENTAS role and NO rma.ver permission (no permission rows seeded)."""
    user = Usuario(
        username="rma_nover",
        email="rma_nover@test.com",
        nombre="RMA No Ver",
        password_hash=get_password_hash(TEST_PASSWORD),
        rol=RolUsuario.VENTAS,
        rol_id=rol_ventas.id,
        auth_provider=AuthProvider.LOCAL,
        activo=True,
    )
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def rma_opcion_factory(db):
    """
    Factory to create RmaSeguimientoOpcion records.

    Usage:
        opc = rma_opcion_factory("estado_recepcion", "Recibido OK", orden=1, color="green")
    """
    _counter = [0]

    def factory(
        categoria: str,
        valor: str,
        orden: int = 0,
        color: Optional[str] = None,
    ) -> RmaSeguimientoOpcion:
        _counter[0] += 1
        opcion = RmaSeguimientoOpcion(
            categoria=categoria,
            valor=valor,
            orden=orden,
            color=color,
            activo=True,
        )
        db.add(opcion)
        db.flush()
        return opcion

    return factory


@pytest.fixture()
def rma_caso_factory(db):
    """
    Factory to create RmaCaso records.

    Usage:
        caso = rma_caso_factory(fecha_caso=date(2026, 1, 15), estado_caso_id=opc.id)
    """
    _counter = [0]

    def factory(
        activo: bool = True,
        fecha_caso: Optional[date] = None,
        estado_caso_id: Optional[int] = None,
    ) -> RmaCaso:
        _counter[0] += 1
        caso = RmaCaso(
            numero_caso=f"TEST-STATS-{_counter[0]:05d}",
            activo=activo,
            fecha_caso=fecha_caso,
            estado_caso_id=estado_caso_id,
            estado="abierto",
        )
        db.add(caso)
        db.flush()
        return caso

    return factory


@pytest.fixture()
def rma_item_factory(db):
    """
    Factory to create RmaCasoItem records.

    Usage:
        item = rma_item_factory(caso_id=caso.id, estado_recepcion_id=opc.id)
    """

    def factory(
        caso_id: int,
        recepcion_fecha=None,
        estado_recepcion_id: Optional[int] = None,
        causa_devolucion_id: Optional[int] = None,
        apto_venta_id: Optional[int] = None,
        estado_proceso_id: Optional[int] = None,
        estado_proveedor_id: Optional[int] = None,
        supp_id: Optional[int] = None,
        proveedor_nombre: Optional[str] = None,
        serial_number: Optional[str] = None,
        ean: Optional[str] = None,
        producto_desc: Optional[str] = None,
    ) -> RmaCasoItem:
        item = RmaCasoItem(
            caso_id=caso_id,
            recepcion_fecha=recepcion_fecha,
            estado_recepcion_id=estado_recepcion_id,
            causa_devolucion_id=causa_devolucion_id,
            apto_venta_id=apto_venta_id,
            estado_proceso_id=estado_proceso_id,
            estado_proveedor_id=estado_proveedor_id,
            supp_id=supp_id,
            proveedor_nombre=proveedor_nombre,
            serial_number=serial_number,
            ean=ean,
            producto_desc=producto_desc,
        )
        db.add(item)
        db.flush()
        return item

    return factory


@pytest.fixture()
def rma_historial_factory(db):
    """
    Factory to create RmaCasoHistorial records (status transition audit rows).

    Usage:
        rma_historial_factory(caso_id=1, caso_item_id=5, campo="estado_recepcion_id",
                               valor_nuevo="12", usuario_id=user.id)
    """

    def factory(
        caso_id: int,
        usuario_id: int,
        campo: str,
        valor_anterior: Optional[str] = None,
        valor_nuevo: Optional[str] = None,
        caso_item_id: Optional[int] = None,
    ) -> RmaCasoHistorial:
        historial = RmaCasoHistorial(
            caso_id=caso_id,
            caso_item_id=caso_item_id,
            campo=campo,
            valor_anterior=valor_anterior,
            valor_nuevo=valor_nuevo,
            usuario_id=usuario_id,
        )
        db.add(historial)
        db.flush()
        return historial

    return factory


# ---------------------------------------------------------------------------
# Offset factories (dashboard-batch-prefetch — shared by unit + integration tests)
# ---------------------------------------------------------------------------


@pytest.fixture()
def offset_grupo_factory(db):
    """Factory to create OffsetGrupo records."""
    from app.models.offset_grupo import OffsetGrupo

    _seq = [0]

    def factory(nombre: Optional[str] = None):
        _seq[0] += 1
        g = OffsetGrupo(nombre=nombre or f"Grupo {_seq[0]}")
        db.add(g)
        db.flush()
        return g

    return factory


@pytest.fixture()
def offset_ganancia_factory(db):
    """Factory to create OffsetGanancia records."""
    from app.models.offset_ganancia import OffsetGanancia

    def factory(
        *,
        grupo_id: Optional[int] = None,
        item_id: Optional[int] = None,
        max_unidades: Optional[int] = None,
        max_monto_usd: Optional[float] = None,
        tipo_offset: str = "monto_fijo",
        monto: float = 100.0,
        moneda: str = "ARS",
        fecha_desde: date = date(2026, 1, 1),
        **extra,
    ):
        o = OffsetGanancia(
            grupo_id=grupo_id,
            item_id=item_id,
            max_unidades=max_unidades,
            max_monto_usd=max_monto_usd,
            tipo_offset=tipo_offset,
            monto=monto,
            moneda=moneda,
            fecha_desde=fecha_desde,
            **extra,
        )
        db.add(o)
        db.flush()
        return o

    return factory


@pytest.fixture()
def offset_grupo_resumen_factory(db):
    """Factory to create OffsetGrupoResumen records."""
    from app.models.offset_grupo_consumo import OffsetGrupoResumen

    def factory(
        *,
        grupo_id: int,
        total_unidades: int = 0,
        total_monto_ars: float = 0,
        total_monto_usd: float = 0,
        cantidad_ventas: int = 0,
        limite_alcanzado: Optional[str] = None,
    ):
        r = OffsetGrupoResumen(
            grupo_id=grupo_id,
            total_unidades=total_unidades,
            total_monto_ars=total_monto_ars,
            total_monto_usd=total_monto_usd,
            cantidad_ventas=cantidad_ventas,
            limite_alcanzado=limite_alcanzado,
        )
        db.add(r)
        db.flush()
        return r

    return factory


@pytest.fixture()
def offset_individual_resumen_factory(db):
    """Factory to create OffsetIndividualResumen records."""
    from app.models.offset_individual_consumo import OffsetIndividualResumen

    def factory(
        *,
        offset_id: int,
        total_unidades: int = 0,
        total_monto_ars: float = 0,
        total_monto_usd: float = 0,
        cantidad_ventas: int = 0,
        limite_alcanzado: Optional[str] = None,
    ):
        r = OffsetIndividualResumen(
            offset_id=offset_id,
            total_unidades=total_unidades,
            total_monto_ars=total_monto_ars,
            total_monto_usd=total_monto_usd,
            cantidad_ventas=cantidad_ventas,
            limite_alcanzado=limite_alcanzado,
        )
        db.add(r)
        db.flush()
        return r

    return factory
