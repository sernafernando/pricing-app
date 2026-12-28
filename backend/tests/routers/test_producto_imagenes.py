"""The "Imágenes" tab of the ABM: photo, marked screen, logos, and one image per product of a notebook's family.

Same harness as `test_producto_specs`; the files go to a temporary folder and the photos are drawn here.
"""

# ruff: noqa: F811 -- the fixtures are imported by name

from __future__ import annotations

import io
import zipfile

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.miniatura import MiniaturaFoto, MiniaturaLogo
from app.models.permiso import Permiso, RolPermisoBase
from app.routers import producto_imagenes
from app.services.miniaturas import store
from tests.routers.test_producto_specs import editor, mlpub_pg, preload_all, product, reader  # noqa: F401
from tests.routers.test_producto_specs import pg as specs_pg  # noqa: F401
from tests.routers.test_producto_specs_herencia import COD, notebook, put

pytestmark = pytest.mark.postgres

BASE = "/api/producto-imagenes"
PANTALLA = [[200, 100], [1000, 100], [1000, 600], [200, 600]]
AZUL_FRANJA = (0, 64, 216)


def archivo(size=(1200, 900), color="gray", formato="PNG", pantalla=None) -> bytes:
    imagen = Image.new("RGB", size, color)
    if pantalla:
        ImageDraw.Draw(imagen).polygon([tuple(p) for p in PANTALLA], fill=pantalla)
    salida = io.BytesIO()
    imagen.save(salida, formato)
    return salida.getvalue()


