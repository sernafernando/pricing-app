"""A notebook variant follows its base (abm-variantes-e-imagenes, owner's rules 4-9): what comes after the "-" of its
code is what differs, everything else, Windows included, is the base's, live.

Same harness as `test_producto_specs`: permissions in the SQLite test database, the spec tables in Postgres.
"""

# ruff: noqa: F811 -- the fixtures are imported by name

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.scripts import herencia_specs
from app.services.producto_specs import store
from app.services.producto_specs.campos import CATEGORICO, NOTEBOOK, campos_de
from app.workers.context import WorkerContext
from app.workers.handlers.producto_specs_nuevos import nuevos
from tests.routers.test_producto_specs import (  # noqa: F401
    BASE,
    a,
    editor,
    fields,
    mlpub_pg,
    pg,
    preload_all,
    product,
    publication,
    read,
    reader,
)
from tests.services.ml_publications.view import seed

pytestmark = pytest.mark.postgres

COD = "199272074984"
NOMBRE = 'NB LENOVO E14 R5-230 16GB D5 512GB SSD 14" WUXGA FDOS'
CTX = WorkerContext(deadline=datetime(2100, 1, 1, tzinfo=timezone.utc), worker_name="w")
EXCEPTO_CODIGO = {"ram_gb", "disco_gb", "so_nombre", "so_edicion"}


def notebook(conn, item_id: int, codigo: str, nombre: str = NOMBRE) -> None:
    product(conn, item_id, nombre)
    conn.execute(text("UPDATE productos_erp SET codigo = :c WHERE item_id = :i"), {"c": codigo, "i": item_id})


def combo(conn, combo_id: int, notebook_id: int) -> None:
    conn.execute(
        text("INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (:c, :n, 1)"),
        {"c": combo_id, "n": notebook_id},
    )


@pytest.fixture()
def familia(pg):
    """Base 100 (16 GB, 512 GB, FreeDOS) and variants 1T, 32WP, WH and OB. Their own titles say other things."""
    with pg.begin() as conn:
        notebook(conn, 100, COD)
        for item_id, sufijo in ((90, "1T"), (101, "32WP"), (102, "WH"), (103, "OB")):
            notebook(conn, item_id, f"{COD}-{sufijo}", 'NB OTRA I7-1165G7 24GB D4 256GB SSD 15.6" FHD W11P')
    preload_all(pg)
    return pg


def put(client, headers, item_id, valores=None, no_aplica=None):
    return client.put(
        f"{BASE}/{item_id}", headers=headers, json={"valores": valores or {}, "no_aplica": no_aplica or {}}
    )


def specs(client, headers, item_id):
    return fields(read(client, headers, item_id))


