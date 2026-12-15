"""The Postgres paths of the customer create flow (cargador-clientes S3, S7): the exact document search over
`regexp_replace(cust_taxnumber, '[^0-9]', '', 'g')`, and the per-document claim row that keeps two people from
creating the same customer in GBP at once (S12: a committed row, no lock held through the GBP call). The SQLite
paths are covered by the endpoint tests. Invented data."""

from __future__ import annotations

import threading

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


# A stand-in of `clientes_altas_en_curso` (no FK: the test database has no `usuarios`), shared by every connection.
_TABLA_RECLAMOS = (
    "CREATE TABLE clientes_altas_en_curso (documento varchar(20) PRIMARY KEY, estado varchar(10) NOT NULL, "
    "datos json NOT NULL, creado_por_usuario_id int, creado_el timestamptz NOT NULL DEFAULT now(), "
    "actualizado_el timestamptz NOT NULL DEFAULT now(), intentos int NOT NULL DEFAULT 0, "
    "proximo_intento_el timestamptz, ultimo_error varchar(300))"
)


@pytest.fixture()
def pg_reclamos(pg_engine):
    with pg_engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS clientes_altas_en_curso"))
        conn.execute(text(_TABLA_RECLAMOS))
    yield pg_engine
    with pg_engine.begin() as conn:
        conn.execute(text("DROP TABLE clientes_altas_en_curso"))


def _alta(documento: str = "20123456789") -> clientes_alta.AltaValida:
    return clientes_alta.AltaValida(
        documento_tipo="CUIT",
        documento=documento,
        nombre="Cliente Inventado",
        condicion_fiscal_id=1,
        condicion_fiscal="IVA Responsable Inscripto",
        direccion=None,
        localidad=None,
        codigo_postal=None,
        provincia_id=None,
        provincia=None,
        telefono=None,
        email=None,
    )


def test_two_racing_creates_of_the_same_document_get_one_claim(pg_reclamos) -> None:
    """S12: exactly one of two simultaneous creates claims the document; the other answers 409 `alta_en_curso`.
    The winner holds no transaction afterwards (no lock pins its connection through the GBP call)."""
    barrera = threading.Barrier(2)
    resultados: list[object] = []
    abiertas: list[bool] = []

    def crear() -> None:
        with Session(bind=pg_reclamos) as sesion:
            barrera.wait()
            try:
                clientes_alta.reclamar(sesion, _alta(), None)
                resultados.append("reclamado")
                abiertas.append(sesion.in_transaction())
            except clientes_alta.AltaError as error:
                resultados.append((error.status, error.codigo))

    hilos = [threading.Thread(target=crear) for _ in range(2)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=30)

    assert sorted(resultados, key=str) == sorted(["reclamado", (409, "alta_en_curso")], key=str)
    assert abiertas == [False]
    with pg_reclamos.connect() as conn:
        assert conn.execute(text("SELECT documento, estado FROM clientes_altas_en_curso")).all() == [
            ("20123456789", "en_curso")
        ]
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                )
            ).scalar_one()
            == 0
        )
    # Another document is not blocked.
    with Session(bind=pg_reclamos) as sesion:
        clientes_alta.reclamar(sesion, _alta("27999999990"), None)