@pytest.fixture()
def pg(specs_pg, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MINIATURAS_UPLOADS_DIR", str(tmp_path / "miniaturas"))
    for model in (MiniaturaFoto, MiniaturaLogo):
        model.__table__.create(bind=specs_pg, checkfirst=True)
    return specs_pg


@pytest.fixture()
def familia(pg):
    """Base 100 (16 GB, 512 GB, FreeDOS, 14" WUXGA, Ryzen 5) with variants -1T, -32WP and -OB."""
    with pg.begin() as conn:
        notebook(conn, 100, COD)
        for item_id, sufijo in ((101, "1T"), (102, "32WP"), (103, "OB")):
            sistema = {"1T": "FDOS", "32WP": "W11P", "OB": ""}[sufijo]
            notebook(conn, item_id, f"{COD}-{sufijo}", f"NB LENOVO E14 R5-230 {sistema}")
    preload_all(pg)
    return pg


def leer(client, headers, item_id=100):
    response = client.get(f"{BASE}/{item_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def subir(client, headers, que, contenido, item_id=100, **data):
    return client.put(
        f"{BASE}/{item_id}/{que}", headers=headers, files={"archivo": ("a.png", contenido, "image/png")}, data=data
    )


def marcar(client, headers, item_id=100, esquinas=PANTALLA, pantalla="negra", version=None):
    foto = leer(client, headers, item_id)["foto"] or {"version": "ninguna"}
    return client.put(
        f"{BASE}/{item_id}/pantalla",
        headers=headers,
        json={"esquinas": esquinas, "pantalla": pantalla, "version": version or foto["version"]},
    )


def completar(client, headers, item_id=100, pantalla="negra", color=None, linea="Ryzen 5"):
    assert subir(client, headers, "foto", archivo(pantalla=color), item_id).status_code == 200
    assert marcar(client, headers, item_id, pantalla=pantalla).status_code == 200
    assert subir(client, headers, "logo", archivo((300, 300), "red"), item_id, linea=linea).status_code == 200


def por_codigo(body):
    return {i["codigo"].removeprefix(COD): i for i in body["imagenes"]}


def imagen(client, headers, variante, item_id=100):
    response = client.get(f"{BASE}/{item_id}/zip", headers=headers)
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        return Image.open(z.open(f"{variante}.png")).convert("RGB")


def _con(fallar, metodo, guardar):
    """`guardar` with one method of its own session replaced."""

    def envuelto(db, *args):
        setattr(db, metodo, fallar.__get__(db))
        return guardar(db, *args)

    return envuelto


def quitar_edicion(db):
    permiso = db.query(Permiso).filter(Permiso.codigo == "productos.editar_specs").one()
    db.query(RolPermisoBase).filter(RolPermisoBase.permiso_id == permiso.id).delete()
    db.commit()


def files(tmp_path):
    return sorted(p.name for p in (tmp_path / "miniaturas").glob("*"))


class TestSteps:
    def test_photo_then_screen_then_logo(self, client, familia, editor):
        body = leer(client, editor)
        assert (body["foto"], body["falta"], body["listas"]) == (None, "foto", 0)
        assert (body["procesador"], body["pantalla"], body["logo"]) == ("AMD Ryzen 5", '14" WUXGA', None)

        body = subir(client, editor, "foto", archivo((2400, 1800))).json()
        assert (body["foto"]["ancho"], body["foto"]["alto"], body["foto"]["esquinas"]) == (1200, 900, None)
        assert (body["falta"], body["listas"]) == ("esquinas", 0)

        body = marcar(client, editor).json()
        assert (body["falta"], body["listas"], body["foto"]["esquinas"]) == (None, 0, PANTALLA)
        assert por_codigo(body)[""]["problema"] == "Falta el logo de Ryzen 5"

        body = subir(client, editor, "logo", archivo((300, 300)), linea="Ryzen 5").json()
        assert (body["logo"], body["listas"]) == ("manual", 2)

    def test_a_new_photo_has_to_be_marked_again_and_the_old_file_goes(self, client, familia, editor, tmp_path):
        completar(client, editor, pantalla="windows")
        antes = files(tmp_path)
        body = subir(client, editor, "foto", archivo(color="white")).json()
        assert (body["foto"]["esquinas"], body["foto"]["pantalla"], body["falta"]) == (None, "negra", "esquinas")
        despues = files(tmp_path)
        assert len(antes) == len(despues) == 2 and antes != despues

    def test_a_refused_file_changes_nothing(self, client, familia, editor, tmp_path, monkeypatch):
        completar(client, editor)
        antes, version = files(tmp_path), leer(client, editor)["foto"]["version"]
        assert subir(client, editor, "foto", b"<svg></svg>").status_code == 422
        assert subir(client, editor, "foto", archivo((1200, 100))).status_code == 422
        assert subir(client, editor, "logo", archivo((800, 20)), linea="Ryzen 5").status_code == 422
        monkeypatch.setattr(settings, "MINIATURAS_MAX_FILE_SIZE_MB", 0)
        assert subir(client, editor, "foto", archivo()).status_code == 413
        assert (files(tmp_path), leer(client, editor)["foto"]["version"]) == (antes, version)

    @pytest.mark.parametrize(
        "esquinas",
        [
            [[1000, 100], [200, 100], [1000, 600], [200, 600]],  # crossed
            [[200, 100], [1300, 100], [1000, 600], [200, 600]],  # outside
            [[200, 100], [210, 100], [210, 110], [200, 110]],  # a dot
        ],
    )
    def test_corners_that_are_not_a_screen(self, client, familia, editor, esquinas):
        subir(client, editor, "foto", archivo())
        assert marcar(client, editor, esquinas=esquinas).status_code == 422
        assert leer(client, editor)["falta"] == "esquinas"

    def test_the_marks_of_a_photo_that_was_replaced_are_refused(self, client, familia, editor):
        vieja = subir(client, editor, "foto", archivo()).json()["foto"]["version"]
        subir(client, editor, "foto", archivo(color="white"))
        assert marcar(client, editor, version=vieja).status_code == 409
        assert leer(client, editor)["falta"] == "esquinas"

    def test_the_screen_needs_a_photo_and_the_logo_its_line(self, client, familia, editor):
        assert marcar(client, editor).status_code == 409
        assert subir(client, editor, "logo", archivo(), linea="Core i5").status_code == 409


class TestFiles:
    def test_a_half_written_file_is_removed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "MINIATURAS_UPLOADS_DIR", str(tmp_path / "miniaturas"))
        with pytest.raises(TypeError):
            store.escribir_archivo("not bytes", "jpg")  # fails in the write, once the file is open
        assert files(tmp_path) == []

    @pytest.mark.parametrize(("falla", "quedan"), [("execute", 1), ("commit", 2)])
    def test_a_failed_save_keeps_the_files_a_row_may_point_to(
        self, client, familia, editor, tmp_path, monkeypatch, falla, quedan
    ):
        """After a failed commit nobody knows if the row went in: an extra file is harmless, a missing one is not."""
        subir(client, editor, "foto", archivo())
        original = getattr(Session, falla)

        def fallar(self, *args, **kwargs):
            if falla == "commit" and not self.in_transaction() or falla == "execute" and "INSERT" not in str(args[0]):
                return original(self, *args, **kwargs)
            raise RuntimeError("cut")

        monkeypatch.setattr(producto_imagenes, "_guardar", _con(fallar, falla, producto_imagenes._guardar))
        assert subir(client, editor, "foto", archivo(color="white")).status_code == 500
        assert len(files(tmp_path)) == quedan


class TestWhatEachImageSays:
    def test_each_variant_says_its_own_and_an_unknown_code_says_what_is_missing(self, client, familia, editor):
        completar(client, editor)
        otra = "828132065533"
        with familia.begin() as conn:
            notebook(conn, 200, otra, 'NB LENOVO R7-7730U 16GB D4 512GB SSD 14" WUXGA W11H')
        preload_all(familia)
        completar(client, editor, 200, "windows", "#00ff00", linea="Ryzen 7")

        body = leer(client, editor)
        v = por_codigo(body)
        assert (v["-1T"]["ram_gb"], v["-1T"]["disco_gb"], v["-1T"]["so_nombre"]) == (16, 1024, "FreeDOS")
        assert (v["-32WP"]["ram_gb"], v["-32WP"]["so_edicion"], v["-32WP"]["problema"]) == (32, "Pro", None)
        assert v["-OB"]["problema"] == "No se entiende «OB». Faltan RAM, disco y sistema"
        assert (v["-OB"]["cargar_en"], v["-OB"]["version"]) == (103, None)
        assert body["listas"] == 3

        assert put(client, editor, 103, {"ram_gb": 8, "disco_gb": 256, "so_nombre": "FreeDOS"}).status_code == 200
        assert por_codigo(leer(client, editor))["-OB"]["problema"] is None

    def test_windows_needs_a_photo_that_shows_it_with_the_same_shape(self, client, familia, editor):
        completar(client, editor)
        falta = "Falta una foto con Windows de una pantalla de la misma forma"
        assert por_codigo(leer(client, editor))["-32WP"]["problema"] == falta
        with familia.begin() as conn:
            notebook(conn, 200, "OTRA")
        preload_all(familia)
        subir(client, editor, "foto", archivo(), 200)
        marcar(client, editor, 200, [[200, 100], [1000, 100], [1000, 500], [200, 500]], "windows")  # 2:1, not 1.6:1
        assert por_codigo(leer(client, editor))["-32WP"]["problema"] == falta
        marcar(client, editor, 200, pantalla="windows")
        assert por_codigo(leer(client, editor))["-32WP"]["problema"] is None

    def test_the_edition_and_the_kind_of_disk_are_not_left_out_in_silence(self, client, familia, editor):
        completar(client, editor, pantalla="windows")
        put(client, editor, 100, {"so_nombre": "Windows", "so_edicion": None, "disco_tipo": None})
        base = por_codigo(leer(client, editor))[""]
        assert (base["problema"], base["cargar_en"]) == ("Faltan edición de Windows y tipo de disco", 100)
        put(client, editor, 100, no_aplica={"so_edicion": True, "disco_tipo": True})
        assert por_codigo(leer(client, editor))[""]["problema"] is None

    def test_a_system_without_image_and_a_fact_missing_in_the_base(self, client, familia, editor):
        completar(client, editor)
        put(client, editor, 100, {"so_nombre": "Linux"})
        assert por_codigo(leer(client, editor))[""]["problema"] == "No hay imagen para Linux"
        put(client, editor, 100, {"pantalla_resolucion": None})
        base = por_codigo(leer(client, editor))[""]
        assert (base["problema"], base["cargar_en"]) == ("Falta tamaño y resolución de pantalla", 100)

    def test_a_variant_that_does_not_follow_its_base_yet_is_drawn_by_the_rule(self, client, familia, editor):
        completar(client, editor)
        with familia.begin() as conn:
            conn.execute(
                text(
                    "UPDATE producto_specs SET hereda = false, disco_gb = 256, cpu_linea = 'Core i5' WHERE item_id = 101"
                )
            )
        v = por_codigo(leer(client, editor))["-1T"]
        assert (v["disco_gb"], v["problema"]) == (1024, None)

    def test_a_correction_in_the_base_changes_the_version_of_every_image(self, client, familia, editor):
        completar(client, editor)
        antes = {c: i["version"] for c, i in por_codigo(leer(client, editor)).items() if i["version"]}
        put(client, editor, 100, {"pantalla_pulgadas": 13.3})
        despues = {c: i["version"] for c, i in por_codigo(leer(client, editor)).items() if i["version"]}
        assert antes.keys() == despues.keys() and all(antes[c] != despues[c] for c in antes)

    def test_only_the_base_notebook_has_images(self, client, familia, editor):
        with familia.begin() as conn:
            product(conn, 300, "PC ARMADA", cat_id=47)
        assert client.get(f"{BASE}/101", headers=editor).status_code == 409
        assert COD in client.get(f"{BASE}/101", headers=editor).json()["error"]["message"]
        assert client.get(f"{BASE}/300", headers=editor).status_code == 409
        assert client.get(f"{BASE}/999", headers=editor).status_code == 404


def de_fabrica(tmp_path, nombre="ryzen-5", color="yellow"):
    carpeta = tmp_path / "miniaturas" / "fabrica"
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / f"{nombre}.png").write_bytes(archivo((300, 300), color))


