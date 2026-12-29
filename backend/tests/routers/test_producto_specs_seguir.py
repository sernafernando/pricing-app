"""The "Sigue a la base" check (owner, 28/12): a person makes variants follow their base, or stop, after seeing what
changes; all the ones confirmed together or none, and it can be undone. Same harness as `test_producto_specs`."""

# ruff: noqa: F811 -- the fixtures are imported by name

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.scripts import herencia_specs
from app.services.producto_specs import seguir
from tests.routers.test_producto_specs import (  # noqa: F401
    BASE,
    editor,
    fields,
    mlpub_pg,
    pg,
    preload_all,
    read,
    reader,
)
from tests.routers.test_producto_specs_herencia import COD, combo, familia, notebook, put, specs  # noqa: F401

pytestmark = pytest.mark.postgres


@pytest.fixture()
def viejas(familia, admin_user):
    """90 (1T), 101 (32WP), 102 (WH) and 103 (OB: nobody understands it) do not follow base 100 yet."""
    with familia.begin() as conn:
        conn.execute(
            text("INSERT INTO usuarios (id, nombre, username) VALUES (:i, 'Ana', 'ana')"), {"i": admin_user.id}
        )
        conn.execute(text("UPDATE producto_specs SET hereda = false WHERE item_id <> 100"))
    preload_all(familia)
    return familia


def previa(client, headers, *ids, base=100):
    return client.get(f"{BASE}/{base}/herencia", headers=headers, params={"seguir": list(ids)})


def cambiar(client, headers, base=100, **body):
    return client.post(f"{BASE}/{base}/herencia", headers=headers, json=body)


def confirmar(client, headers, *ids, base=100, dejar=()):
    codigo = previa(client, headers, *ids, base=base).json()["codigo"] if ids else None
    return cambiar(client, headers, base, seguir=list(ids), dejar=list(dejar), codigo=codigo)


def historial(client, headers):
    return client.get(f"{BASE}/100/herencia/historial", headers=headers).json()


def filas(engine):
    with engine.connect() as conn:
        sql = "SELECT * FROM producto_specs ORDER BY item_id"
        sin = {"updated_at", "updated_by", "precargado_at"}
        return {r["item_id"]: {k: v for k, v in r.items() if k not in sin} for r in conn.execute(text(sql)).mappings()}


class TestPreview:
    def test_it_says_field_by_field_what_changes_and_writes_nothing(self, client, viejas, reader):
        antes = filas(viejas)
        body = previa(client, reader, 90, 101).json()
        assert filas(viejas) == antes
        assert [(v["item_id"], v["bloqueo"]) for v in body["variantes"]] == [(90, None), (101, None)]
        uno_t = {c["campo"]: (c["hoy"], c["nuevo"], c["origen"]) for c in body["variantes"][0]["cambios"]}
        assert uno_t["ram_gb"] == (24, 16, "base")
        assert "disco_gb" not in uno_t  # its code already said it: the title's 256 never got there
        assert uno_t["so_edicion"] == ("Pro", None, None)  # lost: its base is FreeDOS

    def test_a_code_nobody_understands_says_what_it_would_lose(self, client, viejas, reader):
        v = previa(client, reader, 103).json()["variantes"][0]
        assert v["bloqueo"] == "sin_entender"
        pierde = {c["campo"]: c["hoy"] for c in v["cambios"] if c["nuevo"] is None}
        assert pierde == {"ram_gb": 24, "disco_gb": 256, "so_nombre": "Windows", "so_edicion": "Pro"}

    def test_what_the_base_has_empty_is_not_lost_but_what_belongs_to_another_component_is(self, client, viejas, editor):
        """Owner, 28/12: an empty base value never erases the variant's. The 4 GB of a dedicated card are not the
        base's integrated one."""
        with viejas.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = 'NB SIN DATOS' WHERE item_id = 100"))
            conn.execute(text("DELETE FROM producto_specs WHERE item_id = 100"))
        assert put(client, editor, 90, {"gpu_tipo": "Dedicada", "gpu_vram_gb": 4}).status_code == 200
        preload_all(viejas)

        def pierde():
            cambios = previa(client, editor, 90).json()["variantes"][0]["cambios"]
            return {c["campo"] for c in cambios if c["nuevo"] is None}

        assert pierde() == set()
        assert put(client, editor, 100, {"gpu_tipo": "Integrada"}).status_code == 200
        assert pierde() == {"gpu_vram_gb"}

    def test_one_that_already_follows_a_variant_changes_with_it(self, client, viejas, reader):
        with viejas.begin() as conn:
            notebook(conn, 110, "OTRO-CODIGO", "NB OTRA")
            combo(conn, 110, 90)
        preload_all(viejas)
        otras = [v for v in previa(client, reader, 90).json()["variantes"] if not v["pedida"]]
        assert [v["item_id"] for v in otras] == [110] and otras[0]["cambios"]

    def test_only_the_variants_of_that_base(self, client, viejas, reader):
        assert previa(client, reader, 90, 999).status_code == 422
        assert previa(client, reader, 90, base=101).status_code == 422
        assert previa(client, reader, 90, base=999).status_code == 404


