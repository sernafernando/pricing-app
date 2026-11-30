"""tn-ventas-directo L60b (design §8): each TN order's customer is linked to our customer (`tb_customer`, the GBP
mirror) by document, then CUIT<->DNI, then email, then phone; an ambiguous key links nothing; a link is never
overwritten; `tb_customer` is never written, and TN values only fill what GBP has empty, in `cliente_datos_tn`."""

# ruff: noqa: F811 -- the fixture is imported and used by name

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import tn_clientes_match
from app.services.tn_clientes_match import doc_key, email_key, phone_key, reporte_vinculos, vincular_clientes
from app.services.tn_orders_ingestion import upsert_orders
from tests.services.tn_orders_pg import cliente, tn_order, tn_orders_pg  # noqa: F401

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def test_documents_normalize_to_cuit_or_dni_digits_only() -> None:
    assert doc_key("20-12345678-3") == ("cuit", "20123456783")
    assert doc_key("12.345.678") == ("dni", "12345678")
    assert doc_key("0012345678") is None  # 10 digits: neither
    assert doc_key("0 1234567") == ("dni", "1234567")
    assert doc_key(None) is None and doc_key("pasaporte AB") is None


def test_emails_lowercase_and_phones_keep_the_last_ten_digits() -> None:
    assert email_key("  Cliente@Example.INVALID ") == "cliente@example.invalid"
    assert email_key("sin-arroba") is None
    assert phone_key("+54 9 11 1234-5678") == "1112345678"
    assert phone_key("011 1234-5678") == "1112345678"
    assert phone_key("1234") is None


def _ingest(engine, *orders: dict) -> None:
    with Session(engine) as db:
        upsert_orders(db, list(orders), source="poll")
        db.commit()


def _match(engine, now: datetime = NOW) -> dict[str, int]:
    with Session(engine) as db:
        counters = vincular_clientes(db, now=now)
        db.commit()
    return counters


def _links(engine) -> dict[int, tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT tn_order_id, cliente_id, cliente_match_source, cliente_match_confidence FROM tn_orders")
        )
        return {r[0]: (r[1], r[2], r[3]) for r in rows}


def _order(order_id: int, **fields) -> dict:
    base = {
        "contact_identification": None,
        "contact_email": None,
        "contact_phone": None,
        "customer": {"id": order_id},
        "shipping_address": None,
    }
    return tn_order(id=order_id, number=order_id, **{**base, **fields})


pytestmark_pg = pytest.mark.postgres