def test_a_photo_without_its_screen_marked_has_no_corners_in_the_database(client, familia, editor):
    subir(client, editor, "foto", archivo())
    with familia.begin() as conn:
        assert conn.execute(text("SELECT esquinas IS NULL FROM miniaturas_fotos")).scalar() is True


def test_an_upload_is_prepared_without_holding_a_database_connection(client, familia, editor, monkeypatch):
    tomadas = []
    for nombre in ("normalizar_foto", "normalizar_logo"):
        normalizar = getattr(producto_imagenes.dibujo, nombre)

        def espiar(contenido, normalizar=normalizar):
            tomadas.append(familia.pool.checkedout())
            return normalizar(contenido)

        monkeypatch.setattr(producto_imagenes.dibujo, nombre, espiar)
    assert subir(client, editor, "foto", archivo()).status_code == 200
    assert subir(client, editor, "logo", archivo((300, 300)), linea="Ryzen 5").status_code == 200
    assert tomadas == [0, 0]


class TestFactoryLogos:
    def test_a_factory_logo_needs_no_upload_one_by_hand_wins_and_can_be_undone(self, client, familia, editor, tmp_path):
        de_fabrica(tmp_path)
        subir(client, editor, "foto", archivo())
        body = marcar(client, editor).json()
        assert (body["logo"], body["logo_fabrica"], body["listas"]) == ("fabrica", True, 2)
        assert imagen(client, editor, COD).getpixel((60, 215)) == (255, 255, 0)
        antes = por_codigo(body)[""]["version"]

        body = subir(client, editor, "logo", archivo((300, 300), "red"), linea="Ryzen 5").json()
        assert (body["logo"], por_codigo(body)[""]["version"] == antes) == ("manual", False)
        assert imagen(client, editor, COD).getpixel((60, 215)) == (255, 0, 0)
        assert len(list((tmp_path / "miniaturas").glob("*.png"))) == 1

        body = client.delete(f"{BASE}/100/logo?linea=Ryzen 5", headers=editor).json()
        assert (body["logo"], por_codigo(body)[""]["version"]) == ("fabrica", antes)
        assert list((tmp_path / "miniaturas").glob("*.png")) == []
        assert (tmp_path / "miniaturas" / "fabrica" / "ryzen-5.png").is_file()

    def test_going_back_needs_a_factory_logo_the_same_line_and_the_permission(
        self, client, familia, editor, tmp_path, db
    ):
        completar(client, editor)
        assert client.delete(f"{BASE}/100/logo?linea=Ryzen 5", headers=editor).status_code == 409
        assert leer(client, editor)["logo"] == "manual"
        de_fabrica(tmp_path)
        assert client.delete(f"{BASE}/100/logo?linea=Ryzen 7", headers=editor).status_code == 409
        quitar_edicion(db)
        assert client.delete(f"{BASE}/100/logo?linea=Ryzen 5", headers=editor).status_code == 403

    def test_a_replaced_factory_file_changes_the_version(self, client, familia, editor, tmp_path):
        de_fabrica(tmp_path)
        subir(client, editor, "foto", archivo())
        antes = por_codigo(marcar(client, editor).json())[""]["version"]
        assert por_codigo(leer(client, editor))[""]["version"] == antes
        de_fabrica(tmp_path, color="lime")
        assert por_codigo(leer(client, editor))[""]["version"] != antes

    def test_a_factory_file_that_disappears_while_drawing_is_a_known_error(self, familia, tmp_path):
        de_fabrica(tmp_path)
        with Session(familia) as db:
            leida = store.leer(db, 100)
        (tmp_path / "miniaturas" / "fabrica" / "ryzen-5.png").unlink()
        with pytest.raises(store.SinArchivo):
            store.leer_logo(leida.logos, "Ryzen 5")

    def test_a_server_without_the_factory_folder_is_logged(self, client, familia, editor, tmp_path, monkeypatch):
        avisos = []
        monkeypatch.setattr(store.logger, "error", lambda mensaje, *args: avisos.append(mensaje))
        leer(client, editor)
        assert len(avisos) == 1
        de_fabrica(tmp_path)
        leer(client, editor)
        assert len(avisos) == 1

    @pytest.mark.parametrize("quedan", [0, 1, 20, 40, 200])
    def test_a_damaged_file_is_a_missing_one(self, client, familia, editor, tmp_path, quedan):
        completar(client, editor)
        de_fabrica(tmp_path)
        client.delete(f"{BASE}/100/logo?linea=Ryzen 5", headers=editor)
        logo = tmp_path / "miniaturas" / "fabrica" / "ryzen-5.png"
        foto = next((tmp_path / "miniaturas").glob("*.jpg"))
        for roto in (logo, foto):
            entero = roto.read_bytes()
            roto.write_bytes(entero[:quedan])
            for ruta in ("100", "zip"):
                response = client.get(f"{BASE}/100/{ruta}", headers=editor)
                assert response.status_code == 404, response.text
                assert "Subilo de nuevo" in response.json()["error"]["message"]
            roto.write_bytes(entero)
        assert client.get(f"{BASE}/100/100", headers=editor).status_code == 200

    def test_a_link_to_outside_the_folder_is_as_if_it_were_not_there(self, client, familia, editor, tmp_path):
        fuera = tmp_path / "fuera"
        fuera.mkdir()
        (fuera / "ryzen-5.png").write_bytes(archivo((300, 300)))
        subir(client, editor, "foto", archivo())
        (tmp_path / "miniaturas" / "fabrica").symlink_to(fuera)
        body = marcar(client, editor).json()
        assert (body["logo"], body["logo_fabrica"], body["listas"]) == (None, False, 0)
        assert por_codigo(body)[""]["problema"] == "Falta el logo de Ryzen 5"
        assert subir(client, editor, "logo", archivo((300, 300)), linea="Ryzen 5").json()["listas"] == 2

    def test_a_processor_that_contradicts_itself_has_no_logo_and_says_it(self, client, familia, editor, tmp_path):
        de_fabrica(tmp_path)
        subir(client, editor, "foto", archivo())
        marcar(client, editor)
        put(client, editor, 100, {"cpu_marca": "Intel"})
        body = leer(client, editor)
        base = por_codigo(body)[""]
        assert (base["problema"], base["cargar_en"]) == ("El procesador no cuadra: Intel con Ryzen 5", 100)
        assert (body["listas"], body["linea"], body["logo"], body["procesador"]) == (0, None, None, "Intel Ryzen 5")
        assert subir(client, editor, "logo", archivo(), linea="Ryzen 5").status_code == 409


