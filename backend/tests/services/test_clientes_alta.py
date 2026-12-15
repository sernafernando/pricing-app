"""The Postgres paths of the customer create flow (cargador-clientes S3, S7): the exact document search over
`regexp_replace(cust_taxnumber, '[^0-9]', '', 'g')`, and the per-document advisory lock that keeps two people from
creating the same customer in GBP at once. The SQLite paths are covered by the endpoint tests. Invented data."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import clientes_alta

pytestmark = pytest.mark.postgres


@pytest.fixture()
def pg_tablas(pg_engine):
    """A session whose `tb_customer` / `odoo_clientes` are temporary tables with the columns the search reads (they
    shadow any real table of the test database for this connection only)."""
    connection = pg_engine.connect()
    transaction = connection.begin()
    connection.execute(
        text(
            "CREATE TEMP TABLE tb_customer (comp_id int, cust_id int, cust_name varchar(500), "
            "cust_taxnumber varchar(50)) ON COMMIT DROP"
        )
    )
    connection.execute(
        text(
            "CREATE TEMP TABLE odoo_clientes (pricing_cust_id int, nombre varchar(500), documento varchar(20)) "
            "ON COMMIT DROP"
        )
    )
    session = Session(bind=connection)
    yield session
    session.close()
    transaction.rollback()
    connection.close()


def test_postgres_search_matches_the_document_digits_exactly(pg_tablas) -> None:
    pg_tablas.execute(
        text(
            "INSERT INTO tb_customer VALUES (1, 10, 'CON GUIONES', '20-12345678-9'), (1, 11, 'CON PUNTOS', "
            "'20.12345678.9'), (2, 12, 'OTRA EMPRESA', '20123456789'), (1, 13, 'MAS LARGO', '20-12345678-90'), "
            "(1, 14, 'SIN DOC', NULL)"
        )
    )
    pg_tablas.execute(text("INSERT INTO odoo_clientes VALUES (10, 'En Pricing', '20123456789'), (30, 'Otro', '1')"))

    existentes = clientes_alta.buscar(pg_tablas, "20 12345678 9")

    assert existentes == [
        {"cust_id": 10, "nombre": "En Pricing", "documento": "20123456789"},
        {"cust_id": 11, "nombre": "CON PUNTOS", "documento": "20123456789"},
    ]


def test_a_second_create_of_the_same_document_does_not_get_the_lock(pg_engine) -> None:
    with pg_engine.connect() as primera, pg_engine.connect() as segunda:
        with Session(bind=primera) as uno, Session(bind=segunda) as dos:
            assert clientes_alta.tomar_bloqueo(uno, "20123456789") is True
            assert clientes_alta.tomar_bloqueo(dos, "20123456789") is False
            # Another document is not blocked.
            assert clientes_alta.tomar_bloqueo(dos, "27999999990") is True
            uno.rollback()
            # The first transaction ended: its lock is gone.
            assert clientes_alta.tomar_bloqueo(dos, "20123456789") is True
            dos.rollback()
