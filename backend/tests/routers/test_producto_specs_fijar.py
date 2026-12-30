"""Fixing one spec by hand, so the automatic load does not touch it, seeing who did it, and releasing it (owner, 30/12).

Fixing is saving by hand the value on screen: `PUT /producto-specs/{id}` with that same value.
"""

# ruff: noqa: F811 -- the fixtures are imported by name

from __future__ import annotations

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.services.producto_specs import store
from tests.routers.test_producto_specs import (  # noqa: F401
    BASE,
    a,
    editor,
    mlpub_pg,
    pg,
    preload_all,
    product,
    publication,
    read,
    reader,
)
from tests.routers.test_producto_specs_herencia import COD, notebook, put

pytestmark = pytest.mark.postgres

PANEL = "pantalla_panel"


def campo(client, headers, item_id: int, nombre: str) -> dict:
    return next(c for c in read(client, headers, item_id)["campos"] if c["campo"] == nombre)


def soltar(client, headers, item_id: int, nombre: str):
    return client.post(f"{BASE}/{item_id}/soltar", headers=headers, json={"campo": nombre})


def ml_dice(engine, mla: str, panel: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE ml_items SET raw = CAST(:r AS jsonb) WHERE item_id = :m"),
            {"m": mla, "r": f'{{"attributes": [{{"id": "DISPLAY_TYPE", "value_name": "{panel}"}}]}}'},
        )


@pytest.fixture()
def notebook_ips(pg):
    """Notebook 10, whose only ad says IPS; its GBP title says nothing of the panel."""
    with pg.begin() as conn:
        product(conn, 10, "NB SIN DATOS")
        publication(conn, "MLA1", 10, [a("DISPLAY_TYPE", "IPS")])
    preload_all(pg)
    return pg


class TestFix:
    def test_the_automatic_load_does_not_touch_a_fixed_datum_and_it_says_who_fixed_it(
        self, client, notebook_ips, editor
    ):
        antes = campo(client, editor, 10, PANEL)
        assert (antes["valor"], antes["origen"], antes["fijo"]) == ("IPS", "ml", None)

        assert put(client, editor, 10, {PANEL: "IPS"}).status_code == 200
        ml_dice(notebook_ips, "MLA1", "TN")
        preload_all(notebook_ips)

        fijo = campo(client, editor, 10, PANEL)
        assert (fijo["valor"], fijo["origen"]) == ("IPS", "manual")
        assert fijo["fijo"]["fecha"].endswith("Z") or "+00:00" in fijo["fijo"]["fecha"]
        assert fijo["fijo"]["usuario"] == "Ana"

    def test_fixing_one_datum_leaves_the_others_automatic(self, client, pg, editor):
        with pg.begin() as conn:
            product(conn, 10, "NB SIN DATOS")
            publication(conn, "MLA1", 10, [a("DISPLAY_TYPE", "IPS"), a("RAM_MEMORY_TYPE", "DDR5")])
        preload_all(pg)

        put(client, editor, 10, {PANEL: "IPS"})

        otro = campo(client, editor, 10, "ram_tipo")
        assert (otro["origen"], otro["fijo"]) == ("ml", None)

    def test_one_fixed_without_a_record_has_nobodys_name(self, client, notebook_ips, editor):
        with Session(notebook_ips) as session:  # as a script does
            store.editar(session, 10, {PANEL: "TN"}, None)
            session.commit()

        fijo = campo(client, editor, 10, PANEL)
        assert (fijo["valor"], fijo["origen"], fijo["fijo"]) == ("TN", "manual", None)

    @pytest.mark.parametrize("por", ["a person", "the automatic load"])
    def test_a_fixed_15_corrected_to_15_6_with_its_resolution_keeps_who_fixed_it(
        self, client, notebook_ips, editor, por
    ):
        put(client, editor, 10, {"pantalla_pulgadas": 15})

        if por == "a person":
            client.post(f"{BASE}/valores/pantalla_resolucion", headers=editor, json={"valor": "1920x1080"})
            assert put(client, editor, 10, {"pantalla_resolucion": "1920x1080"}).status_code == 200
        else:
            with notebook_ips.begin() as conn:
                conn.execute(text("UPDATE tb_item SET item_desc = 'NB FHD' WHERE item_id = 10"))
                conn.execute(text("UPDATE productos_erp SET descripcion = 'NB FHD' WHERE item_id = 10"))
            preload_all(notebook_ips)

        fijo = campo(client, editor, 10, "pantalla_pulgadas")
        assert (fijo["valor"], fijo["origen"], fijo["fijo"]["usuario"]) == (15.6, "manual", "Ana")

    def test_a_record_older_than_the_value_names_nobody(self, client, notebook_ips, editor):
        put(client, editor, 10, {PANEL: "IPS"})
        with Session(notebook_ips) as session:
            store.editar(session, 10, {PANEL: "TN"}, None)
            session.commit()

        assert campo(client, editor, 10, PANEL)["fijo"] is None