class TestRule:
    def test_what_the_code_names_differs_and_everything_else_is_the_base(self, client, familia, reader):
        base = specs(client, reader, 100)
        uno_t, w32p, wh = (specs(client, reader, i) for i in (90, 101, 102))

        assert (uno_t["disco_gb"], uno_t["ram_gb"]) == ((1024, "codigo"), (16, "base"))
        assert uno_t["so_nombre"] == ("FreeDOS", "base")  # its title says W11P: the rule has no exceptions
        assert (w32p["ram_gb"], w32p["disco_gb"]) == ((32, "codigo"), (512, "base"))
        assert (w32p["so_nombre"], w32p["so_edicion"]) == (("Windows", "codigo"), ("Pro", "codigo"))
        assert (wh["so_nombre"], wh["so_edicion"]) == (("Windows", "codigo"), ("Home", "codigo"))
        for variante in (uno_t, w32p, wh):
            for campo in ("cpu_marca", "cpu_linea", "cpu_modelo", "ram_tipo", "pantalla_pulgadas"):
                assert variante[campo] == (base[campo][0], "base")

    def test_a_variant_carries_the_bases_value_next_to_its_own(self, client, familia, reader):
        campos = {c["campo"]: c for c in read(client, reader, 101)["campos"]}
        assert (campos["ram_gb"]["valor"], campos["ram_gb"]["valor_base"]) == (32, 16)
        assert {c["valor_base"] for c in read(client, reader, 100)["campos"]} == {None}

    def test_an_unknown_suffix_leaves_ram_disk_and_system_to_a_person(self, client, familia, editor):
        body = read(client, editor, 103)
        ob = fields(body)
        assert {ob[c] for c in EXCEPTO_CODIGO} == {(None, None)}  # not the title's either
        assert ob["cpu_modelo"] == (specs(client, editor, 100)["cpu_modelo"][0], "base")
        assert body["variante_de"] == {
            "item_id": 100,
            "codigo": COD,
            "sufijo": "OB",
            "entendido": False,
            "contradice": False,
            "hereda": True,
            "editables": ["ram_gb", "disco_gb", "so_nombre", "so_edicion"],
        }

        assert put(client, editor, 103, {"ram_gb": 24}).status_code == 200
        preload_all(familia)
        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 200
        assert specs(client, editor, 103)["ram_gb"] == (24, "manual")

    def test_a_variant_of_a_windows_base_without_w_has_the_bases_windows(self, client, familia, editor):
        assert put(client, editor, 100, {"so_nombre": "Windows", "so_edicion": "Home"}).status_code == 200
        uno_t = specs(client, editor, 90)
        assert (uno_t["so_nombre"], uno_t["so_edicion"]) == (("Windows", "base"), ("Home", "base"))
        assert specs(client, editor, 101)["so_edicion"] == ("Pro", "codigo")

    def test_an_empty_base_value_never_erases_the_variants(self, client, pg, reader):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB SIN DATOS")
            notebook(conn, 101, f"{COD}-1T")
        preload_all(pg)
        variante = specs(client, reader, 101)
        assert variante["cpu_modelo"][0] is not None and variante["cpu_modelo"][1] == "erp_name"
        assert variante["ram_gb"] == (16, "erp_name")

    def test_an_own_value_that_contradicts_the_base_does_not_fill_the_gap(self, client, familia, editor):
        # The base says FreeDOS without an edition: the variant's own "Pro" belongs to another system.
        assert specs(client, editor, 100)["so_edicion"] == (None, None)
        assert specs(client, editor, 90)["so_edicion"] == (None, None)

    def test_no_aplica_in_the_base_reaches_the_variant_as_complete_and_goes_away_with_it(self, client, familia, editor):
        assert put(client, editor, 100, no_aplica={"gpu_vram_gb": True}).status_code == 200
        antes = read(client, editor, 90)
        assert fields(antes)["gpu_vram_gb"] == (None, "base")
        listado = client.get(f"{BASE}?q={COD}-1T", headers=editor).json()["items"][0]
        assert listado["completos"] == antes["completos"]

        assert put(client, editor, 100, no_aplica={"gpu_vram_gb": False}).status_code == 200
        despues = read(client, editor, 90)
        assert fields(despues)["gpu_vram_gb"] == (None, None)
        assert despues["completos"] == antes["completos"] - 1

    def test_the_base_is_the_shortest_code_and_a_combo_is_the_fallback(self, client, pg, reader):
        with pg.begin() as conn:
            notebook(conn, 1, COD)
            notebook(conn, 2, f"{COD}-16")
            notebook(conn, 3, f"{COD}-16WH")
            notebook(conn, 4, "OTRO-CODIGO")
            seed.add_combo(conn, 4, 1, 1)
        preload_all(pg)
        assert read(client, reader, 3)["variante_de"]["item_id"] == 1
        combo = read(client, reader, 4)["variante_de"]
        assert (combo["item_id"], combo["sufijo"], combo["entendido"]) == (1, None, False)
        assert read(client, reader, 1)["variante_de"] is None


VALORES = {
    "ram_gb": 8,
    "pantalla_pulgadas": 13.3,
    "pantalla_hz": 144,
    "disco_gb": 256,
    "gpu_vram_gb": 6,
}


