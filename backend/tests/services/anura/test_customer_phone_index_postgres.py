"""Finding a customer by phone through the indexes of migration `20270228_customer_phone_index`: the same customers a scan
of every row finds, whatever way the phone is written. Every phone here is invented."""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path
from typing import Iterator

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.models.cliente_contacto import ClienteContacto
from app.models.tb_customer import TBCustomer
from app.services import telefonos
from app.services.anura import registro
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

REVISION = "20270228_customer_phone_index"
NOMBRES = {"ix_tb_customer_phone1_last_6", "ix_tb_customer_cellphone_last_6", "ix_tb_customer_several_phones"}
NUMERO = "3510000004"
# (cust_phone1, cust_cellphone), one customer each.
CAMPOS = [
    ("351 000-0004", None),
    (None, "+54 9 351 000 0004"),
    ("0351 15 000-0004", None),
    ("(0351) 000.0004", "11 2222-3333"),
    ("351-0000004 / 11 2222-3333", None),
    ("11 2222-3333 / 351-0000004", None),
    (None, "3510000004;1122223333"),
    (None, "3510000004 y 1122223333"),
    (None, "3510000004\u00a0O\u00a01122223333"),
    ("3510000004, 1122223333 | 1144445555", None),
    ("Ana 3510000004", None),
    ("3510000004 int 22", None),  # one phone with more digits: another number
    ("11 1000-0004", None),  # the same last 6 digits, another number
    ("000004", None),
    ("", ""),
    (None, None),
]


def _modulo():
    ruta = Path(__file__).parents[3] / "alembic" / "versions" / f"{REVISION}.py"
    spec = importlib.util.spec_from_file_location(f"{REVISION}_migration", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _paso(engine: Engine, paso: str) -> None:
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with ctx.begin_transaction(), Operations.context(ctx):
            getattr(_modulo(), paso)()


def _indices(engine: Engine) -> dict[str, str]:
    sql = """SELECT c.relname, pg_get_indexdef(c.oid) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
             WHERE i.indrelid = 'tb_customer'::regclass AND i.indisvalid AND c.relname = ANY(:nombres)"""
    with engine.connect() as conn:
        return dict(conn.execute(text(sql), {"nombres": sorted(NOMBRES)}).tuples().all())


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("customer_phone", [TBCustomer.__table__]) as engine:
        with engine.begin() as conn:  # the reader's columns only: the real table needs the users
            conn.execute(
                text(
                    "CREATE TABLE clientes_contactos (id serial PRIMARY KEY, cust_id integer NOT NULL, "
                    "tipo varchar(16) NOT NULL, valor varchar(200) NOT NULL, borrado_at timestamptz)"
                )
            )
        yield engine


@pytest.fixture()
def db(pg: Engine) -> Iterator[Session]:
    with Session(pg) as sesion:
        for cust_id, (phone1, cell) in enumerate(CAMPOS, start=1):
            sesion.add(
                TBCustomer(comp_id=1, cust_id=cust_id, cust_name=f"C{cust_id}", cust_phone1=phone1, cust_cellphone=cell)
            )
        sesion.flush()
        yield sesion
        sesion.rollback()


def _ids(db: Session, numero: str) -> list[int]:
    return [c["cust_id"] for c in registro.clientes_de(db, [numero]).get(numero, [])]


def test_every_written_form_finds_the_same_customers_as_reading_them_all(db: Session) -> None:
    for numero in (NUMERO, "1122223333", "1144445555", "1110000004"):
        leyendo_todos = [
            i for i, campos in enumerate(CAMPOS, start=1) if any(numero in telefonos.numeros(campo) for campo in campos)
        ]
        assert leyendo_todos and _ids(db, numero) == leyendo_todos, numero
    assert _ids(db, NUMERO) == list(range(1, 12))


def test_a_new_separator_of_phones_must_reach_the_index_too() -> None:
    """`SEVERAL_PHONES` and its index repeat these: with another one here, a phone before it would not be found."""
    assert telefonos._SEPARADORES.pattern == r"[/;,|]|\s+[yo]\s+"


def test_our_own_contact_still_counts(db: Session) -> None:
    db.execute(
        text("INSERT INTO clientes_contactos (cust_id, tipo, valor) VALUES (15, 'telefono', '+54 9 351 000-0004')")
    )
    assert ClienteContacto.__tablename__ == "clientes_contactos"
    assert _ids(db, NUMERO)[-1] == 15


def test_the_search_goes_through_the_three_indexes(db: Session) -> None:
    db.execute(text("SET LOCAL enable_seqscan = off"))
    consulta = select(TBCustomer.cust_id).where(registro._gbp_con(db, {NUMERO}, registro._patron(NUMERO)))
    sql = str(consulta.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    plan = "\n".join(db.connection().exec_driver_sql(f"EXPLAIN {sql}").scalars())
    assert "Seq Scan" not in plan
    assert all(nombre in plan for nombre in NOMBRES), plan


def test_the_migration_builds_the_models_indexes_again_and_drops_them(pg: Engine) -> None:
    del_modelo = _indices(pg)
    assert set(del_modelo) == NOMBRES
    _paso(pg, "downgrade")
    assert _indices(pg) == {}
    _paso(pg, "upgrade")
    assert _indices(pg) == del_modelo
    with pg.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:  # as a cancelled build leaves it
        conn.execute(
            text("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'ix_tb_customer_phone1_last_6'::regclass")
        )
    assert "ix_tb_customer_phone1_last_6" not in _indices(pg)
    _paso(pg, "upgrade")
    assert _indices(pg) == del_modelo


def test_the_migration_waits_for_a_long_read_of_another_table(pg: Engine) -> None:
    """A CONCURRENTLY build waits for every older snapshot of the database: a 5 s `lock_timeout` cut it (menu, 30/12)."""
    del_modelo = _indices(pg)
    _paso(pg, "downgrade")
    leyendo = threading.Event()

    def leer() -> None:
        with pg.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            conn.execute(text("SELECT count(*) FROM clientes_contactos"))
            leyendo.set()
            conn.execute(text("SELECT pg_sleep(6)"))

    lectura = threading.Thread(target=leer)
    lectura.start()
    try:
        assert leyendo.wait(5)
        _paso(pg, "upgrade")
    finally:
        lectura.join()
    assert _indices(pg) == del_modelo