class TestFollow:
    def test_the_confirmed_ones_follow_and_the_others_stay(self, client, viejas, editor):
        antes = {i: specs(client, editor, i) for i in (102, 103)}
        response = confirmar(client, editor, 90, 101)
        assert response.status_code == 200, response.text
        assert {v["item_id"]: v["hereda"] for v in response.json()["variantes"]} == {
            90: True,
            101: True,
            102: False,
            103: False,
        }
        assert specs(client, editor, 90)["ram_gb"] == (16, "base")
        assert specs(client, editor, 101)["ram_gb"] == (32, "codigo")
        assert {i: specs(client, editor, i) for i in (102, 103)} == antes
        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 200
        assert specs(client, editor, 90)["ram_gb"] == (8, "base")

    def test_one_that_cannot_follow_stops_all_of_them(self, client, viejas, editor):
        antes = filas(viejas)
        response = confirmar(client, editor, 90, 103)
        assert response.status_code == 422 and f"{COD}-OB" in response.text
        assert filas(viejas) == antes
        assert historial(client, editor) == []

    def test_a_code_nobody_understands_follows_once_a_person_loaded_what_it_would_lose(self, client, viejas, editor):
        a_mano = {"ram_gb": 24, "disco_gb": 256, "so_nombre": "Windows", "so_edicion": "Pro"}
        assert put(client, editor, 103, a_mano).status_code == 200
        assert previa(client, editor, 103).json()["variantes"][0]["bloqueo"] is None
        assert confirmar(client, editor, 103).status_code == 200
        v = specs(client, editor, 103)
        assert {c: v[c] for c in a_mano} == {c: (valor, "manual") for c, valor in a_mano.items()}
        assert v["cpu_modelo"][1] == "base"

    def test_a_leftover_never_follows(self, client, pg, viejas, editor, monkeypatch):
        monkeypatch.setattr(seguir, "SOBRANTES_DE", (COD,))
        with viejas.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = 'NB 1TB FREEDOS' WHERE item_id = 90"))
        assert previa(client, editor, 90).json()["variantes"][0]["bloqueo"] == "sobrante"
        assert confirmar(client, editor, 90).status_code == 422

    @pytest.mark.parametrize("codigo", [None, "otro"])
    def test_it_needs_the_preview_that_was_confirmed(self, client, viejas, editor, codigo):
        assert cambiar(client, editor, seguir=[90], codigo=codigo).status_code == 409
        assert read(client, editor, 90)["variante_de"]["hereda"] is False

    def test_a_base_corrected_after_the_preview_asks_again(self, client, viejas, editor):
        codigo = previa(client, editor, 90).json()["codigo"]
        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 200
        assert cambiar(client, editor, seguir=[90], codigo=codigo).status_code == 409
        assert specs(client, editor, 90)["ram_gb"] == (24, "erp_name")

    def test_a_failure_halfway_changes_nothing(self, client, viejas, editor, monkeypatch):
        codigo = previa(client, editor, 90, 101).json()["codigo"]
        antes = filas(viejas)
        monkeypatch.setattr(seguir, "_anotar", lambda *a, **k: 1 / 0)
        assert cambiar(client, editor, seguir=[90, 101], codigo=codigo).status_code == 500
        assert filas(viejas) == antes