class TestLive:
    """Owner 7: any correction in the base, of any spec, reaches all its variants in that same save."""

    @pytest.mark.parametrize("campo", [c.nombre for c in campos_de(NOTEBOOK)])
    def test_a_correction_of_each_field_reaches_every_variant_that_does_not_name_it(
        self, client, familia, editor, campo
    ):
        info = next(c for c in campos_de(NOTEBOOK) if c.nombre == campo)
        valor = VALORES.get(campo)
        if info.tipo == CATEGORICO:
            valor = "Corregido"
            client.post(f"{BASE}/valores/{campo}", headers=editor, json={"valor": valor})
        antes = {i: specs(client, editor, i)[campo] for i in (90, 101, 102, 103)}

        assert put(client, editor, 100, {campo: valor}).status_code == 200

        nombra = {90: {"disco_gb"}, 101: {"ram_gb", "so_nombre", "so_edicion"}, 102: {"so_nombre", "so_edicion"}}
        for item_id, previo in antes.items():
            nuevo = specs(client, editor, item_id)[campo]
            if campo in nombra.get(item_id, EXCEPTO_CODIGO):
                assert nuevo == previo  # the code says it (or a person must): the base does not
            else:
                assert nuevo == (valor, "base")

    def test_correcting_the_base_does_not_re_read_the_base(self, client, familia, editor):
        with familia.begin() as conn:
            publication(conn, "MLA1", 100, [a("RAM_MEMORY_TYPE", "DDR4")])
        assert put(client, editor, 100, {"cpu_modelo": None}).status_code == 200
        assert specs(client, editor, 100)["ram_tipo"] == ("DDR5", "erp_name")

    def test_a_base_that_changes_in_the_preload_changes_its_variants(self, client, familia, reader):
        with familia.begin() as conn:
            publication(conn, "MLA1", 100, [a("RAM_MEMORY_TYPE", "DDR4")])
        with Session(familia) as session:
            store.precargar(session, [100])
            session.commit()
        assert specs(client, reader, 90)["ram_tipo"] == ("DDR4", "base")

    def test_a_failed_save_changes_nothing(self, client, familia, editor, monkeypatch):
        def falla(*args, **kwargs):
            raise RuntimeError("corte")

        monkeypatch.setattr(store, "precargar", falla)
        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 500
        monkeypatch.undo()
        assert specs(client, editor, 100)["ram_gb"] == (16, "erp_name")
        assert specs(client, editor, 90)["ram_gb"] == (16, "base")

    def test_the_preload_is_still_idempotent(self, familia):
        counts = preload_all(familia)
        assert (counts["creados"], counts["actualizados"], counts["sin_cambios"]) == (0, 0, 5)

    def test_preloading_one_variant_leaves_its_base_and_siblings_alone(self, familia):
        with Session(familia) as session:
            assert store.precargar(session, [90])["productos"] == 1


class TestComboTie:
    """A variant whose base is known by its combo: what comes after the "-" of its code still counts (owner's rule 8)."""

    @pytest.mark.parametrize(
        ("codigo", "ram", "disco", "so"),
        [
            ("199251770203-24WP", (24, "codigo"), (512, "base"), ("Windows", "codigo")),
            ("199251770203-641TWH", (64, "codigo"), (1024, "codigo"), ("Windows", "codigo")),
            ("199251770203-XX", (None, None), (None, None), (None, None)),
            ("7798346202709w", (None, None), (None, None), (None, None)),
        ],
    )
    def test_its_code_is_read(self, client, pg, reader, codigo, ram, disco, so):
        with pg.begin() as conn:
            notebook(conn, 100, COD)
            notebook(conn, 101, codigo, "NB HP 255")
            combo(conn, 101, 100)
        preload_all(pg)
        v = specs(client, reader, 101)
        assert (v["ram_gb"], v["disco_gb"], v["so_nombre"]) == (ram, disco, so)
        assert v["cpu_modelo"][1] == "base"


