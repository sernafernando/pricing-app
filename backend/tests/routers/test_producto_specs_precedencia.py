"""The nightly pre-load keeps what it has (owner, 29/12): nothing is emptied, the GBP title settles what the ads
contradict, a variant's code is above its title and its screen is its base's. Same harness as `test_producto_specs`."""

# ruff: noqa: F811 -- the fixtures are imported by name

from __future__ import annotations

from datetime import datetime, timezone
from itertools import count

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.producto_specs import store

from tests.routers.test_producto_specs import (  # noqa: F401
    a,
    component,
    editor,
    fields,
    mlpub_pg,
    pg,
    preload_all,
    product,
    publication,
    read,
)
from tests.routers.test_producto_specs_herencia import COD, notebook, put, specs

pytestmark = pytest.mark.postgres

RAM = "RAM_MEMORY_MODULE_TOTAL_CAPACITY"
SCREEN = [
    a("DISPLAY_SIZE", '16 "'),
    a("DISPLAY_RESOLUTION", "1920 px x 1200 px"),
    a("DISPLAY_TYPE", "IPS"),
    a("DISPLAY_REFRESH_RATE", "60 Hz"),
]


_N = count(1)


def at(day: int) -> datetime:
    return datetime(2026, 12, day, tzinfo=timezone.utc)


def ads(conn, *por_aviso, producto=100):
    """Replace the ads of a product: one per list of attributes, the last one the most recently updated."""
    conn.execute(text("DELETE FROM ml_item_product_links WHERE producto_item_id = :p"), {"p": producto})
    for n, attributes in enumerate(por_aviso):
        publication(conn, f"MLA{producto}{next(_N)}", producto, attributes, updated=at(n + 1))


def close_ads(conn):
    conn.execute(text("UPDATE ml_items SET status = 'closed'"))


def values(client, headers, item_id, *campos):
    v = specs(client, headers, item_id)
    return [v[c][0] for c in campos]