class TestStop:
    def test_it_keeps_every_value_it_has_and_is_edited_by_itself(self, client, familia, viejas, editor):
        assert put(client, editor, 100, no_aplica={"gpu_vram_gb": True}).status_code == 200
        assert confirmar(client, editor, 90, 101).status_code == 200
        antes = {i: {c: v for c, (v, _) in specs(client, editor, i).items()} for i in (90, 101)}

        assert cambiar(client, editor, dejar=[90, 101]).status_code == 200

        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 200
        preload_all(viejas)
        for item_id in (90, 101):
            body = read(client, editor, item_id)
            assert body["variante_de"]["hereda"] is False
            assert {c: v for c, (v, _) in fields(body).items()} == antes[item_id]
            assert fields(body)["gpu_vram_gb"] == (None, "no_aplica")
        assert put(client, editor, 90, {"ram_gb": 64}).status_code == 200
        assert specs(client, editor, 90)["ram_gb"] == (64, "manual")

    def test_what_came_from_its_own_title_stays_too(self, client, viejas, editor):
        """Where its base is empty the variant has its own data: stopping keeps it, whatever its title says later."""
        with viejas.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = 'NB SIN DATOS' WHERE item_id = 100"))
        preload_all(viejas)
        assert confirmar(client, editor, 90).status_code == 200
        antes = {c: v for c, (v, _) in specs(client, editor, 90).items()}
        assert antes["cpu_modelo"] is not None
        assert cambiar(client, editor, dejar=[90]).status_code == 200
        with viejas.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = 'NB R5-7520U 8GB D5 1TB' WHERE item_id = 90"))
        preload_all(viejas)
        assert {c: v for c, (v, _) in specs(client, editor, 90).items()} == antes

    def test_one_follows_and_another_stops_in_the_same_confirmation(self, client, viejas, editor):
        assert confirmar(client, editor, 90).status_code == 200
        assert confirmar(client, editor, 101, dejar=[90]).status_code == 200
        hereda = {v["item_id"]: v["hereda"] for v in read(client, editor, 100)["variantes"]}
        assert (hereda[90], hereda[101]) == (False, True)
        assert (historial(client, editor)[0]["siguen"], historial(client, editor)[0]["dejan"]) == (
            [f"{COD}-32WP"],
            [f"{COD}-1T"],
        )

    def test_what_is_already_so_is_refused(self, client, viejas, editor):
        assert cambiar(client, editor, dejar=[90]).status_code == 409
        assert confirmar(client, editor, 90).status_code == 200
        assert confirmar(client, editor, 90).status_code == 409
        assert cambiar(client, editor, seguir=[90], dejar=[90]).status_code == 422
        assert cambiar(client, editor).status_code == 422


class TestHistory:
    def test_who_and_when_and_undoing_puts_back_every_value(self, client, viejas, editor):
        antes = filas(viejas)
        assert confirmar(client, editor, 90, 101).status_code == 200
        (evento,) = historial(client, editor)
        assert (evento["usuario"], evento["siguen"], evento["dejan"]) == ("Ana", [f"{COD}-1T", f"{COD}-32WP"], [])
        assert evento["fecha"].endswith(("Z", "+00:00")) and evento["se_puede_deshacer"] is True

        response = client.post(f"{BASE}/100/herencia/historial/{evento['id']}/deshacer", headers=editor)

        assert response.status_code == 200, response.text
        assert filas(viejas) == antes
        deshecho, original = historial(client, editor)
        assert (deshecho["deshace"], deshecho["se_puede_deshacer"], deshecho["dejan"]) == (
            True,
            False,
            [f"{COD}-1T", f"{COD}-32WP"],
        )
        assert original["se_puede_deshacer"] is False

    def test_undoing_puts_back_what_hangs_from_the_variant_too(self, client, viejas, editor):
        with viejas.begin() as conn:
            for item_id in (110, 111):  # 110 follows its base 90; 111 does not
                notebook(conn, item_id, f"OTRO-{item_id}X", "NB OTRA I3-1215U 12GB")
                combo(conn, item_id, 90)
        preload_all(viejas)
        with viejas.begin() as conn:
            conn.execute(text("UPDATE producto_specs SET hereda = false WHERE item_id = 111"))
        preload_all(viejas)
        antes = filas(viejas)
        assert confirmar(client, editor, 90).status_code == 200
        despues = filas(viejas)
        assert despues[110] != antes[110] and despues[111] == antes[111]
        evento = historial(client, editor)[0]
        assert client.post(f"{BASE}/100/herencia/historial/{evento['id']}/deshacer", headers=editor).status_code == 200
        assert filas(viejas) == antes

    def test_undoing_a_stop_takes_what_the_base_says_today(self, client, viejas, editor):
        assert confirmar(client, editor, 90).status_code == 200
        assert cambiar(client, editor, dejar=[90]).status_code == 200
        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 200
        evento = historial(client, editor)[0]
        assert client.post(f"{BASE}/100/herencia/historial/{evento['id']}/deshacer", headers=editor).status_code == 200
        assert specs(client, editor, 90)["ram_gb"] == (8, "base")

    def test_only_the_last_word_on_a_variant_can_be_undone(self, client, viejas, editor):
        assert confirmar(client, editor, 90, 101).status_code == 200
        primero = historial(client, editor)[0]["id"]
        assert cambiar(client, editor, dejar=[90]).status_code == 200
        assert confirmar(client, editor, 90).status_code == 200
        assert [e["se_puede_deshacer"] for e in historial(client, editor)] == [True, False, False]
        antes = filas(viejas)
        url = f"{BASE}/100/herencia/historial"
        assert client.post(f"{url}/{primero}/deshacer", headers=editor).status_code == 409
        assert client.post(f"{url}/99999/deshacer", headers=editor).status_code == 404
        assert filas(viejas) == antes

    def test_what_a_person_loaded_since_is_never_undone(self, client, viejas, editor):
        assert confirmar(client, editor, 90).status_code == 200
        assert cambiar(client, editor, dejar=[90]).status_code == 200
        assert put(client, editor, 90, {"ram_gb": 64}).status_code == 200
        evento = historial(client, editor)[0]
        assert evento["se_puede_deshacer"] is False
        assert client.post(f"{BASE}/100/herencia/historial/{evento['id']}/deshacer", headers=editor).status_code == 409
        assert specs(client, editor, 90)["ram_gb"] == (64, "manual")

    def test_correcting_the_base_does_not_stop_the_undo(self, client, viejas, editor):
        antes = filas(viejas)[90]
        assert confirmar(client, editor, 90).status_code == 200
        assert put(client, editor, 100, {"ram_gb": 8}).status_code == 200
        evento = historial(client, editor)[0]
        assert client.post(f"{BASE}/100/herencia/historial/{evento['id']}/deshacer", headers=editor).status_code == 200
        assert filas(viejas)[90] == antes