class TestRelease:
    def test_released_it_takes_what_the_sources_say_today_and_the_load_moves_it_again(
        self, client, notebook_ips, editor
    ):
        put(client, editor, 10, {PANEL: "IPS"})
        ml_dice(notebook_ips, "MLA1", "TN")

        response = soltar(client, editor, 10, PANEL)

        assert response.status_code == 200, response.text
        suelto = campo(client, editor, 10, PANEL)
        assert (suelto["valor"], suelto["origen"], suelto["fijo"]) == ("TN", "ml", None)
        ml_dice(notebook_ips, "MLA1", "OLED")
        preload_all(notebook_ips)
        assert campo(client, editor, 10, PANEL)["valor"] == "OLED"

    def test_a_typed_value_goes_back_to_the_automatic_one_it_replaced_when_its_source_is_gone(
        self, client, notebook_ips, editor
    ):
        put(client, editor, 10, {PANEL: "TN"})
        put(client, editor, 10, {PANEL: "OLED"})
        with notebook_ips.begin() as conn:
            conn.execute(text("DELETE FROM ml_item_product_links"))

        assert soltar(client, editor, 10, PANEL).status_code == 200

        suelto = campo(client, editor, 10, PANEL)
        assert (suelto["valor"], suelto["origen"]) == ("IPS", "ml")

    def test_one_fixed_without_a_record_is_released_too(self, client, notebook_ips, editor):
        with Session(notebook_ips) as session:
            store.editar(session, 10, {PANEL: "TN"}, None)
            session.commit()

        assert soltar(client, editor, 10, PANEL).status_code == 200
        assert campo(client, editor, 10, PANEL)["valor"] == "IPS"

    def test_it_never_leaves_a_datum_empty(self, client, pg, editor):
        with pg.begin() as conn:
            product(conn, 10, "NB SIN DATOS")
        preload_all(pg)
        put(client, editor, 10, {PANEL: "IPS"})

        response = soltar(client, editor, 10, PANEL)

        assert response.status_code == 422
        assert "vacío" in response.json()["error"]["message"]
        assert campo(client, editor, 10, PANEL)["valor"] == "IPS"
        assert campo(client, editor, 10, PANEL)["origen"] == "manual"

    def test_one_a_person_left_empty_is_released_too(self, client, notebook_ips, editor):
        put(client, editor, 10, {PANEL: None})
        assert campo(client, editor, 10, PANEL)["fijo"]["usuario"] == "Ana"

        assert soltar(client, editor, 10, PANEL).status_code == 200
        assert campo(client, editor, 10, PANEL)["valor"] == "IPS"

    def test_only_a_fixed_datum_can_be_released(self, client, notebook_ips, editor):
        assert soltar(client, editor, 10, PANEL).status_code == 422
        assert soltar(client, editor, 10, "color").status_code == 422
        assert soltar(client, editor, 999, PANEL).status_code == 404

    def test_it_needs_the_permission_to_edit_specs(self, client, notebook_ips, reader):
        assert soltar(client, reader, 10, PANEL).status_code == 403


class TestFamily:
    @pytest.fixture()
    def familia(self, pg):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB SIN DATOS")
            notebook(conn, 101, f"{COD}-32", "NB SIN DATOS")
            publication(conn, "MLA1", 100, [a("DISPLAY_TYPE", "IPS")])
        preload_all(pg)
        return pg

    def test_fixed_in_the_base_its_variants_say_so_and_follow_it_when_it_is_released(self, client, familia, editor):
        assert campo(client, editor, 101, PANEL)["fijo_en_la_base"] is False

        put(client, editor, 100, {PANEL: "IPS"})
        ml_dice(familia, "MLA1", "TN")
        preload_all(familia)

        variante = campo(client, editor, 101, PANEL)
        assert (variante["valor"], variante["origen"], variante["fijo_en_la_base"]) == ("IPS", "base", True)

        assert soltar(client, editor, 100, PANEL).status_code == 200
        variante = campo(client, editor, 101, PANEL)
        assert (variante["valor"], variante["origen"], variante["fijo_en_la_base"]) == ("TN", "base", False)

    def test_releasing_in_a_variant_locks_its_base_first_as_the_automatic_load_does(self, client, familia, editor):
        """Locked in another order, a release and the night's load could wait for each other for ever."""
        with familia.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false WHERE item_id = 101"))
        assert put(client, editor, 101, {PANEL: "TN"}).status_code == 200
        bloqueos = []

        def anotar(_conn, _cursor, statement, parameters, _context, _many):
            if "FOR UPDATE" in statement:
                bloqueos.append({v for v in parameters.values() if isinstance(v, int)})

        event.listen(familia, "before_cursor_execute", anotar)
        try:
            response = soltar(client, editor, 101, PANEL)
        finally:
            event.remove(familia, "before_cursor_execute", anotar)

        assert response.status_code == 200, response.text
        assert campo(client, editor, 101, PANEL)["valor"] == "IPS"  # its base's screen
        assert bloqueos[0] == {100, 101}
        assert all(b <= bloqueos[0] for b in bloqueos)