class TestNothingIsEmptied:
    def test_an_ad_that_stops_saying_a_value_leaves_it(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO 8GB 512GB")
            ads(conn, SCREEN)
        preload_all(pg)
        antes = specs(client, editor, 100)
        assert antes["pantalla_panel"] == ("IPS", "ml")

        with pg.begin() as conn:
            ads(conn, [SCREEN[0]])
        preload_all(pg)
        assert specs(client, editor, 100) == antes
        with pg.begin() as conn:
            ads(conn)  # no ads at all
        preload_all(pg)
        assert specs(client, editor, 100) == antes
        assert preload_all(pg)["actualizados"] == 0

    def test_a_title_that_stops_saying_it_leaves_it_and_one_that_says_another_changes_it(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO 8GB 512GB")
        preload_all(pg)
        for titulo, queda in (("NB LENOVO", 8), ("NB LENOVO 16GB 512GB", 16)):
            with pg.begin() as conn:
                conn.execute(text("UPDATE productos_erp SET descripcion = :d"), {"d": titulo})
            preload_all(pg)
            assert specs(client, editor, 100)["ram_gb"] == (queda, "erp_name")

    def test_a_value_of_another_component_does_not_stay(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB HP")
            ads(conn, [a("PROCESSOR_LINE", "Ryzen 7"), a("PROCESSOR_MODEL", "5700U")])
            close_ads(conn)
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = 'NB HP RYZEN 5'"))
        preload_all(pg)
        assert values(client, editor, 100, "cpu_linea", "cpu_modelo") == ["Ryzen 5", None]

    def test_a_short_title_does_not_replace_the_whole_model_an_ad_gave(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB HP I3-1115")
            ads(conn, [a("PROCESSOR_LINE", "Core i3"), a("PROCESSOR_MODEL", "1115G4")])
        preload_all(pg)
        with pg.begin() as conn:
            ads(conn)
        preload_all(pg)
        assert specs(client, editor, 100)["cpu_modelo"] == ("1115G4", "ml")

    def test_a_pc_whose_component_changes_changes(self, client, pg, editor):
        with pg.begin() as conn:
            product(conn, 300, "PC OFICINA", cat_id=47)
            component(conn, 300, 301, 51, "MEMORIA 8GB DDR4", "KINGSTON")
        preload_all(pg)
        assert specs(client, editor, 300)["ram_gb"] == (8, "combo")
        with pg.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = 'MEMORIA 16GB DDR4' WHERE item_id = 301"))
        preload_all(pg)
        assert specs(client, editor, 300)["ram_gb"] == (16, "combo")


CPU_7 = [a("PROCESSOR_BRAND", "AMD"), a("PROCESSOR_LINE", "Ryzen 7"), a("PROCESSOR_MODEL", "5825U")]
CPU_5 = [a("PROCESSOR_BRAND", "AMD"), a("PROCESSOR_LINE", "Ryzen 5"), a("PROCESSOR_MODEL", "5625U")]


class TestTitleAgainstAds:
    """The title decides where the ads contradict each other. Where they all agree, only in RAM, disk and system."""

    TITULO = 'NB LENOVO R5 5625U 16GB D4 512GB HDD 14" HD RTX4050 W11P'

    @pytest.mark.parametrize("cuantos", [1, 3])
    def test_ads_that_agree_win_but_in_ram_disk_and_system(self, client, pg, editor, cuantos):
        aviso = [
            *CPU_7,
            a(RAM, "8 GB"),
            a("RAM_MEMORY_TYPE", "LPDDR5"),
            a("DISPLAY_SIZE", '16 "'),
            a("DISPLAY_RESOLUTION", "2560 px x 1600 px"),
            a("SSD_DATA_STORAGE_CAPACITY", "256 GB"),
            a("OS_NAME", "Windows"),
            a("OS_EDITION", "Home"),
        ]
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            ads(conn, *[aviso] * cuantos)
        preload_all(pg)
        v = specs(client, editor, 100)
        assert [v[c][0] for c in ("cpu_linea", "cpu_modelo", "ram_tipo")] == ["Ryzen 7", "5825U", "LPDDR5"]
        assert [v[c][0] for c in ("pantalla_pulgadas", "pantalla_resolucion")] == [16, "2560x1600"]
        assert (v["ram_gb"], v["disco_gb"]) == ((16, "erp_name"), (512, "erp_name"))
        assert (v["so_nombre"][0], v["so_edicion"]) == ("Windows", ("Pro", "erp_name"))
        assert preload_all(pg)["actualizados"] == 0

    def test_ads_that_contradict_each_other_leave_the_whole_processor_to_the_title(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            ads(conn, CPU_7, CPU_5, CPU_7)
        preload_all(pg)
        assert values(client, editor, 100, "cpu_linea", "cpu_modelo") == ["Ryzen 5", "5625U"]

    def test_only_the_field_they_contradict_each_other_on(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            ads(conn, [*CPU_7, a("DISPLAY_SIZE", '16 "')], [*CPU_7, a("DISPLAY_SIZE", '14 "')])
        preload_all(pg)
        assert values(client, editor, 100, "cpu_modelo", "pantalla_pulgadas") == ["5825U", 14]

    def test_the_same_with_less_detail_is_not_a_contradiction_between_ads(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB SAMSUNG 16GB D5")
            ads(conn, [a("RAM_MEMORY_TYPE", "LPDDR4X")], [a("RAM_MEMORY_TYPE", "DDR4")])
        preload_all(pg)
        assert specs(client, editor, 100)["ram_tipo"][0] in ("LPDDR4X", "DDR4")
        assert preload_all(pg)["actualizados"] == 0

    def test_a_closed_ad_never_beats_the_title_though_a_live_one_says_nothing(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            ads(conn, [a("RAM_MEMORY_TYPE", "DDR5"), *CPU_7])
            close_ads(conn)
            publication(conn, "MLA9", 100, [a("DISPLAY_TYPE", "IPS")], updated=at(9))
        preload_all(pg)
        assert values(client, editor, 100, "ram_tipo", "cpu_modelo", "pantalla_panel") == ["DDR4", "5625U", None]

    def test_a_closed_ad_that_says_what_the_live_ones_say_does_not_lose_to_the_title(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            ads(conn, [*CPU_7, a("RAM_MEMORY_TYPE", "DDR5"), a("DISPLAY_TYPE", "IPS")])
            close_ads(conn)  # the most complete one: it is the winner
            for n in range(3):
                publication(conn, f"MLA9{n}", 100, CPU_7, updated=at(9))
        preload_all(pg)
        # The live ones back its processor, and say nothing of its memory: there the title still wins.
        campos = ("cpu_linea", "cpu_modelo", "ram_tipo", "pantalla_panel")
        assert values(client, editor, 100, *campos) == ["Ryzen 7", "5825U", "DDR4", "IPS"]
        assert preload_all(pg)["actualizados"] == 0

    def test_what_a_title_says_does_not_replace_what_a_lost_ad_said(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            ads(conn, CPU_7)
        preload_all(pg)
        with pg.begin() as conn:
            ads(conn)
        preload_all(pg)
        assert values(client, editor, 100, "cpu_linea", "cpu_modelo") == ["Ryzen 7", "5825U"]


class TestWhoDecides:
    def test_the_title_decides_the_ram_over_live_ads(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO 16GB 512GB")
            ads(conn, [a(RAM, "8 GB")], [a(RAM, "16 GB")], [a(RAM, "8 GB")])
        preload_all(pg)
        assert specs(client, editor, 100)["ram_gb"][0] == 16

    def test_ads_that_contradict_each_other_change_nothing_when_the_title_is_silent(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO")
            ads(conn, [a(RAM, "16 GB")])
        preload_all(pg)
        with pg.begin() as conn:
            ads(conn, [a(RAM, "16 GB")], [a(RAM, "8 GB")])
        preload_all(pg)
        assert specs(client, editor, 100)["ram_gb"] == (16, "ml")
        with pg.begin() as conn:
            ads(conn, [a(RAM, "8 GB")], [a(RAM, "8 GB")])  # now they agree
        preload_all(pg)
        assert specs(client, editor, 100)["ram_gb"] == (8, "ml")

    def test_a_new_product_whose_ads_contradict_takes_the_most_complete_one(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO")
            ads(conn, [a(RAM, "16 GB"), a("RAM_MEMORY_TYPE", "DDR5")], [a(RAM, "8 GB")])
        preload_all(pg)
        assert specs(client, editor, 100)["ram_gb"] == (16, "ml")

    def test_a_variants_own_code_is_above_its_title_and_its_ads(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO 8GB 512GB W11H")
            notebook(conn, 101, f"{COD}-16WP", "NB LENOVO 8GB 512GB W11H")
            ads(conn, [a(RAM, "8 GB")], producto=101)
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false, ram_gb = 8, so_edicion = 'Home'"))
        preload_all(pg)
        v = specs(client, editor, 101)
        assert (v["ram_gb"], v["so_edicion"]) == ((16, "codigo"), ("Pro", "codigo"))
        assert v["disco_gb"] == (512, "erp_name")  # it does not follow: the rest is its own

    def test_what_a_person_loaded_stays(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO 16GB 512GB")
            notebook(conn, 101, f"{COD}-16", "NB LENOVO 16GB 512GB")
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false"))
        assert put(client, editor, 100, {"pantalla_hz": 60, "disco_gb": None}).status_code == 200
        assert put(client, editor, 101, {"ram_gb": 24, "pantalla_hz": 144}).status_code == 200
        preload_all(pg)
        assert specs(client, editor, 100)["disco_gb"] == (None, "manual")
        v = specs(client, editor, 101)
        assert (v["ram_gb"], v["pantalla_hz"]) == ((24, "manual"), (144, "manual"))


class TestScreenOfAVariant:
    @pytest.fixture(params=[False, True], ids=["does not follow", "follows"])
    def par(self, pg, request):
        """A base without a screen and a variant that has its own, from its ad."""
        with pg.begin() as conn:
            notebook(conn, 101, f"{COD}-16", "NB LENOVO 16GB")
            ads(conn, SCREEN, producto=101)
        preload_all(pg)
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO 8GB")
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = :h"), {"h": request.param})
        preload_all(pg)
        return pg

    CAMPOS = ("pantalla_pulgadas", "pantalla_resolucion", "pantalla_panel", "pantalla_hz")

    def test_it_is_the_bases_and_keeps_its_own_where_the_base_says_nothing(self, client, par, editor):
        assert values(client, editor, 101, *self.CAMPOS) == [16, "1920x1200", "IPS", 60]
        assert put(client, editor, 100, {"pantalla_pulgadas": 14, "pantalla_panel": "TN"}).status_code == 200
        v = specs(client, editor, 101)
        assert (v["pantalla_pulgadas"], v["pantalla_panel"]) == ((14, "base"), ("TN", "base"))
        assert (v["pantalla_resolucion"], v["pantalla_hz"]) == (("1920x1200", "ml"), (60, "ml"))

    @pytest.mark.parametrize("luz", ["LED", "LCD"])
    def test_led_or_lcd_in_the_base_never_replaces_a_real_panel(self, client, par, editor, luz):
        assert put(client, editor, 100, {"pantalla_panel": luz}).status_code == 200
        preload_all(par)
        assert specs(client, editor, 101)["pantalla_panel"] == ("IPS", "ml")

    def test_its_own_ads_never_change_it(self, client, par, editor):
        with par.begin() as conn:
            ads(conn, [a("DISPLAY_SIZE", '15.6 "'), a("DISPLAY_TYPE", "TN")], producto=101)
        preload_all(par)
        assert values(client, editor, 101, *self.CAMPOS) == [16, "1920x1200", "IPS", 60]


class TestSva:
    """HP's "SVA" says no panel type. The VA it used to be read as stays in its base, and does not reach a variant."""

    @pytest.fixture(params=[False, True], ids=["does not follow", "follows"])
    def par(self, pg, request):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB HP 250")
            notebook(conn, 101, f"{COD}-16", "NB HP 250 16GB")
            ads(conn, [a("DISPLAY_TYPE", "LCD VA")])
        with Session(pg) as session:
            store.precargar(session, [100])
            session.commit()
        with pg.begin() as conn:
            conn.execute(text("DELETE FROM producto_specs WHERE item_id = 101"))
            ads(conn, [a("DISPLAY_TYPE", "LCD LED SVA")])
        self.hereda = request.param
        return pg

    def cargar(self, engine, *items):
        for _ in range(2):  # the second time, with the variant's row already there
            with Session(engine) as session:
                store.precargar(session, items or None)
                session.execute(text("UPDATE producto_specs SET hereda = :h"), {"h": self.hereda})
                session.commit()

    @pytest.mark.parametrize("items", [(), (101,)], ids=["all", "the variant alone"])
    def test_the_stored_va_stays_and_does_not_spread(self, client, par, editor, items):
        self.cargar(par, *items)
        assert specs(client, editor, 100)["pantalla_panel"] == ("VA", "ml")
        assert specs(client, editor, 101)["pantalla_panel"] == (None, None)

    def test_a_va_an_ad_says_does(self, client, par, editor):
        with par.begin() as conn:
            ads(conn, [a("DISPLAY_TYPE", "LCD VA")])
        self.cargar(par)
        assert specs(client, editor, 101)["pantalla_panel"] == ("VA", "base")

    def test_one_loaded_by_hand_does_too(self, client, par, editor):
        self.cargar(par)
        assert put(client, editor, 100, {"pantalla_panel": "VA"}).status_code == 200
        assert specs(client, editor, 101)["pantalla_panel"] == ("VA", "base")


class TestPanel:
    def test_an_ad_that_says_led_does_not_replace_the_panel_it_had(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO")
            ads(conn, [a("DISPLAY_TYPE", "IPS")])
        preload_all(pg)
        with pg.begin() as conn:
            ads(conn, [a("DISPLAY_TYPE", "LED")])
        preload_all(pg)
        assert specs(client, editor, 100)["pantalla_panel"] == ("IPS", "ml")


class TestLessPreciseIsNotAContradiction:
    @pytest.mark.parametrize(
        ("titulo", "atributo", "campo", "queda"),
        [
            ("NB LENOVO 16GB D5", a("RAM_MEMORY_TYPE", "LPDDR5"), "ram_tipo", "LPDDR5"),
            ("NB LENOVO 16GB D4", a("RAM_MEMORY_TYPE", "LPDDR5"), "ram_tipo", "DDR4"),
            ("NB LENOVO 16GB LPDDR5", a("RAM_MEMORY_TYPE", "DDR5"), "ram_tipo", "LPDDR5"),
            ("NB ASUS C5-210", a("PROCESSOR_MODEL", "210H"), "cpu_modelo", "210H"),
            ('NB LENOVO 14" FHD', a("DISPLAY_RESOLUTION", "1920 px x 1200 px"), "pantalla_resolucion", "1920x1200"),
            ('NB HP 15.6" HD', a("DISPLAY_RESOLUTION", "1920 px x 1080 px"), "pantalla_resolucion", "1366x768"),
        ],
    )
    def test_a_title(self, client, pg, editor, titulo, atributo, campo, queda):
        with pg.begin() as conn:
            notebook(conn, 100, COD, titulo)
            ads(conn, [atributo])
            close_ads(conn)  # the title wins what they contradict
        preload_all(pg)
        assert values(client, editor, 100, campo) == [queda]

    def test_a_base_of_15_inches_does_not_round_a_variant_of_15_6(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, 'NB HP 15"')
            notebook(conn, 101, f"{COD}-16", 'NB HP 15.6" 16GB')
            notebook(conn, 102, f"{COD}-24", 'NB HP 14" 24GB')
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false"))
        preload_all(pg)
        assert specs(client, editor, 101)["pantalla_pulgadas"] == (15.6, "erp_name")
        assert specs(client, editor, 102)["pantalla_pulgadas"] == (15, "base")


class TestSystemAndEdition:
    def test_an_ad_with_windows_pro_gives_no_edition_to_a_freedos(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO W11P")
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = 'NB LENOVO'"))
            ads(conn, [a("OS_NAME", "FreeDOS")])
        preload_all(pg)
        assert values(client, editor, 100, "so_nombre", "so_edicion") == ["FreeDOS", None]

    def test_the_title_gives_both_when_the_ad_says_another_system(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO W11P")
            ads(conn, [a("OS_NAME", "FreeDOS")])
        preload_all(pg)
        v = specs(client, editor, 100)
        assert (v["so_nombre"], v["so_edicion"]) == (("Windows", "erp_name"), ("Pro", "erp_name"))

    def test_a_person_that_sets_freedos_leaves_no_edition(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO W11P")
        preload_all(pg)
        assert put(client, editor, 100, {"so_nombre": "FreeDOS"}).status_code == 200
        preload_all(pg)
        v = specs(client, editor, 100)
        assert (v["so_nombre"], v["so_edicion"]) == (("FreeDOS", "manual"), (None, None))


class TestReviewFindings:
    def test_a_category_change_keeps_what_a_person_loaded(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO")
        preload_all(pg)
        assert put(client, editor, 100, {"pantalla_hz": 144}).status_code == 200
        for categoria in (47, 46):
            with pg.begin() as conn:
                conn.execute(text("UPDATE tb_item SET cat_id = :c WHERE item_id = 100"), {"c": categoria})
            preload_all(pg)
        assert specs(client, editor, 100)["pantalla_hz"] == (144, "manual")

    def test_the_ad_shown_as_the_source_is_one_that_gave_a_value(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO")
            ads(conn, SCREEN)
        preload_all(pg)
        antes = read(client, editor, 100)["fuente_mla"]
        with pg.begin() as conn:
            ads(conn, [])  # another ad, which says nothing
        preload_all(pg)
        assert read(client, editor, 100)["fuente_mla"] == antes
        with pg.begin() as conn:
            ads(conn, SCREEN)
        preload_all(pg)
        assert read(client, editor, 100)["fuente_mla"] != antes

    def test_ads_that_contradict_each_other_do_not_make_the_stored_value_more_precise(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB LENOVO")
            ads(conn, [a("DISPLAY_TYPE", "LED")])
        preload_all(pg)
        with pg.begin() as conn:
            ads(conn, [a("DISPLAY_TYPE", "IPS")], [a("DISPLAY_TYPE", "TN")])
        preload_all(pg)
        assert specs(client, editor, 100)["pantalla_panel"] == ("LED", "ml")

    def test_a_variant_loaded_alone_brings_its_base(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, 'NB LENOVO 14"')
            notebook(conn, 101, f"{COD}-16", "NB LENOVO")
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false, pantalla_pulgadas = NULL, origenes = '{}'"))
            conn.execute(text("DELETE FROM producto_specs WHERE item_id = 100"))
        with Session(pg) as session:
            store.precargar(session, [101])
            session.commit()
        assert specs(client, editor, 101)["pantalla_pulgadas"] == (14, "base")