def test_the_owners_list_leaves_out_and_names_the_ones_a_person_unticked(client, viejas, editor, monkeypatch, capsys):
    """Applying the big list never ties again what somebody unticked on purpose, nor what they undid."""
    assert confirmar(client, editor, 90, 101).status_code == 200
    assert cambiar(client, editor, dejar=[90]).status_code == 200
    assert confirmar(client, editor, 102).status_code == 200
    evento = historial(client, editor)[0]
    assert client.post(f"{BASE}/100/herencia/historial/{evento['id']}/deshacer", headers=editor).status_code == 200
    antes = filas(viejas)

    with Session(viejas) as session:
        lista = herencia_specs.listar(session)
        assert (lista.variantes, lista.cambios) == ([], [])
        assert [codigo for _, codigo, _ in lista.destildadas] == [f"{COD}-1T", f"{COD}-WH"]
        assert [codigo for _, codigo, _ in lista.sin_entender] == [f"{COD}-OB"]
        herencia_specs.aplicar(session, lista.huella)
        session.commit()
    assert filas(viejas) == antes

    @contextmanager
    def base():
        with Session(viejas) as session:
            yield session

    monkeypatch.setattr(herencia_specs, "get_background_db", base)
    monkeypatch.setattr("sys.argv", ["herencia_specs"])
    herencia_specs.main()
    salida = capsys.readouterr()
    assert salida.out.count("destildada por una persona: no sigue a la base") == 2
    assert f"destildadas: {COD}-1T, {COD}-WH" in salida.err

    # Ticked again, it follows its base and is not named any more.
    assert confirmar(client, editor, 90).status_code == 200
    with Session(viejas) as session:
        assert [codigo for _, codigo, _ in herencia_specs.listar(session).destildadas] == [f"{COD}-WH"]


def test_reading_is_not_enough_to_change_it(client, viejas, reader):
    assert previa(client, reader, 90).status_code == 200
    assert historial(client, reader) == []
    assert confirmar(client, reader, 90).status_code == 403
    assert client.post(f"{BASE}/100/herencia/historial/1/deshacer", headers=reader).status_code == 403


def test_the_preview_and_the_change_are_the_nightly_rule(client, viejas, editor):
    """What a confirmation leaves is what the pre-load keeps: the next one changes nothing."""
    assert confirmar(client, editor, 90, 101, 102).status_code == 200
    assert preload_all(viejas)["actualizados"] == 0
