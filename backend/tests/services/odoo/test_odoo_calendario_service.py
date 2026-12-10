"""Pure mapping of the calendar proxy (study §8.3): times, descriptions, domain and values sent to Odoo."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.odoo import calendario

BA = timezone(timedelta(hours=-3))


def test_times_go_to_odoo_as_naive_utc_and_come_back_aware() -> None:
    assert calendario.a_odoo(datetime(2026, 12, 2, 22, 30, tzinfo=BA)) == "2026-12-03 01:30:00"
    assert calendario.desde_odoo("2026-12-03 01:30:00") == datetime(2026, 12, 3, 1, 30, tzinfo=timezone.utc)
    assert calendario.desde_odoo(False) is None


def test_plain_text_is_escaped_to_html_and_html_is_stripped_back_to_text() -> None:
    html = calendario.texto_a_html('Traer <lista> & "precios"\nmañana')

    assert html == "Traer &lt;lista&gt; &amp; &quot;precios&quot;<br>mañana"
    assert calendario.html_a_texto(html) == 'Traer <lista> & "precios"\nmañana'
    assert calendario.html_a_texto("<p>uno</p><p>dos</p>") == "uno\ndos"
    assert calendario.html_a_texto(False) is None
    assert calendario.html_a_texto("<p><br></p>") is None


def test_the_domain_names_partners_and_customer_only_when_asked() -> None:
    desde = datetime(2026, 12, 1, tzinfo=BA)
    hasta = datetime(2026, 12, 8, tzinfo=BA)

    assert calendario.dominio_eventos(desde, hasta, None, None) == [
        ("start", "<", "2026-12-08 03:00:00"),
        ("stop", ">", "2026-12-01 03:00:00"),
    ]
    assert calendario.dominio_eventos(desde, hasta, [141], 5)[2:] == [
        ("partner_ids", "in", [141]),
        ("pricing_cust_id", "=", 5),
    ]


def test_values_map_only_the_fields_sent_and_clear_optional_ones_with_false() -> None:
    assert calendario.valores_evento({"inicio": datetime(2026, 12, 2, 10, tzinfo=BA)}, None) == {
        "start": "2026-12-02 13:00:00"
    }
    assert calendario.valores_evento(
        {"ubicacion": None, "descripcion": None, "cust_id": None, "ref": None, "privado": False}, [141]
    ) == {
        "location": False,
        "description": False,
        "pricing_cust_id": False,
        "pricing_ref": False,
        "privacy": "public",
        "partner_ids": [(6, 0, [141])],
    }