@pytestmark_pg
def test_each_method_links_with_its_source_and_confidence(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678")
        cliente(conn, 2, cust_taxnumber="20-22333444-5")
        cliente(conn, 3, cust_taxnumber="33444555")
        cliente(conn, 4, cust_taxnumber="27-44555666-1")
        cliente(conn, 5, cust_email="Correo@Example.invalid")
        cliente(conn, 6, cust_cellphone="11 5555-6666")
    _ingest(
        tn_orders_pg,
        _order(1, contact_identification="12.345.678"),
        _order(2, contact_identification="20223334445"),
        _order(3, contact_identification="20-33444555-9"),  # TN CUIT -> GBP DNI
        _order(4, contact_identification="44555666"),  # TN DNI -> GBP CUIT
        _order(5, contact_identification="99999999", contact_email="correo@example.INVALID"),
        _order(6, contact_phone="+54 9 11 5555 6666"),
        _order(7, contact_identification="88888888"),
    )

    counters = _match(tn_orders_pg)

    assert _links(tn_orders_pg) == {
        1: (1, "doc", Decimal("1.00")),
        2: (2, "doc", Decimal("1.00")),
        3: (3, "doc_cuit_dni", Decimal("0.90")),
        4: (4, "doc_cuit_dni", Decimal("0.90")),
        5: (5, "email", Decimal("0.80")),
        6: (6, "phone", Decimal("0.60")),
        7: (None, "none", None),
    }
    assert counters["revisadas"] == 7 and counters["none"] == 1 and counters["doc"] == 2


@pytestmark_pg
def test_an_ambiguous_key_links_nothing_and_does_not_fall_through(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678")
        cliente(conn, 2, cust_taxnumber="12.345.678")
        cliente(conn, 3, cust_email="unico@example.invalid")
    _ingest(tn_orders_pg, _order(1, contact_identification="12345678", contact_email="unico@example.invalid"))

    counters = _match(tn_orders_pg)

    assert _links(tn_orders_pg)[1] == (None, "ambiguo", None)
    assert counters["ambiguo"] == 1


@pytestmark_pg
def test_a_link_is_never_overwritten_and_tb_customer_is_never_written(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678", cust_email=None, cust_phone1=None, cust_address=None)
    _ingest(tn_orders_pg, _order(1, contact_identification="12345678", contact_email="nuevo@example.invalid"))
    with tn_orders_pg.connect() as conn:
        before = [tuple(r) for r in conn.execute(text("SELECT * FROM tb_customer ORDER BY cust_id"))]
    _match(tn_orders_pg)
    with tn_orders_pg.begin() as conn:
        cliente(conn, 2, cust_taxnumber="12345678")  # now the document is ambiguous

    _match(tn_orders_pg, now=NOW + timedelta(days=2))

    assert _links(tn_orders_pg)[1] == (1, "doc", Decimal("1.00"))
    with tn_orders_pg.connect() as conn:
        after = [tuple(r) for r in conn.execute(text("SELECT * FROM tb_customer WHERE cust_id = 1"))]
    assert after == before


@pytestmark_pg
def test_tn_values_fill_only_what_gbp_has_empty_with_source_and_date(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678", cust_email="ya@example.invalid", cust_phone1=None, cust_address="")
    _ingest(
        tn_orders_pg,
        _order(
            1,
            contact_identification="12345678",
            contact_email="otro@example.invalid",
            contact_phone="11 4444-5555",
            shipping_address={"address": "Calle Inventada", "number": "123", "city": "CABA", "zipcode": "1000"},
        ),
    )

    counters = _match(tn_orders_pg)
    _match(tn_orders_pg, now=NOW + timedelta(days=2))  # idempotent

    with tn_orders_pg.connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                text("SELECT cust_id, campo, valor, tn_order_id, observado_at FROM cliente_datos_tn ORDER BY campo")
            ).mappings()
        ]
    assert [(r["cust_id"], r["campo"], r["valor"], r["tn_order_id"]) for r in rows] == [
        (1, "direccion", "Calle Inventada 123, CABA (1000)", 1),
        (1, "telefono", "11 4444-5555", 1),
    ]
    assert all(r["observado_at"] == datetime(2026, 11, 29, 14, 3, 44, tzinfo=UTC) for r in rows)
    assert counters["datos_tn_nuevos"] == 2


@pytestmark_pg
def test_unlinked_orders_are_retried_after_a_day_when_the_customer_appears(tn_orders_pg) -> None:
    _ingest(tn_orders_pg, _order(1, contact_identification="12345678"))
    _match(tn_orders_pg)
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678")

    same_day = _match(tn_orders_pg, now=NOW + timedelta(hours=1))
    next_day = _match(tn_orders_pg, now=NOW + timedelta(days=1, minutes=1))

    assert same_day["revisadas"] == 0
    assert next_day["revisadas"] == 1
    assert _links(tn_orders_pg)[1] == (1, "doc", Decimal("1.00"))


@pytestmark_pg
def test_the_same_tn_value_from_two_orders_is_stored_once_with_the_first_date(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678")
    _ingest(
        tn_orders_pg,
        _order(
            2, contact_identification="12345678", contact_phone="11 4444-5555", created_at="2026-11-30T10:00:00+0000"
        ),
        _order(
            1, contact_identification="12345678", contact_phone="11 4444-5555", created_at="2026-11-20T10:00:00+0000"
        ),
    )

    _match(tn_orders_pg)

    with tn_orders_pg.connect() as conn:
        rows = conn.execute(
            text("SELECT tn_order_id, observado_at FROM cliente_datos_tn WHERE campo = 'telefono'")
        ).all()
    assert [tuple(r) for r in rows] == [(1, datetime(2026, 11, 20, 10, tzinfo=UTC))]


@pytestmark_pg
def test_a_tn_email_is_stored_trimmed_and_lowercased(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678", cust_email="  ")
    _ingest(tn_orders_pg, _order(1, contact_identification="12345678", contact_email="  Otro@Example.INVALID "))

    _match(tn_orders_pg)

    with tn_orders_pg.connect() as conn:
        assert conn.execute(text("SELECT valor FROM cliente_datos_tn WHERE campo = 'email'")).scalar_one() == (
            "otro@example.invalid"
        )


@pytestmark_pg
def test_gbp_documents_match_in_their_stored_formats(tn_orders_pg) -> None:
    """The candidate query looks `tb_customer.cust_taxnumber` up by its index, so it asks for each document in the
    formats GBP stores: digits, CUIT with dashes, DNI with dots or leading zeros."""
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="012345678")
        cliente(conn, 2, cust_taxnumber="22.333.444")
        cliente(conn, 3, cust_taxnumber="20-33444555-9")
        cliente(conn, 4, cust_taxnumber="27445556661")
    _ingest(
        tn_orders_pg,
        _order(1, contact_identification="12345678"),
        _order(2, contact_identification="22333444"),
        _order(3, contact_identification="20334445559"),
        _order(4, contact_identification="44555666"),  # TN DNI -> GBP CUIT without dashes
    )

    _match(tn_orders_pg)

    assert {k: v[:2] for k, v in _links(tn_orders_pg).items()} == {
        1: (1, "doc"),
        2: (2, "doc"),
        3: (3, "doc"),
        4: (4, "doc_cuit_dni"),
    }


@pytestmark_pg
def test_the_report_counts_orders_by_source_and_linked_inactive_customers(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678")
        cliente(conn, 2, cust_taxnumber="22333444", cust_inactive=True)
        cliente(conn, 3, cust_taxnumber="33444555")
        cliente(conn, 4, cust_taxnumber="33444555")
    _ingest(
        tn_orders_pg,
        _order(1, contact_identification="12345678"),
        _order(2, contact_identification="12345678"),
        _order(3, contact_identification="22333444"),
        _order(4, contact_identification="33444555"),
        _order(5, contact_identification="99999999"),
    )
    _match(tn_orders_pg)
    _ingest(tn_orders_pg, _order(6, contact_identification="12345678"))

    with Session(tn_orders_pg) as db:
        assert reporte_vinculos(db) == {
            "ordenes": 6,
            "sin_intentar": 1,
            "por_fuente": {"doc": 3, "doc_cuit_dni": 0, "email": 0, "phone": 0, "none": 1, "ambiguo": 1, "error": 0},
            "clientes_vinculados": 2,
            "clientes_inactivos": 1,
            "ordenes_cliente_inactivo": 1,
        }


@pytest.mark.parametrize("value", ["000000", "00000000000", "20-00000000-1"])
def test_an_all_zero_document_is_not_a_document(value: str) -> None:
    assert doc_key(value) is None


@pytestmark_pg
def test_all_zero_documents_fall_through_to_email(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_email="a@example.invalid")
        cliente(conn, 2, cust_email="b@example.invalid")
        cliente(conn, 3, cust_email="c@example.invalid")
    _ingest(
        tn_orders_pg,
        _order(1, contact_identification="000000", contact_email="a@example.invalid"),
        _order(2, contact_identification="00000000000", contact_email="b@example.invalid"),
        _order(3, contact_identification="20-00000000-1", contact_email="c@example.invalid"),
    )

    _match(tn_orders_pg)

    assert {k: v[:2] for k, v in _links(tn_orders_pg).items()} == {1: (1, "email"), 2: (2, "email"), 3: (3, "email")}


@pytestmark_pg
def test_one_failing_order_never_stops_the_batch(tn_orders_pg, monkeypatch: pytest.MonkeyPatch) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678")
    _ingest(
        tn_orders_pg,
        _order(1, contact_identification="12345678"),
        _order(2, contact_identification="99.999.999"),
    )
    real = tn_clientes_match._tn_keys

    def poison(order: dict) -> dict:
        if order["tn_order_id"] == 2:
            raise ValueError("payload raro")
        return real(order)

    monkeypatch.setattr(tn_clientes_match, "_tn_keys", poison)

    counters = _match(tn_orders_pg)

    assert counters["error"] == 1 and counters["doc"] == 1
    assert _links(tn_orders_pg) == {1: (1, "doc", Decimal("1.00")), 2: (None, "error", None)}
    # Retried once a day like the other unlinked orders, not on every run.
    assert _match(tn_orders_pg, now=NOW + timedelta(hours=1))["revisadas"] == 0


def test_numbers_typed_as_json_numbers_are_read_as_text() -> None:
    assert doc_key(12345678) == ("dni", "12345678")
    assert phone_key(1144445555) == "1144445555"
    assert doc_key(True) is None and phone_key({"n": 1}) is None


@pytestmark_pg
def test_a_matched_order_with_numeric_tn_fields_keeps_its_link_and_data(tn_orders_pg) -> None:
    with tn_orders_pg.begin() as conn:
        cliente(conn, 1, cust_taxnumber="12345678")
    _ingest(tn_orders_pg, _order(1, customer={"id": 1, "identification": 12345678, "phone": 1144445555}))

    counters = _match(tn_orders_pg)

    assert counters["error"] == 0
    assert _links(tn_orders_pg)[1] == (1, "doc", Decimal("1.00"))
    with tn_orders_pg.connect() as conn:
        assert conn.execute(text("SELECT valor FROM cliente_datos_tn WHERE campo = 'telefono'")).scalar_one() == (
            "1144445555"
        )