class TestWindowsVersion:
    @pytest.mark.parametrize(
        ("titulo", "dice"),
        [
            ("NB LENOVO E14 R5-230 W10P", "Windows 10 Pro"),
            ("NB LENOVO E14 R5-230 W11 PRO", "Windows 11 Pro"),
            ("NB LENOVO E14 R5-230 WP", "Windows Pro"),
        ],
    )
    def test_the_image_says_the_version_of_the_title(self, familia, titulo, dice):
        with familia.begin() as conn:
            conn.execute(text("UPDATE productos_erp SET descripcion = :t WHERE item_id = 102"), {"t": titulo})
        with Session(familia) as db:
            [imagen] = [i for i in store.leer(db, 100).imagenes if i.item_id == 102]
        assert imagen.franjas[3] == dice


class TestDrawing:
    def test_black_screen_logo_and_strips(self, client, familia, editor):
        completar(client, editor)
        freedos = imagen(client, editor, COD)
        assert freedos.size == (1200, 1200)
        assert freedos.getpixel((600, 500)) == (0, 0, 0)
        assert freedos.getpixel((60, 215)) == (255, 0, 0)  # the logo
        franjas = [freedos.getpixel((750, y)) == AZUL_FRANJA for y in (215, 329, 443, 557)]
        assert franjas == [True, True, True, False]  # RAM, disk, screen, and no Windows

    def test_the_windows_screen_of_another_photo_goes_in_the_marked_corners(self, client, familia, editor):
        completar(client, editor)
        with familia.begin() as conn:
            notebook(conn, 200, "OTRA")
        preload_all(familia)
        completar(client, editor, 200, "windows", "#00ff00")
        windows = imagen(client, editor, f"{COD}-32WP")
        r, g, b = windows.getpixel((600, 600))
        assert g > 240 and r < 15 and b < 15
        assert windows.getpixel((750, 557)) == AZUL_FRANJA  # "Windows 11 Pro"
        assert max(windows.getpixel((100, 600))) < 140  # the frame is still this base's photo

    def test_the_preview_is_small_and_an_image_that_cannot_be_drawn_is_404(self, client, familia, editor):
        completar(client, editor)
        previa = client.get(f"{BASE}/100/100", headers=editor)
        assert (previa.headers["content-type"], len(previa.content) < 60_000) == ("image/jpeg", True)
        assert client.get(f"{BASE}/100/103", headers=editor).status_code == 404

    def test_the_zip_has_every_ready_image_by_its_code(self, client, familia, editor):
        assert client.get(f"{BASE}/100/zip", headers=editor).status_code == 409
        completar(client, editor)
        response = client.get(f"{BASE}/100/zip", headers=editor)
        assert f"{COD}-imagenes.zip" in response.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            assert sorted(z.namelist()) == [f"{COD}-1T.png", f"{COD}.png"]
            assert Image.open(z.open(f"{COD}.png")).size == (1200, 1200)

    def test_a_photo_or_logo_lost_on_disk_is_asked_again(self, client, familia, editor, tmp_path):
        completar(client, editor)
        for f in (tmp_path / "miniaturas").glob("*.png"):
            f.unlink()
        assert por_codigo(leer(client, editor))[""]["problema"] == "Falta el logo de Ryzen 5"
        for f in (tmp_path / "miniaturas").glob("*.jpg"):
            f.unlink()
        body = leer(client, editor)
        assert (body["foto"], body["falta"], body["listas"]) == (None, "foto", 0)
        assert client.get(f"{BASE}/100/foto", headers=editor).status_code == 404

    def test_the_lost_photo_of_another_base_only_holds_the_windows_images(self, client, familia, editor, tmp_path):
        completar(client, editor)
        with familia.begin() as conn:
            notebook(conn, 200, "OTRA")
        preload_all(familia)
        propias = files(tmp_path)
        completar(client, editor, 200, "windows", "#00ff00")
        assert leer(client, editor)["listas"] == 3
        for f in (tmp_path / "miniaturas").glob("*.jpg"):
            if f.name not in propias:
                f.unlink()
        assert leer(client, editor)["listas"] == 2
        assert client.get(f"{BASE}/100/zip", headers=editor).status_code == 200

    def test_only_the_version_asked_for_is_kept_by_the_browser(self, client, familia, editor):
        completar(client, editor)
        body = leer(client, editor)
        for ruta, version in ((100, por_codigo(body)[""]["version"]), ("foto", body["foto"]["version"])):
            pedir = lambda v: client.get(f"{BASE}/100/{ruta}?v={v}", headers=editor).headers["cache-control"]  # noqa: E731, B023
            assert "immutable" in pedir(version)
            assert pedir("vieja") == "no-store"

    def test_the_connections_go_back_before_drawing(self, client, familia, editor, monkeypatch):
        completar(client, editor)
        abiertas = []
        original = store.Dibujante.dibujar

        def dibujar(self, imagen):
            abiertas.append(familia.pool.checkedout())
            return original(self, imagen)

        monkeypatch.setattr(store.Dibujante, "dibujar", dibujar)
        assert client.get(f"{BASE}/100/zip", headers=editor).status_code == 200
        assert client.get(f"{BASE}/100/100", headers=editor).status_code == 200
        assert abiertas == [0, 0, 0]


class TestPermissions:
    def test_a_reader_looks_and_downloads_but_does_not_change(self, client, familia, editor, db):
        completar(client, editor)
        quitar_edicion(db)
        assert leer(client, editor)["can_edit"] is False
        assert client.get(f"{BASE}/100/zip", headers=editor).status_code == 200
        assert subir(client, editor, "foto", archivo()).status_code == 403
        assert marcar(client, editor).status_code == 403
        assert subir(client, editor, "logo", archivo(), linea="Ryzen 5").status_code == 403

    def test_without_permission_nothing_is_served(self, client, familia, admin_auth_headers):
        for ruta in ("100", "100/foto", "100/zip", "100/100"):
            assert client.get(f"{BASE}/{ruta}", headers=admin_auth_headers).status_code == 403
            assert client.get(f"{BASE}/{ruta}").status_code in (401, 403)
