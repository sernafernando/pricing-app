"""A customer's calls and last contact (anura-etapa1 S2, S3).

A call belongs to a customer when its outside number is one of the customer's phones, normalized like the WhatsApp
linking: GBP's `cust_phone1` / `cust_cellphone` (multi-number fields split) and our own contacts (#2456) when that
table exists. A phone matches only on its exact normalized digits, never a suffix. The last contact combines the
calls and the WhatsApp chats with the same phones."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.anura import AnuraCuenta, AnuraLlamada
from app.models.tb_customer import TBCustomer
from app.services.anura import contacto_cliente
from tests.services.sell._schema import throwaway_schema

# Stand-ins with the columns this reader uses of the tables #2456 (contacts) and #2448 (WhatsApp) create.
CONTACTOS = """CREATE TABLE clientes_contactos (
    id serial PRIMARY KEY, cust_id integer NOT NULL, tipo varchar(16) NOT NULL, valor varchar(200) NOT NULL,
    valor_normalizado varchar(200) NOT NULL, fuente varchar(16) NOT NULL, borrado_at timestamptz)"""
CHATS = """CREATE TABLE whatsapp_chats (
    id bigserial PRIMARY KEY, phone_id integer, peer_phone varchar(20), is_group boolean NOT NULL,
    last_message_at timestamptz)"""
# The familiar numbers (whatsapp-familiar-plan F1): the reader always leaves their chats out.
FAMILIARES = "CREATE TABLE whatsapp_familiares (id serial PRIMARY KEY, phone_id integer, numero varchar(20))"

HOY = date(2026, 12, 3)


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    tablas = [TBCustomer.__table__, AnuraLlamada.__table__, AnuraCuenta.__table__]
    with throwaway_schema("anura_contacto", tablas) as engine:
        with engine.begin() as conn:  # who holds each extension: nobody here
            conn.execute(text("CREATE TABLE rrhh_empleados (id integer, nombre text, apellido text)"))
            conn.execute(text("CREATE TABLE rrhh_empleado_internos (empleado_id integer, anura_cuenta_id bigint)"))
        yield engine


@pytest.fixture(autouse=True)
def _clean(pg: Engine) -> Iterator[None]:
    yield
    with pg.begin() as conn:
        conn.execute(text("TRUNCATE tb_customer, anura_llamadas"))
        conn.execute(text("DROP TABLE IF EXISTS clientes_contactos, whatsapp_chats, whatsapp_familiares"))


def _run(pg: Engine, sql: str, **params) -> None:
    with pg.begin() as conn:
        conn.execute(text(sql), params)


def _cliente(pg: Engine, cust_id: int, phone1: str | None = None, cell: str | None = None) -> None:
    _run(
        pg,
        "INSERT INTO tb_customer (comp_id, cust_id, cust_phone1, cust_cellphone) VALUES (1, :c, :p, :m)",
        c=cust_id,
        p=phone1,
        m=cell,
    )


def _llamada(pg: Engine, anura_id: int, numero: str | None, fecha: datetime, **extra) -> None:
    row = {
        "direccion": "IN",
        "estado": "ANSWERED",
        "duracion_seg": 60,
        "segundos_facturados": 50,
        "cuenta_nombre": "Interno 201",
        "grabada": True,
    }
    row.update(extra)
    _run(
        pg,
        "INSERT INTO anura_llamadas (anura_id, fecha, numero_externo, direccion, estado, duracion_seg,"
        " segundos_facturados, cuenta_nombre, grabada) VALUES (:a, :f, :n, :direccion, :estado, :duracion_seg,"
        " :segundos_facturados, :cuenta_nombre, :grabada)",
        a=anura_id,
        f=fecha,
        n=numero,
        **row,
    )


def _leer(pg: Engine, cust_id: int) -> contacto_cliente.ContactoCliente:
    with Session(pg) as db:
        return contacto_cliente.contacto(db, cust_id, hoy=HOY)


@pytest.mark.postgres
def test_the_calls_of_every_phone_of_the_customer_newest_first(pg: Engine) -> None:
    _cliente(pg, 100, phone1="+54 9 11 2345-6789 / 4321-0000", cell="(0351) 15-456-7890")
    _cliente(pg, 200, phone1="1199998888")
    _llamada(pg, 1, "1123456789", datetime(2026, 12, 1, 13, 0, tzinfo=UTC))
    _llamada(
        pg,
        2,
        "43210000",
        datetime(2026, 12, 2, 13, 0, tzinfo=UTC),
        direccion="OUT",
        estado="NO ANSWER",
        segundos_facturados=0,
        grabada=False,
    )
    _llamada(pg, 3, "3514567890", datetime(2026, 12, 2, 14, 0, tzinfo=UTC))  # the 0351 15 phone, as Anura sends it
    _llamada(pg, 4, "1199998888", datetime(2026, 12, 2, 15, 0, tzinfo=UTC))  # another customer
    _llamada(pg, 6, "1154567890", datetime(2026, 12, 2, 16, 0, tzinfo=UTC))  # same last 8 as the 0351 15 phone: not it
    _llamada(pg, 5, None, datetime(2026, 12, 2, 16, 0, tzinfo=UTC))  # internal

    got = _leer(pg, 100)

    assert [c.anura_id for c in got.llamadas] == [3, 2, 1]
    saliente = got.llamadas[1]
    assert (saliente.entrante, saliente.atendida, saliente.grabada) == (False, False, False)
    assert (got.llamadas[2].entrante, got.llamadas[2].atendida, got.llamadas[2].duracion_seg) == (True, True, 50)
    assert got.llamadas[2].quien == "Interno 201"
    assert got.ultimo_contacto == datetime(2026, 12, 2, 14, 0, tzinfo=UTC)
    assert (got.ultimo_contacto_canal, got.dias_sin_contacto) == ("llamada", 1)


@pytest.mark.postgres
def test_a_ten_digit_phone_never_matches_another_area_by_its_last_eight(pg: Engine) -> None:
    _cliente(pg, 100, phone1="1123456789")
    _llamada(pg, 1, "3523456789", datetime(2026, 12, 1, 13, 0, tzinfo=UTC))

    assert _leer(pg, 100).llamadas == []


@pytest.mark.postgres
def test_a_phone_matches_only_its_exact_normalized_digits_never_a_suffix(pg: Engine) -> None:
    # gbs note 4 on #2457: an 8-digit local must not link a 10-digit number of any area that ends the same.
    _cliente(pg, 100, phone1="4321-0000")
    _llamada(pg, 1, "1143210000", datetime(2026, 12, 1, 13, 0, tzinfo=UTC))
    _llamada(pg, 2, "2214321000", datetime(2026, 12, 1, 14, 0, tzinfo=UTC))
    _run(pg, CHATS)
    _run(pg, FAMILIARES)
    _run(
        pg,
        "INSERT INTO whatsapp_chats (peer_phone, is_group, last_message_at) VALUES"
        " ('5491143210000', false, '2026-12-01T15:00:00Z')",
    )

    got = _leer(pg, 100)

    assert got.llamadas == []
    assert got.ultimo_contacto is None


@pytest.mark.postgres
def test_another_company_with_the_same_cust_id_never_adds_its_phones(pg: Engine) -> None:
    # The GBP mirror holds several companies: only ours (cliente_contacto.COMP_ID) is the board's customer.
    _cliente(pg, 100, phone1="1123456789")
    _run(pg, "INSERT INTO tb_customer (comp_id, cust_id, cust_phone1) VALUES (2, 100, '1177776666')")
    _llamada(pg, 1, "1123456789", datetime(2026, 12, 1, 13, 0, tzinfo=UTC))
    _llamada(pg, 2, "1177776666", datetime(2026, 12, 1, 14, 0, tzinfo=UTC))

    assert [c.anura_id for c in _leer(pg, 100).llamadas] == [1]


@pytest.mark.postgres
def test_our_own_contacts_link_calls_when_the_table_exists_and_removed_ones_do_not(pg: Engine) -> None:
    _cliente(pg, 100)
    _llamada(pg, 1, "1177776666", datetime(2026, 12, 1, 13, 0, tzinfo=UTC))
    _llamada(pg, 2, "1155554444", datetime(2026, 12, 1, 14, 0, tzinfo=UTC))
    assert _leer(pg, 100).llamadas == []

    _run(pg, CONTACTOS)
    _run(
        pg,
        "INSERT INTO clientes_contactos (cust_id, tipo, valor, valor_normalizado, fuente, borrado_at) VALUES"
        " (100, 'telefono', '11 7777-6666', '1177776666', 'manual', NULL),"
        " (100, 'telefono', '11 5555-4444', '1155554444', 'manual', now()),"
        " (100, 'email', 'a@b.c', 'a@b.c', 'manual', NULL)",
    )

    assert [c.anura_id for c in _leer(pg, 100).llamadas] == [1]


@pytest.mark.postgres
def test_the_last_contact_combines_calls_and_whatsapp_chats_with_the_same_phones(pg: Engine) -> None:
    _cliente(pg, 100, cell="11 2345-6789")
    _llamada(pg, 1, "1123456789", datetime(2026, 11, 20, 13, 0, tzinfo=UTC))
    _run(pg, CHATS)
    _run(pg, FAMILIARES)
    _run(
        pg,
        "INSERT INTO whatsapp_chats (peer_phone, is_group, last_message_at) VALUES"
        " ('5491123456789', false, '2026-11-28 15:00+00'), ('5491123456789', true, '2026-12-02 15:00+00'),"
        " ('5491199998888', false, '2026-12-02 15:00+00')",
    )

    got = _leer(pg, 100)

    assert got.ultimo_contacto == datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
    assert (got.ultimo_contacto_canal, got.dias_sin_contacto) == ("whatsapp", 5)


@pytest.mark.postgres
def test_a_customer_without_phones_or_contact_has_nothing(pg: Engine) -> None:
    _cliente(pg, 100)
    _llamada(pg, 1, "1123456789", datetime(2026, 12, 1, 13, 0, tzinfo=UTC))

    got = _leer(pg, 100)
    assert (got.llamadas, got.ultimo_contacto, got.ultimo_contacto_canal, got.dias_sin_contacto) == (
        [],
        None,
        None,
        None,
    )
