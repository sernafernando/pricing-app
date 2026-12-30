"""Calculating and saving a price over the Costo TP (Publicaciones ML, stage 2).

The user chooses the cost of the calculation. The price is the product's, one for every store, so a save over the
Costo TP that also moves another store's publications is refused until it is confirmed. Without `sobre_costo` every
endpoint answers and writes exactly what it always did. Invented data.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.models.comision_versionada import ComisionAdicionalCuota, ComisionBase, ComisionVersion
from app.models.ml_publications import MlItem, MlItemProductLink
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.producto import ProductoERP, ProductoPricing
from app.models.publicacion_ml import PublicacionML
from app.services.combos.componentes import CombosNoSincronizados
from app.services.ml_orders_ingestion.tp_cost_resolver import CostoTpHoy
from app.services.ml_publications.view import costo_tp
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("costo_si_lista")

ITEM, SIN_TP, SOLO_TP = 9841, 9842, 9843
COSTO_SI, COSTO_TP = 50_000.0, 40_000.0
AHORA = datetime(2026, 12, 30, tzinfo=UTC)
TP, GAUSS = 471846, 57997
CUOTAS = ("precio_3_cuotas", "precio_6_cuotas", "precio_9_cuotas", "precio_12_cuotas")


@pytest.fixture(autouse=True)
def mundo(db, monkeypatch, rol_ventas, grant_permiso):
    for codigo in ("productos.ver", "productos.editar_precio_clasica", "ml_metricas.ver_ganancia"):
        grant_permiso(rol_ventas, codigo)
    version = ComisionVersion(nombre="Test", fecha_desde=date(2000, 1, 1), activo=True)
    db.add(version)
    db.flush()
    db.add(ComisionBase(version_id=version.id, grupo_id=1, comision_base=12.0))
    for cuotas, adicional in ((3, 5.0), (6, 9.0), (9, 13.0), (12, 17.0)):
        db.add(ComisionAdicionalCuota(version_id=version.id, cuotas=cuotas, adicional=adicional))
    db.add(MlTiendaOficial(store_id=TP, nombre="TP-Link", clave="tplink", orden=1, activa=True))
    db.add(MlTiendaOficial(store_id=GAUSS, nombre="Gauss", clave=None, orden=0, activa=True))
    for item_id in (ITEM, SIN_TP, SOLO_TP):
        db.add(
            ProductoERP(
                item_id=item_id, codigo=f"C{item_id}", descripcion=f"Producto {item_id}", marca="TP-LINK",
                costo=COSTO_SI, moneda_costo="ARS", iva=21.0, envio=0.0, activo=True,
            )
        )  # fmt: skip
    db.flush()
    publicar(db, "MLA1", ITEM, 4, TP)
    publicar(db, "MLA2", ITEM, 4, GAUSS)
    publicar(db, "MLA3", ITEM, 17, GAUSS)
    publicar(db, "MLA4", ITEM, 12, GAUSS)
    publicar(db, "MLA5", ITEM, 14, None)
    publicar(db, "MLA6", ITEM, 4, GAUSS, status="paused")
    publicar(db, "MLA7", SOLO_TP, 4, TP)
    publicar(db, "MLA8", SOLO_TP, 12, GAUSS)
    db.flush()

    def fake(db, item_ids):
        return {i: CostoTpHoy(COSTO_TP, "ARS", None, COSTO_TP, "lista8") for i in item_ids if i != SIN_TP}

    monkeypatch.setattr(costo_tp, "costos_hoy", fake)


def publicar(db, mla: str, item_id: int, lista: int, store, status: str = "active") -> None:
    db.add(MlItem(item_id=mla, status=status, official_store_id=store))
    db.add(PublicacionML(mla=mla, item_id=item_id, pricelist_id=lista, activo=True))


def precio_por_markup(client, headers, item_id=ITEM, **extra):
    body = {"item_id": item_id, "pricelist_id": 4, "markup_objetivo": 30.0, "adicional_markup": 0, **extra}
    return client.post("/api/precios/calcular-por-markup", json=body, headers=headers)


def guardar(client, headers, item_id=ITEM, precio=120_000, **extra):
    params = {"item_id": item_id, "precio": precio, "recalcular_cuotas": True, **extra}
    return client.post("/api/precios/set-rapido", params=params, headers=headers)


def markup_de(client, headers, precio, lista, **extra) -> float:
    params = {"item_id": ITEM, "precio": precio, "pricelist_id": lista, **extra}
    r = client.get("/api/precios/calcular-markup", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["markup"]


def guardado(db, item_id=ITEM) -> ProductoPricing | None:
    db.expire_all()
    return db.query(ProductoPricing).filter(ProductoPricing.item_id == item_id).first()


def test_a_markup_over_the_costo_tp_gives_the_price_with_that_markup_over_it(client, auth_headers):
    si = precio_por_markup(client, auth_headers).json()
    r = precio_por_markup(client, auth_headers, sobre_costo="tp")

    assert r.status_code == 200, r.text
    assert (si["costo_ars"], r.json()["costo_ars"]) == (
        None,
        COSTO_TP,
    )  # the list cost stays hidden, the TP one is seen
    assert r.json()["precio"] < si["precio"]
    assert markup_de(client, auth_headers, r.json()["precio"], 4, sobre_costo="tp") == pytest.approx(30, abs=0.1)
    assert markup_de(client, auth_headers, si["precio"], 4) == pytest.approx(30, abs=0.1)


def test_the_cuotas_of_the_save_aim_at_the_markup_over_the_chosen_cost(client, auth_headers, db):
    r = guardar(client, auth_headers, sobre_costo="tp", otras_tiendas_confirmadas=3)
    assert r.status_code == 200, r.text

    objetivo = markup_de(client, auth_headers, 120_000, 4, sobre_costo="tp")
    fila = guardado(db)
    for campo, lista in zip(CUOTAS, (17, 14, 13, 23)):
        logrado = markup_de(client, auth_headers, getattr(fila, campo), lista, sobre_costo="tp")
        assert logrado == pytest.approx(objetivo + 4, abs=0.1), campo  # + the global extra of the cuotas
    # What is stored and answered as "markup" is still the one over the costo SI.
    assert fila.markup_calculado == pytest.approx(markup_de(client, auth_headers, 120_000, 4), abs=0.01)
    assert r.json()["markup"] == pytest.approx(fila.markup_calculado, abs=0.01)


def test_a_save_that_moves_another_store_writes_nothing_until_it_is_confirmed(client, auth_headers, db):
    for params in ({}, {"recalcular_cuotas": False}):
        r = guardar(client, auth_headers, sobre_costo="tp", **params)
        assert r.status_code == 409, r.text
        assert r.json()["error"]["code"] == "OTRAS_TIENDAS"
        assert guardado(db) is None

    r = client.post(
        "/api/precios/set-cuota",
        params={"item_id": ITEM, "tipo_cuota": "3", "precio": 130_000, "sobre_costo": "tp"},
        headers=auth_headers,
    )
    assert (r.status_code, guardado(db)) == (409, None)


def test_the_confirmation_is_for_the_publications_the_user_was_told_of(client, auth_headers, db):
    assert guardar(client, auth_headers, sobre_costo="tp", otras_tiendas_confirmadas=2).status_code == 409
    assert guardado(db) is None
    assert guardar(client, auth_headers, sobre_costo="tp", otras_tiendas_confirmadas=3).status_code == 200


def test_a_publication_the_erp_has_under_another_product_is_counted(client, auth_headers, db):
    db.add(
        MlItemProductLink(
            item_id="MLA3", source="manual", match_status="linked", producto_item_id=SOLO_TP, linked_at=AHORA
        )
    )
    db.flush()
    assert alcance(client, auth_headers, item_id=SOLO_TP)["otras_tiendas"] == 1


def test_a_price_only_the_tp_store_uses_needs_no_confirmation(client, auth_headers, db):
    assert guardar(client, auth_headers, item_id=SOLO_TP, sobre_costo="tp").status_code == 200
    # Its PVP is Gauss's too.
    assert guardar(client, auth_headers, item_id=SOLO_TP, sobre_costo="tp", lista_tipo="pvp").status_code == 409


def alcance(client, headers, **params):
    r = client.get("/api/precios/alcance", params={"item_id": ITEM, **params}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize(
    ("params", "listas", "avisos"),
    [
        ({}, [4, 17, 14, 13, 23], {"TP-Link": 1, "Gauss": 2, "Sin tienda": 1}),
        ({"recalcular_cuotas": False}, [4], {"TP-Link": 1, "Gauss": 1}),
        ({"lista_tipo": "pvp"}, [12, 18, 19, 20, 21], {"Gauss": 1}),
        ({"tipo_cuota": "3"}, [17], {"Gauss": 1}),
        ({"tipo_cuota": "3", "lista_tipo": "pvp"}, [18], {}),
    ],
)
def test_the_notice_counts_every_active_publication_of_every_list_the_save_rewrites(
    client, auth_headers, params, listas, avisos
):
    body = alcance(client, auth_headers, **params)

    assert body["listas"] == listas
    assert {t["nombre"]: t["avisos"] for t in body["tiendas"]} == avisos
    assert {t["nombre"] for t in body["tiendas"] if t["es_tp"]} == {"TP-Link"} & set(avisos)
    assert body["otras_tiendas"] == sum(n for nombre, n in avisos.items() if nombre != "TP-Link")


def test_the_notice_says_when_web_transferencia_moves(client, auth_headers, db):
    assert alcance(client, auth_headers)["web_transferencia"] is False
    db.add(ProductoPricing(item_id=ITEM, precio_lista_ml=100_000, participa_web_transferencia=True))
    db.flush()

    assert alcance(client, auth_headers)["web_transferencia"] is True
    assert alcance(client, auth_headers, lista_tipo="pvp")["web_transferencia"] is False


def test_a_publication_whose_list_is_unknown_is_counted_as_moved(client, auth_headers, db):
    db.add(MlItem(item_id="MLA20", status="active", official_store_id=GAUSS))
    db.add(
        MlItemProductLink(
            item_id="MLA20", source="sku_auto", match_status="linked", producto_item_id=SOLO_TP, linked_at=AHORA
        )
    )
    db.flush()
    body = alcance(client, auth_headers, item_id=SOLO_TP)
    assert ({t["nombre"]: t["avisos"] for t in body["tiendas"]}, body["sin_lista"]) == ({"TP-Link": 1, "Gauss": 1}, 1)
    assert alcance(client, auth_headers)["sin_lista"] == 0
    assert guardar(client, auth_headers, item_id=SOLO_TP, sobre_costo="tp").status_code == 409
    en_masa = client.post(
        "/api/precios/aplicar-markup-masivo/alcance", json={"item_ids": [SOLO_TP]}, headers=auth_headers
    )
    assert en_masa.status_code == 403  # the bulk has its own permission


def test_a_typed_cuota_is_refused_without_a_costo_tp(client, auth_headers, db):
    params = {"item_id": SIN_TP, "tipo_cuota": "3", "precio": 130_000, "sobre_costo": "tp"}
    r = client.post("/api/precios/set-cuota", params=params, headers=auth_headers)
    assert (r.status_code, guardado(db, SIN_TP)) == (400, None)


def test_without_a_costo_tp_nothing_is_calculated_nor_saved_over_another_cost(client, auth_headers, db):
    for r in (
        precio_por_markup(client, auth_headers, item_id=SIN_TP, sobre_costo="tp"),
        guardar(client, auth_headers, item_id=SIN_TP, sobre_costo="tp", otras_tiendas_confirmadas=3),
    ):
        assert r.status_code == 400
        assert "Costo TP" in r.json()["error"]["message"]
    assert guardado(db, SIN_TP) is None


def test_a_costo_tp_that_could_not_be_read_is_not_a_missing_one(client, auth_headers, db, monkeypatch):
    def broken(db, item_ids):
        raise CombosNoSincronizados()

    monkeypatch.setattr(costo_tp, "costos_hoy", broken)

    assert precio_por_markup(client, auth_headers, sobre_costo="tp").status_code == 503
    assert guardar(client, auth_headers, sobre_costo="tp", otras_tiendas_confirmadas=3).status_code == 503
    assert guardado(db) is None


def test_the_costo_tp_needs_the_profit_permission(client, auth_headers, db, rol_ventas):
    from app.models.permiso import Permiso, RolPermisoBase

    permiso = db.query(Permiso).filter(Permiso.codigo == "ml_metricas.ver_ganancia").one()
    db.query(RolPermisoBase).filter(
        RolPermisoBase.rol_id == rol_ventas.id, RolPermisoBase.permiso_id == permiso.id
    ).delete()
    db.flush()

    assert precio_por_markup(client, auth_headers, sobre_costo="tp").status_code == 403
    assert guardar(client, auth_headers, sobre_costo="tp", otras_tiendas_confirmadas=3).status_code == 403
    assert client.get("/api/precios/alcance", params={"item_id": ITEM}, headers=auth_headers).status_code == 403
    assert precio_por_markup(client, auth_headers).status_code == 200


def test_without_the_option_a_save_asks_for_nothing_and_prices_over_the_costo_si(client, auth_headers, db, monkeypatch):
    def never(db, item_ids):
        raise AssertionError("the Costo TP is not read")

    monkeypatch.setattr(costo_tp, "costos_hoy", never)
    r = guardar(client, auth_headers)

    assert r.status_code == 200, r.text
    objetivo = markup_de(client, auth_headers, 120_000, 4) + 4
    assert markup_de(client, auth_headers, guardado(db).precio_3_cuotas, 17) == pytest.approx(objetivo, abs=0.1)


class TestEnMasa:
    """The bulk markup over the Costo TP: only the TP store's products, and the ones whose price another store shares
    only when the user includes them."""

    OTRA, IDS = 9844, [ITEM, SIN_TP, SOLO_TP, 9844]

    @pytest.fixture(autouse=True)
    def productos(self, db, rol_ventas, grant_permiso):
        grant_permiso(rol_ventas, "productos.aplicar_markup_masivo")
        db.add(
            ProductoERP(
                item_id=self.OTRA, codigo="C9844", descripcion="Solo Gauss", marca="EPSON",
                costo=COSTO_SI, moneda_costo="ARS", iva=21.0, envio=0.0, activo=True,
            )
        )  # fmt: skip
        db.flush()
        publicar(db, "MLA9", self.OTRA, 4, GAUSS)
        publicar(db, "MLA10", SIN_TP, 4, TP)
        db.flush()

    def alcance(self, client, headers, **extra):
        body = {"item_ids": self.IDS, **extra}
        return client.post("/api/precios/aplicar-markup-masivo/alcance", json=body, headers=headers)

    def aplicar(self, client, headers, **extra):
        body = {"item_ids": self.IDS, "markup_objetivo": 30, "sobre_costo": "tp", **extra}
        r = client.post("/api/precios/aplicar-markup-masivo", json=body, headers=headers)
        assert r.status_code == 200, r.text
        return {x["item_id"]: x for x in r.json()["resultados"]}

    def test_each_product_goes_to_its_group(self, client, auth_headers):
        r = self.alcance(client, auth_headers)
        assert r.status_code == 200, r.text
        assert {x["item_id"]: x["grupo"] for x in r.json()["productos"]} == {
            ITEM: "compartido",
            SIN_TP: "sin_costo_tp",
            SOLO_TP: "solo_tp",
            self.OTRA: "otras_tiendas",
        }
        assert {x["item_id"]: x["otras_tiendas"] for x in r.json()["productos"]}[ITEM] == 3  # 4, 17 and 14
        clasica = self.alcance(client, auth_headers, recalcular_cuotas=False).json()["productos"]
        assert clasica[0]["otras_tiendas"] == 1

    def test_a_gauss_publication_of_unknown_list_makes_it_shared(self, client, auth_headers, db):
        db.add(MlItem(item_id="MLA20", status="active", official_store_id=GAUSS))
        db.add(
            MlItemProductLink(
                item_id="MLA20", source="sku_auto", match_status="linked", producto_item_id=SOLO_TP, linked_at=AHORA
            )
        )
        db.flush()
        grupos = {x["item_id"]: x for x in self.alcance(client, auth_headers).json()["productos"]}
        assert (grupos[SOLO_TP]["grupo"], grupos[SOLO_TP]["otras_tiendas"]) == ("compartido", 1)

    def test_only_the_tp_ones_are_written(self, client, auth_headers, db):
        found = self.aplicar(client, auth_headers)
        assert {i for i, x in found.items() if x["ok"]} == {SOLO_TP}
        assert "otras tiendas" in found[ITEM]["error"]
        assert "Costo TP" in found[SIN_TP]["error"]
        assert "TP-Link" in found[self.OTRA]["error"]
        assert [guardado(db, i) for i in (ITEM, SIN_TP, self.OTRA)] == [None, None, None]
        assert found[SOLO_TP]["markup_real"] == pytest.approx(30, abs=0.1)

    def test_including_the_shared_ones_prices_them_too_and_nothing_else(self, client, auth_headers, db):
        found = self.aplicar(client, auth_headers, compartidas_confirmadas={ITEM: 3})
        assert {i for i, x in found.items() if x["ok"]} == {ITEM, SOLO_TP}
        fila = guardado(db)
        assert markup_de(client, auth_headers, fila.precio_lista_ml, 4, sobre_costo="tp") == pytest.approx(30, abs=0.1)
        cuota = markup_de(client, auth_headers, fila.precio_3_cuotas, 17, sobre_costo="tp")
        assert cuota == pytest.approx(34, abs=0.1)
        si = markup_de(client, auth_headers, fila.precio_lista_ml, 4)
        assert fila.markup_calculado == pytest.approx(si, abs=0.01)  # stored: over the costo SI, as always

    def test_more_publications_than_the_confirmed_ones_leave_it_out(self, client, auth_headers, db):
        found = self.aplicar(client, auth_headers, compartidas_confirmadas={ITEM: 2})
        assert {i for i, x in found.items() if x["ok"]} == {SOLO_TP}
        assert "3 avisos de otras tiendas" in found[ITEM]["error"]
        assert guardado(db) is None

    def test_without_the_option_it_is_the_one_of_always(self, client, auth_headers, monkeypatch):
        def never(db, item_ids):
            raise AssertionError("the Costo TP is not read")

        monkeypatch.setattr(costo_tp, "costos_hoy", never)
        found = self.aplicar(client, auth_headers, sobre_costo="si")
        assert all(x["ok"] for x in found.values())
        assert found[ITEM]["precio_nuevo"] == found[self.OTRA]["precio_nuevo"]

    def test_an_unread_costo_tp_writes_nothing(self, client, auth_headers, db, monkeypatch):
        def broken(db, item_ids):
            raise CombosNoSincronizados()

        monkeypatch.setattr(costo_tp, "costos_hoy", broken)
        body = {"item_ids": [SOLO_TP], "markup_objetivo": 30, "sobre_costo": "tp"}
        assert client.post("/api/precios/aplicar-markup-masivo", json=body, headers=auth_headers).status_code == 503
        assert self.alcance(client, auth_headers).status_code == 503
        assert guardado(db, SOLO_TP) is None

    def test_it_needs_the_profit_permission(self, client, auth_headers, db, rol_ventas):
        from app.models.permiso import Permiso, RolPermisoBase

        permiso = db.query(Permiso).filter(Permiso.codigo == "ml_metricas.ver_ganancia").one()
        db.query(RolPermisoBase).filter_by(rol_id=rol_ventas.id, permiso_id=permiso.id).delete()
        db.flush()
        body = {"item_ids": [SOLO_TP], "markup_objetivo": 30, "sobre_costo": "tp"}
        assert client.post("/api/precios/aplicar-markup-masivo", json=body, headers=auth_headers).status_code == 403
        assert self.alcance(client, auth_headers).status_code == 403
