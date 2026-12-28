"""A throwaway Postgres schema for the `sell_dirty` tests: whatever other tests
left in the shared database (tables, triggers, functions) is invisible inside
it, and dropping it with CASCADE removes everything the test built."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Callable, Iterator, Optional, Sequence

import pytest
from sqlalchemy import Engine, Table, create_engine, text

from app.models.combo_componente import ComboComponenteHistorial
from app.models.costo_si import CostoSiOverride
from app.models.sell_in import SellInBonoGrupo
from app.models.venta_fuera_pdf import (
    VentaFueraGbpRespaldo,
    VentaFueraOperacion,
    VentaFueraOperacionLinea,
    VentaFueraPdfCarga,
)
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types


SEMILLA_COMBOS = (
    "INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (999999001, 999999002, 1)"
)

# The publication's official store, as the sell out reach reads it (latest `mlp_official_store_id` per MLA,
# `app.services.sell_out.alcance.stores_por_mla`). Every engine schema needs it: a missing table raises there.
PUBLICADOS = (
    "CREATE TABLE tb_mercadolibre_items_publicados ("
    "mlp_id SERIAL PRIMARY KEY, mlp_publicationid VARCHAR(50), mlp_official_store_id INTEGER)"
)

# Ventas por fuera from the PDF reports (canal `fuera` since VPF T4): `app.services.sell.queue` puts triggers on them,
# so every schema that installs the queue needs them. `ventas_fuera_pdf_cargas.usuario_id` needs a `usuarios` table.
# The fuera sales, and the metrics marker `--aplicar` writes (`vigencia.gbp_desde`, incident 11/12).
PDF_TABLES = [
    VentaFueraPdfCarga.__table__,
    VentaFueraOperacion.__table__,
    VentaFueraOperacionLinea.__table__,
    VentaFueraGbpRespaldo.__table__,
]
USUARIOS = "CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"
# Every Costo D reads the dated % (`app.services.costo_d`, a correlated subquery on `pricing_constants`): every world
# gets an empty stand-in (no version = the old 6.5%) unless it builds the real table. A test sets a version with
# `INSERT INTO pricing_constants (fecha_desde, fecha_hasta, costo_d_porcentaje)`.
PRICING_CONSTANTS = (
    "CREATE TABLE IF NOT EXISTS pricing_constants (id SERIAL PRIMARY KEY, fecha_desde DATE NOT NULL, "
    "fecha_hasta DATE, costo_d_porcentaje NUMERIC(5, 2) NOT NULL DEFAULT 6.5)"
)
# The same stand-in for the worlds that share the public schema inside one rolled-back transaction (the Métricas
# board): a temporary table, dropped at commit or rollback, that shadows any real one left by another fixture.
PRICING_CONSTANTS_TEMP = (
    "CREATE TEMP TABLE IF NOT EXISTS pricing_constants (id SERIAL PRIMARY KEY, fecha_desde DATE NOT NULL, "
    "fecha_hasta DATE, costo_d_porcentaje NUMERIC(5, 2) NOT NULL DEFAULT 6.5) ON COMMIT DROP"
)

# The shipments tied to a venta por fuera (`ventas_fuera_pdf.envios_vinculados`), read by the operations list and the
# board: empty and without foreign keys in every world, unless it builds the real table.
_ENVIOS_COLUMNAS = (
    "ventas_fuera_envios (id SERIAL PRIMARY KEY, ct_transaction BIGINT NOT NULL, etiqueta_id INTEGER NOT NULL, "
    "estado VARCHAR(12) NOT NULL, costo NUMERIC(18, 2), usuario_id INTEGER, decidido_at TIMESTAMPTZ, "
    "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
    "UNIQUE (ct_transaction, etiqueta_id))"
)
VENTAS_FUERA_ENVIOS = f"CREATE TABLE IF NOT EXISTS {_ENVIOS_COLUMNAS}"
VENTAS_FUERA_ENVIOS_TEMP = f"CREATE TEMP TABLE IF NOT EXISTS {_ENVIOS_COLUMNAS} ON COMMIT DROP"

# The manual fixes of the sales por fuera, which the same source reads to respect a cost typed by a user.
_FIXES_COLUMNAS = (
    "ventas_fuera_linea_overrides (id SERIAL PRIMARY KEY, origen VARCHAR(10), empresa VARCHAR(200), tipo VARCHAR(2), "
    "letra VARCHAR(1), punto_venta INTEGER, numero INTEGER, renglon INTEGER, costo_unitario NUMERIC(18, 6))"
)
VENTAS_FUERA_FIXES = f"CREATE TABLE IF NOT EXISTS {_FIXES_COLUMNAS}"
VENTAS_FUERA_FIXES_TEMP = f"CREATE TEMP TABLE IF NOT EXISTS {_FIXES_COLUMNAS} ON COMMIT DROP"


_CREDIT_NOTE_STAND_INS = (
    "CREATE TABLE IF NOT EXISTS tb_commercial_transactions (ct_transaction BIGINT PRIMARY KEY, ct_date TIMESTAMP)",
    "CREATE TABLE IF NOT EXISTS tb_item_transactions (it_transaction BIGINT PRIMARY KEY, ct_transaction BIGINT, "
    "item_id INTEGER, it_qty NUMERIC, it_price NUMERIC, curr_id INTEGER)",
    "CREATE TABLE IF NOT EXISTS v_facturas_compra_vigentes (ct_transaction BIGINT PRIMARY KEY, clasificacion TEXT)",
)


@contextmanager
def throwaway_schema(
    prefix: str,
    tables: Sequence[Table],
    statements: Sequence[str] = (),
    after: Optional[Callable[[Engine], None]] = None,
) -> Iterator[Engine]:
    """Yields an engine whose `search_path` is a fresh schema holding
    `statements` (run first: stand-ins, functions) and `tables` (created from
    the ORM, with real Postgres types), then runs `after`. The schema is dropped
    with CASCADE on exit, whatever happened.

    With `combo_componentes` among `tables`, the bill of materials starts synced
    (one combo no test sells, out of the tests' product ids): sell in and sell out refuse an
    empty one (`CombosNoSincronizados`), like ML costing."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    # Worlds are composed by concatenation (`[*w.TABLES, *_EXTRA]`): a table both lists hold is created once.
    unicas: dict = {}
    for table in tables:
        unicas.setdefault(table.name, table)
    # The costo SI engine and the sell out allocator both read `costo_si_overrides` (costo-si-override): a world that
    # runs either gets the (empty) table, so no world has to list it.
    if {"costo_si_pasos", "sell_out_consumos"} & set(unicas):
        unicas.setdefault(CostoSiOverride.__table__.name, CostoSiOverride.__table__)
    # The dated costo SI reader sums a combo with the bill of materials in force on the date
    # (`combo_componentes_historial`, L0212-gbp-18): a world with the bill of materials gets the (empty) history.
    if "combo_componentes" in unicas:
        unicas.setdefault(ComboComponenteHistorial.__table__.name, ComboComponenteHistorial.__table__)
    # The bonus list reads a cost bonus's supplier credit notes (sell in amount owed S1): a world with cost bonuses
    # gets empty SQL stand-ins for the ERP transactions and the invoices view, after its own tables (a world that
    # lists the real models keeps them). Never the ORM tables here: restoring their Postgres types would leak into
    # the SQLite tests that share those Column objects.
    bonos = "sell_in_bonos_marca" in unicas
    tables = list(unicas.values())
    # An invoice bonus's item rows name their group (sell in factura items: composite FK to `sell_in_bono_grupos`), so
    # a world with the items gets the (empty) groups table right before them.
    nombres = [t.name for t in tables]
    if "sell_in_bono_items" in nombres and "sell_in_bono_grupos" not in nombres:
        tables.insert(nombres.index("sell_in_bono_items"), SellInBonoGrupo.__table__)
    _restore_pristine_pg_types(tables)
    schema = f"{prefix}_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            assert conn.execute(text("SELECT current_schema()")).scalar() == schema
            for statement in statements:
                conn.execute(text(statement))
            if any(t.name == CostoSiOverride.__table__.name for t in tables) and not any(
                t.name == "usuarios" for t in tables
            ):
                # Its `usuario_id` / `anulado_por` reference `usuarios`; most worlds stub it in `statements` already.
                conn.execute(text("CREATE TABLE IF NOT EXISTS usuarios (id INTEGER PRIMARY KEY)"))
        # One transaction per batch of tables: a world built from every model (hundreds of tables, each with its
        # indexes and sequences) in one transaction holds a lock per object and exhausts the shared lock table
        # ("out of shared memory") next to the other xdist workers.
        for inicio in range(0, len(tables), _LOTE):
            with engine.begin() as conn:
                for table in tables[inicio : inicio + _LOTE]:
                    # checkfirst: worlds built from another world's list may name a table twice (`tipo_cambio`, read
                    # by every costo SI reader since sell-in-costo-si T3 PR 5); it is created once
                    table.create(bind=conn, checkfirst=True)
        if bonos:
            with engine.begin() as conn:
                for statement in _CREDIT_NOTE_STAND_INS:
                    conn.execute(text(statement))
        if any(table.name == "combo_componentes" for table in tables):
            with engine.begin() as conn:
                conn.execute(text(SEMILLA_COMBOS))
        if after is not None:
            after(engine)
        # After `after`: a world that builds the real table there (CreateTable, no checkfirst) keeps it.
        with engine.begin() as conn:
            conn.execute(text(PRICING_CONSTANTS))
            conn.execute(text(VENTAS_FUERA_ENVIOS))
            # Not in a world as it was before the migration that creates the fixes (it adds this column too).
            con_fixes = text(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
                "AND table_name = 'ventas_fuera_operacion_lineas' AND column_name = 'override_estado'"
            )
            if conn.scalar(con_fixes):
                conn.execute(text(VENTAS_FUERA_FIXES))
        yield engine
    finally:
        engine.dispose()
        try:
            _drop_schema(admin, schema)
        finally:
            admin.dispose()


# Tables created, or dropped, per transaction (`throwaway_schema`, `_drop_schema`).
_LOTE = 25


def _drop_schema(admin: Engine, schema: str) -> None:
    """Drops `schema` a few tables per transaction, then the rest (types, functions, views) with the schema: one
    `DROP SCHEMA ... CASCADE` over hundreds of tables locks every object at once (see `_LOTE`)."""
    with admin.connect() as conn:
        tablas = [
            r[0]
            for r in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = :s ORDER BY tablename"), {"s": schema}
            )
        ]
        for inicio in range(0, len(tablas), _LOTE):
            lote = ", ".join(f'{schema}."{t}"' for t in tablas[inicio : inicio + _LOTE])
            conn.execute(text(f"DROP TABLE IF EXISTS {lote} CASCADE"))
        conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