class TestFreeDosTitle:
    """Owner 12: «FDOS de GBP se mantienen como Free DOS». ML's data never overrides the GBP title, nor does the base."""

    WINDOWS = [a("OS_NAME", "Windows"), a("OS_EDITION", "Home"), a("RAM_MEMORY_TYPE", "DDR4")]

    def test_ml_never_overrides_it_in_the_preload(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD)
            notebook(conn, 200, "OTRA", "NB SIN SISTEMA EN EL TITULO")
            publication(conn, "MLA1", 100, self.WINDOWS)
            publication(conn, "MLA2", 200, self.WINDOWS)
        preload_all(pg)
        base = specs(client, editor, 100)
        assert (base["so_nombre"], base["so_edicion"]) == (("FreeDOS", "erp_name"), (None, None))
        assert base["ram_tipo"] == ("DDR4", "ml")  # only the system
        assert specs(client, editor, 200)["so_nombre"] == ("Windows", "ml")

        assert put(client, editor, 100, {"so_nombre": "Windows"}).status_code == 200
        preload_all(pg)
        assert specs(client, editor, 100)["so_nombre"] == ("Windows", "manual")  # by hand still wins

    def test_a_variant_stays_freedos_under_a_windows_base(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB HP 255 W11H")
            notebook(conn, 101, f"{COD}-24", "NB HP 255 24GB FREEDOS")
        preload_all(pg)
        v = specs(client, editor, 101)
        assert (v["so_nombre"], v["so_edicion"]) == (("FreeDOS", "erp_name"), (None, None))
        assert read(client, editor, 100)["variantes"][0]["fijos"] == ["ram_gb", "so_nombre", "so_edicion"]
        assert put(client, editor, 101, {"so_nombre": "Windows"}).status_code == 200
        preload_all(pg)
        assert specs(client, editor, 101)["so_nombre"] == ("Windows", "manual")

    def test_a_code_nobody_understands_is_still_freedos_when_its_title_says_so(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD)
            notebook(conn, 101, f"{COD}-OB")
        preload_all(pg)
        assert specs(client, editor, 101)["so_nombre"] == ("FreeDOS", "base")
        assert read(client, editor, 100)["variantes"][0]["faltan"] == ["ram_gb", "disco_gb"]

    def test_a_w_code_with_an_fdos_title_is_marked_never_guessed(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD)
            notebook(conn, 101, f"{COD}-32WH")  # its title says FDOS
        preload_all(pg)
        body = read(client, editor, 101)
        v = fields(body)
        assert (v["ram_gb"], v["so_nombre"], v["so_edicion"]) == ((32, "codigo"), (None, None), (None, None))
        assert (body["variante_de"]["contradice"], body["variante_de"]["editables"]) == (
            True,
            ["so_nombre", "so_edicion"],
        )
        en_la_base = read(client, editor, 100)["variantes"][0]
        assert (en_la_base["contradice"], en_la_base["faltan"]) == (True, ["so_nombre"])

        assert put(client, editor, 101, {"so_nombre": "Windows", "so_edicion": "Home"}).status_code == 200
        assert specs(client, editor, 101)["so_nombre"] == ("Windows", "manual")
        assert read(client, editor, 100)["variantes"][0]["faltan"] == []


class TestClosedAds:
    """Owner 16: a closed or deleted ad never wins over the GBP title; an active or paused one still does."""

    TITULO = 'NB ASUS VIVOBOOK 14 C3-304 8GB D5 256GB 14" FHD FDOS (3323)'
    OTRO_MODELO = [
        a("PROCESSOR_BRAND", "Intel"),
        a("PROCESSOR_LINE", "Core i3"),
        a("PROCESSOR_MODEL", "100U"),
        a("DISPLAY_SIZE", '14.6 "'),
        a("DISPLAY_TYPE", "LED"),
    ]
    MISMO_MODELO = [
        a("DISPLAY_SIZE", '14.6 "'),
        a("DISPLAY_TYPE", "IPS"),
        a("OS_NAME", "Windows"),
        a("OS_EDITION", "Home"),
    ]

    @staticmethod
    def cerrar(conn, mla, valores="status = 'closed'"):
        conn.execute(text(f"UPDATE ml_items SET {valores} WHERE item_id = :m"), {"m": mla})

    @pytest.mark.parametrize("estado", ["status = 'closed'", "gone_at = now()", "sub_status = ARRAY['deleted']"])
    def test_a_closed_ad_of_another_model_brings_nothing(self, client, pg, reader, estado):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            publication(conn, "MLA1", 100, self.OTRO_MODELO)
            self.cerrar(conn, "MLA1", estado)
        preload_all(pg)
        v = specs(client, reader, 100)
        assert (v["cpu_linea"], v["cpu_modelo"]) == (("Core 3", "erp_name"), ("304", "erp_name"))
        assert v["pantalla_pulgadas"] == (14, "erp_name")
        assert v["pantalla_panel"] == (None, None)

    def test_a_closed_ad_fills_only_what_nobody_else_gives(self, client, pg, reader):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            publication(conn, "MLA1", 100, self.MISMO_MODELO)
            self.cerrar(conn, "MLA1")
        preload_all(pg)
        v = specs(client, reader, 100)
        assert v["pantalla_pulgadas"] == (14, "erp_name")
        assert v["pantalla_panel"] == ("IPS", "ml")
        assert (v["so_nombre"], v["so_edicion"]) == (("FreeDOS", "erp_name"), (None, None))

    @pytest.mark.parametrize("estado", ["active", "paused"])
    def test_a_live_ad_wins_over_the_title_and_over_a_fuller_closed_one(self, client, pg, reader, estado):
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            publication(conn, "MLA1", 100, self.OTRO_MODELO)
            publication(conn, "MLA2", 100, [a("DISPLAY_SIZE", '14.2 "')])
            self.cerrar(conn, "MLA1")
            self.cerrar(conn, "MLA2", f"status = '{estado}'")
        preload_all(pg)
        v = specs(client, reader, 100)
        assert v["pantalla_pulgadas"] == (14.2, "ml")
        assert (v["cpu_modelo"], v["pantalla_panel"]) == (("304", "erp_name"), (None, None))

    def test_with_a_live_ad_the_closed_ones_still_fill_what_nobody_gives(self, client, pg, reader):
        cpu = [a("PROCESSOR_LINE", "Core 3"), a("PROCESSOR_MODEL", "304")]
        with pg.begin() as conn:
            notebook(conn, 100, COD, self.TITULO)
            publication(conn, "MLA1", 100, [*cpu, a("DISPLAY_SIZE", '14.2 "')])
            publication(conn, "MLA2", 100, [*cpu, a("DISPLAY_TYPE", "IPS"), a("DISPLAY_SIZE", '14.6 "')])
            publication(conn, "MLA3", 100, [a("RAM_MEMORY_TYPE", "DDR4"), a("DISPLAY_REFRESH_RATE", "60 Hz")])
            publication(conn, "MLA4", 100, [*self.OTRO_MODELO, a("GRAPHIC_CARD", "Intel UHD")])
            for mla in ("MLA2", "MLA3", "MLA4"):
                self.cerrar(conn, mla)
        preload_all(pg)
        v = specs(client, reader, 100)
        assert v["pantalla_pulgadas"] == (14.2, "ml")  # the live ad
        assert v["pantalla_panel"] == ("IPS", "ml")  # one closed ad
        assert v["pantalla_hz"] == (60, "ml")  # another one
        assert v["ram_tipo"] == ("DDR5", "erp_name")  # the title
        assert v["gpu_modelo"] == (None, None)  # of another processor
        assert read(client, reader, 100)["fuente_mla"] == "MLA1"

    def test_the_same_processor_written_shorter_is_the_same(self, client, pg, reader):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB ASUS I3-1115 8GB")
            publication(
                conn,
                "MLA1",
                100,
                [a("PROCESSOR_LINE", "Core i3"), a("PROCESSOR_MODEL", "1115G4"), a("DISPLAY_TYPE", "IPS")],
            )
            self.cerrar(conn, "MLA1")
        preload_all(pg)
        v = specs(client, reader, 100)
        assert (v["cpu_modelo"], v["pantalla_panel"]) == (("1115G4", "ml"), ("IPS", "ml"))

    def test_the_model_says_which_processor_it_is_not_a_line_written_wrong(self, client, pg, reader):
        panel = a("DISPLAY_TYPE", "IPS")
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB HP U5-225U 16GB D5 512GB W11P")  # 199896413978-WP
            publication(conn, "MLA1", 100, [a("PROCESSOR_LINE", "Core i5"), a("PROCESSOR_MODEL", "225U")])
            publication(conn, "MLA2", 100, [a("PROCESSOR_LINE", "Core Ultra 5"), a("PROCESSOR_MODEL", "225U"), panel])
            notebook(conn, 200, "OTRA", "NB DELL FHD I3 111G4 8GB 256GB W11")  # 884116409304
            publication(conn, "MLA3", 200, [a("PROCESSOR_LINE", "Core i5"), a("PROCESSOR_MODEL", "1115G4"), panel])
            self.cerrar(conn, "MLA2")
            self.cerrar(conn, "MLA3")
        preload_all(pg)
        v = specs(client, reader, 100)
        assert (v["cpu_linea"][0], v["cpu_modelo"][0], v["pantalla_panel"][0]) == ("Core Ultra 5", "225U", "IPS")
        v = specs(client, reader, 200)
        assert (v["cpu_linea"][0], v["cpu_modelo"][0], v["pantalla_panel"][0]) == ("Core i3", "1115G4", "IPS")

    @pytest.mark.parametrize("estado", ["active", "closed"])
    @pytest.mark.parametrize(
        ("titulo", "linea", "modelo", "queda"),
        [
            ("I5-120U", "Core 5", "120U", "Core 5"),  # 199764610294-16WH
            ("I5-225T", "Core Ultra 5", "225T", "Core Ultra 5"),  # 199764174857
            ("CORE 5 120U", "Core i5", "120U", "Core 5"),  # 4711636437882
            ("I5-1235U", "Core 5", "1235U", None),  # four digits: a real Core i, the usual order
        ],
    )
    def test_a_core_i_never_has_a_three_digit_model(self, client, pg, reader, titulo, linea, modelo, queda, estado):
        with pg.begin() as conn:
            notebook(conn, 100, COD, f"NB HP {titulo} 16GB")
            publication(conn, "MLA1", 100, [a("PROCESSOR_LINE", linea), a("PROCESSOR_MODEL", modelo)])
            self.cerrar(conn, "MLA1", f"status = '{estado}'")
        preload_all(pg)
        queda = queda or ("Core 5" if estado == "active" else "Core i5")
        assert specs(client, reader, 100)["cpu_linea"][0] == queda

    @pytest.mark.parametrize(
        ("titulo", "aviso", "queda"), [("15", "15.6", 15.6), ("15.5", "15.6", 15.6), ("14", "14.6", 14)]
    )
    def test_a_title_that_rounds_15_6_is_read_with_its_ad(self, client, pg, reader, titulo, aviso, queda):
        with pg.begin() as conn:
            notebook(conn, 100, COD, f'NB BANGHO I7-1165G7 {titulo}" 8GB 480GB')
            publication(
                conn,
                "MLA1",
                100,
                [a("PROCESSOR_LINE", "Core i7"), a("PROCESSOR_MODEL", "10510U"), a("DISPLAY_SIZE", f'{aviso} "')],
            )
            self.cerrar(conn, "MLA1")
        preload_all(pg)
        assert specs(client, reader, 100)["pantalla_pulgadas"][0] == queda


class TestScreen:
    """Owner 14: 15 and 15.6 are the same notebook screen, or the aspect ratio would not fit."""

    def test_a_15_with_a_16_9_resolution_is_15_6_in_the_base_and_its_variants(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 100, COD, 'NB HP 255 15"')
            notebook(conn, 101, f"{COD}-1T")
        preload_all(pg)
        assert specs(client, editor, 100)["pantalla_pulgadas"] == (15, "erp_name")  # no resolution: as it is

        assert put(client, editor, 100, {"pantalla_resolucion": "1920x1080"}).status_code == 422  # not in the list yet
        client.post(f"{BASE}/valores/pantalla_resolucion", headers=editor, json={"valor": "1920x1080"})
        assert put(client, editor, 100, {"pantalla_resolucion": "1920x1080"}).status_code == 200

        assert specs(client, editor, 100)["pantalla_pulgadas"] == (15.6, "erp_name")
        assert specs(client, editor, 101)["pantalla_pulgadas"] == (15.6, "base")
        assert preload_all(pg)["actualizados"] == 0


class TestVariantIsReadOnly:
    @pytest.mark.parametrize(
        "body", [{"valores": {"cpu_modelo": None}}, {"valores": {"disco_gb": 512}}, {"no_aplica": {"ram_gb": True}}]
    )
    def test_a_variant_is_corrected_in_its_base(self, client, familia, editor, body):
        response = client.put(f"{BASE}/90", headers=editor, json=body)
        assert response.status_code == 422
        assert COD in response.text

    def test_the_base_lists_its_variants_and_what_each_code_names(self, client, familia, reader):
        body = read(client, reader, 100)
        assert body["variante_de"] is None
        assert [(v["codigo"], v["entendido"], v["hereda"], v["nombra"]) for v in body["variantes"]] == [
            (f"{COD}-1T", True, True, ["disco_gb"]),
            (f"{COD}-32WP", True, True, ["ram_gb", "so_nombre", "so_edicion"]),
            (f"{COD}-OB", False, True, []),
            (f"{COD}-WH", True, True, ["so_nombre", "so_edicion"]),
        ]
        uno_t = body["variantes"][0]
        assert (uno_t["ram_gb"], uno_t["disco_gb"], uno_t["so_nombre"]) == (16, 1024, "FreeDOS")
        assert uno_t["faltan"] == []
        assert body["variantes"][2]["faltan"] == ["ram_gb", "disco_gb", "so_nombre"]

    def test_the_base_warns_when_its_title_says_another_cpu_or_system(self, client, familia, editor):
        assert read(client, editor, 100)["avisos"] == []
        client.post(f"{BASE}/valores/cpu_modelo", headers=editor, json={"valor": "1165G7"})
        body = put(client, editor, 100, {"cpu_modelo": "1165G7", "so_nombre": "Windows"}).json()
        assert body["avisos"] == [
            "El título no nombra el procesador 1165G7",
            "El título dice FreeDOS y acá figura Windows",
        ]


class TestExistingRows:
    """The rows that already existed keep today's behaviour until the owner sees the list and says yes."""

    @pytest.fixture()
    def viejas(self, familia):
        with familia.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false"))
        preload_all(familia)
        return familia

    def test_they_do_not_inherit_and_stay_editable(self, client, viejas, editor):
        assert specs(client, editor, 90)["cpu_modelo"] == ("1165G7", "erp_name")
        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 200
        assert specs(client, editor, 90)["ram_gb"] == (24, "erp_name")
        assert put(client, editor, 90, {"ram_gb": 64}).status_code == 200
        preload_all(viejas)
        assert specs(client, editor, 90)["ram_gb"] == (64, "manual")
        assert read(client, editor, 90)["variante_de"]["hereda"] is False

    def test_the_list_says_what_would_change_and_writes_nothing(self, viejas):
        with viejas.connect() as conn:
            antes = conn.execute(text("SELECT * FROM producto_specs ORDER BY item_id")).all()
            valores = conn.execute(text("SELECT count(*) FROM producto_spec_valores")).scalar_one()
        with Session(viejas) as session:
            lista = herencia_specs.listar(session)
        cambios = {(c.codigo, c.campo): (c.hoy, c.nuevo, c.origen) for c in lista.cambios}
        assert cambios[(f"{COD}-1T", "ram_gb")] == (24, 16, "base")
        assert cambios[(f"{COD}-1T", "disco_gb")] == (256, 1024, "codigo")
        assert not any(codigo == COD for codigo, _ in cambios)  # a base never changes
        assert lista.sin_entender == [f"{COD}-OB"]
        with viejas.connect() as conn:
            assert conn.execute(text("SELECT * FROM producto_specs ORDER BY item_id")).all() == antes
            assert conn.execute(text("SELECT count(*) FROM producto_spec_valores")).scalar_one() == valores

    def test_applying_needs_the_code_of_the_list_that_was_approved(self, client, viejas, reader):
        with Session(viejas) as session:
            lista = herencia_specs.listar(session)
            with pytest.raises(herencia_specs.ListaDistinta):
                herencia_specs.aplicar(session, "otra")
            session.rollback()
            herencia_specs.aplicar(session, lista.huella)
            session.commit()
            assert herencia_specs.listar(session).cambios == []
        assert specs(client, reader, 90)["ram_gb"] == (16, "base")

    def test_a_base_left_out_keeps_its_variants_as_they_are(self, client, viejas, reader):
        with Session(viejas) as session:
            lista = herencia_specs.listar(session, sin_bases=[COD])
            assert (lista.cambios, lista.variantes) == ([], [])
            herencia_specs.aplicar(session, lista.huella, sin_bases=[COD])
            session.commit()
        assert specs(client, reader, 90)["ram_gb"] == (24, "erp_name")

    def test_the_freedos_leftovers_are_chosen_by_their_own_code_and_listed_apart(self, client, pg, reader, monkeypatch):
        monkeypatch.setattr(herencia_specs, "SOBRANTES_DE", (COD,))
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB HP 255 16GB W11H")
            notebook(conn, 101, f"{COD}-24", "NB HP 255 I7-1165G7 24GB FREEDOS")
            notebook(conn, 102, f"{COD}-32WH", "NB HP 255 32GB W11H")
            notebook(conn, 103, f"{COD}-1T", "NB HP 255 1TB")
            notebook(conn, 104, "OTRO-24", "NB HP 255 24GB FREEDOS")  # same base, by its combo: not a leftover
            combo(conn, 104, 100)
        preload_all(pg)
        with pg.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false"))
            conn.execute(text("UPDATE producto_specs SET so_nombre = 'FreeDOS', so_edicion = NULL WHERE item_id = 103"))
        with Session(pg) as session:
            lista = herencia_specs.listar(session)
            assert lista.sobrantes == [(COD, f"{COD}-24", "NB HP 255 I7-1165G7 24GB FREEDOS")]
            assert lista.variantes == [102, 103, 104]
            cambios = {(c.codigo, c.campo): (c.hoy, c.nuevo) for c in lista.cambios}
            assert cambios[(f"{COD}-1T", "so_nombre")] == ("FreeDOS", "Windows")
            assert not any(codigo == f"{COD}-24" for codigo, _ in cambios)
            herencia_specs.aplicar(session, lista.huella)
            session.commit()
        assert read(client, reader, 101)["variante_de"]["hereda"] is False
        assert read(client, reader, 102)["variante_de"]["hereda"] is True
        assert specs(client, reader, 104)["so_nombre"][0] == "FreeDOS"  # its own title

    def test_the_list_also_says_what_the_preload_brings_by_itself(self, pg):
        with pg.begin() as conn:
            notebook(conn, 100, COD, "NB HP 255 16GB FDOS")
            notebook(conn, 200, "SOLA", "NB HP 255 W11H")
        preload_all(pg)
        a_mano = '{"pantalla_pulgadas": "manual", "pantalla_resolucion": "manual"}'
        with pg.begin() as conn:
            conn.execute(
                text(
                    "UPDATE producto_specs SET pantalla_pulgadas = 15, pantalla_resolucion = '1920x1080', "
                    "so_nombre = 'Windows', origenes = CAST(:o AS jsonb) WHERE item_id = 100"
                ),
                {"o": a_mano},
            )
            conn.execute(text("UPDATE producto_specs SET ram_gb = 64 WHERE item_id = 200"))
        with Session(pg) as session:
            lista = herencia_specs.listar(session)
        assert [(c.codigo, c.campo, c.hoy, c.nuevo) for c in lista.precarga] == [
            (COD, "pantalla_pulgadas", 15, 15.6),
            (COD, "so_nombre", "Windows", "FreeDOS"),
            ("SOLA", "ram_gb", 64, None),
        ]
        assert lista.cambios == []

    def test_the_backup_holds_every_row_it_touches_and_a_refused_code_leaves_no_file(self, viejas, tmp_path):
        # A new combo built on an old variant already follows it, so applying the old one changes it too.
        with viejas.begin() as conn:
            notebook(conn, 110, "OTRO-CODIGO", "NB OTRA")
            combo(conn, 110, 90)
        preload_all(viejas)
        archivo = tmp_path / "rows.json"
        with Session(viejas) as session:
            lista = herencia_specs.listar(session)
            assert ("OTRO-CODIGO", "cpu_modelo") in {(c.codigo, c.campo) for c in lista.cambios}
            with pytest.raises(herencia_specs.ListaDistinta):
                herencia_specs.aplicar(session, "otra", respaldo=archivo)
            assert not archivo.exists()
            session.rollback()
            herencia_specs.aplicar(session, lista.huella, respaldo=archivo)
            session.commit()
        respaldo = json.loads(archivo.read_text())
        assert {"90", "101", "102", "103", "110"} == set(respaldo)
        assert respaldo["90"]["ram_gb"] == 24


class TestNewItems:
    def test_a_new_variant_gets_its_specs_without_waiting_for_the_night(self, client, familia, reader):
        with familia.begin() as conn:
            notebook(conn, 104, f"{COD}-641T", "NB NUEVA")
            product(conn, 200, "PC ARMADA", cat_id=47)  # a PC waits for its combo, as before

        result = nuevos.run(CTX)

        assert (result.success, result.detail["creados"]) == (True, 1)
        nueva = specs(client, reader, 104)
        assert (nueva["ram_gb"], nueva["cpu_modelo"][1]) == ((64, "codigo"), "base")
        assert nuevos.run(CTX).detail["creados"] == 0

    def test_a_base_that_arrives_after_its_variant_still_reaches_it(self, client, pg, reader):
        with pg.begin() as conn:
            notebook(conn, 101, f"{COD}-1T", "NB NUEVA")
        nuevos.run(CTX)
        with pg.begin() as conn:
            notebook(conn, 100, COD)
        nuevos.run(CTX)
        assert specs(client, reader, 101)["ram_gb"] == (16, "base")

    def test_what_a_person_loaded_before_the_base_arrived_is_never_lost(self, client, pg, editor):
        with pg.begin() as conn:
            notebook(conn, 101, f"{COD}-1T", "NB NUEVA")
        nuevos.run(CTX)
        assert put(client, editor, 101, {"ram_gb": 24}).status_code == 200
        with pg.begin() as conn:
            notebook(conn, 100, COD)
        nuevos.run(CTX)

        assert specs(client, editor, 101)["ram_gb"] == (24, "manual")
        assert read(client, editor, 101)["variante_de"]["hereda"] is False
        with Session(pg) as session:
            lista = herencia_specs.listar(session)
            assert (f"{COD}-1T", "ram_gb", 24) in {(c.codigo, c.campo, c.hoy) for c in lista.cambios}
            herencia_specs.aplicar(session, lista.huella)
            session.commit()
        assert specs(client, editor, 101)["ram_gb"] == (16, "base")
        preload_all(pg)
        assert read(client, editor, 101)["variante_de"]["hereda"] is True
