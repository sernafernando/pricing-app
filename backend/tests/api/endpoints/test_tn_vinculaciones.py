"""The "Vinculaciones TN" API (tn-vinculaciones T2: S3 API, S4, S5, S6): the tabs' lists and counts, the audited
corrections, the per-field baseline they reset, and "Releer GBP". GBP is faked; nothing is ever pushed to TN.

Catalog: product 1 "Mouse Inalámbrico" (variant 11 ok, 12 GBP failure in the pilot), product 2 "Toner" (13, an
ambiguous EAN doubt), product 3 "Notebook" (14 and 15 sin vincular, 16 inactive).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnSyncCampo, TnVinculoVariante
from app.services.tn_vinculaciones import gbp as gbp_modulo
from app.services.tn_vinculaciones.baseline import precio_tn_nuestro
from app.services.tn_vinculaciones.gbp import ErrorLecturaGbp, RelacionGbp
from app.services.tn_vinculaciones.importar import importar_desde_gbp

URL = "/api/tn-vinculaciones"
VER = "tn.vinculaciones.ver"
CORREGIR = "tn.vinculaciones.corregir"
MOTIVO = {"motivo": "El EAN es del otro modelo"}


def _item(db, item_id: int, codigo: str, descripcion: str) -> None:
    db.add(ProductoERP(item_id=item_id, codigo=codigo, descripcion=descripcion))


def _variante(db, product_id: int, variant_id: int, sku: str, nombre: str, **extra) -> None:
    datos = {"price": Decimal("100.00"), "promotional_price": None, "activo": True, "published": True, **extra}
    db.add(
        TiendaNubeProducto(product_id=product_id, product_name=nombre, variant_id=variant_id, variant_sku=sku, **datos)
    )


def _vinculo(db, variant_id: int, product_id: int, estado: str, *, item_id=None, motivo_estado=None, **extra) -> None:
    """A link row as the import leaves it; with an item, GBP links that item with last values 5, 0, 5."""
    gbp = {"gbp_item_id": item_id, "gbp_last_price": Decimal("5"), "gbp_last_promo": Decimal("0")}
    gbp["gbp_last_stock"] = Decimal("5")
    db.add(
        TnVinculoVariante(
            tn_variant_id=variant_id,
            tn_product_id=product_id,
            item_id=item_id,
            origen="gbp",
            estado=estado,
            motivo_estado=motivo_estado,
            **{"en_piloto": False, **(gbp if item_id else {}), **extra},
        )
    )


@pytest.fixture()
def catalogo(db) -> None:
    _item(db, 10, "7790001", "Mouse inalámbrico")
    _item(db, 20, "7790002", "Mouse con cable")
    _item(db, 30, "7790003", "Toner negro")
    _item(db, 31, "07790003", "Toner negro alternativo")
    _item(db, 50, "NB-I5", "Notebook i5")
    db.flush()
    db.add(ProductoPricing(item_id=10, participa_web_transferencia=True, precio_web_transferencia=Decimal("1000")))
    db.add(TiendaConfig(clave="porcentaje_tarjeta_tn", valor=10))
    _variante(db, 1, 11, "7790001", "Mouse Inalámbrico", item_id=10, price=Decimal("1200.00"))
    _variante(db, 1, 12, "7790002", "Mouse Inalámbrico", item_id=20, promotional_price=Decimal("90.00"))
    _variante(db, 2, 13, "7790003", "Toner", price=Decimal("500.00"), promotional_price=Decimal("450.00"))
    _variante(db, 3, 14, "nb-a", "Notebook")
    _variante(db, 3, 15, "nb-b", "Notebook")
    _variante(db, 3, 16, "nb-c", "Notebook", activo=False)
    _vinculo(db, 11, 1, "ok", item_id=10)
    _vinculo(
        db,
        12,
        1,
        "falla_gbp",
        item_id=20,
        motivo_estado="ultimos_en_cero",
        en_piloto=True,
        gbp_last_price=Decimal("0"),
        gbp_last_stock=Decimal("0"),
    )
    _vinculo(db, 13, 2, "duda", item_id=30, motivo_estado="ean_ambiguo")
    _vinculo(db, 14, 3, "sin_vincular")
    _vinculo(db, 15, 3, "sin_vincular")
    db.flush()


@pytest.fixture()
def puede_ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, VER)


@pytest.fixture()
def puede_corregir(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, CORREGIR)


def _fila(db, variant_id: int) -> TnVinculoVariante:
    db.expire_all()
    return db.get(TnVinculoVariante, variant_id)


def _auditoria(db, variant_id: int) -> list[Auditoria]:
    return (
        db.query(Auditoria)
        .filter(Auditoria.entidad_tipo == "tn_vinculo", Auditoria.entidad_id == variant_id)
        .order_by(Auditoria.id)
        .all()
    )


def _base(db, variant_id: int) -> dict[str, tuple]:
    filas = db.query(TnSyncCampo).filter(TnSyncCampo.tn_variant_id == variant_id).all()
    return {f.campo: (f.valor_tn, f.valor_nuestro_base, f.empujado_el, f.empujado_valor) for f in filas}


LECTURAS = [f"{URL}/resumen", f"{URL}?estado=ok", f"{URL}/11/historial", f"{URL}/items?q=779"]
CORRECCIONES = [
    (f"{URL}/13/confirmar-gbp", {}),
    (f"{URL}/13/cambiar", {"item_id": 31, **MOTIVO}),
    (f"{URL}/13/no-vincular", MOTIVO),
    (f"{URL}/11/marcar-duda", MOTIVO),
    (f"{URL}/productos/3/vincular", {"item_id": 50, **MOTIVO}),
    (f"{URL}/releer-gbp", {}),
]


class TestPermisos:
    @pytest.mark.parametrize("ruta", LECTURAS)
    def test_reading_needs_ver(self, client, auth_headers, catalogo, ruta) -> None:
        r = client.get(ruta, headers=auth_headers)

        assert r.status_code == 403, r.text
        assert VER in r.text

    @pytest.mark.parametrize(("ruta", "cuerpo"), CORRECCIONES)
    def test_correcting_needs_corregir_even_with_ver(self, client, db, auth_headers, catalogo, puede_ver, ruta, cuerpo):
        r = client.post(ruta, headers=auth_headers, json=cuerpo)

        assert r.status_code == 403, r.text
        assert CORREGIR in r.text
        assert _fila(db, 13).origen == "gbp" and _auditoria(db, 13) == []


class TestLectura:
    def test_resumen_counts_each_tab_the_pilot_and_the_last_read(self, client, db, auth_headers, catalogo, puede_ver):
        r = client.get(f"{URL}/resumen", headers=auth_headers)

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["por_estado"] == {"ok": 1, "duda": 1, "falla_gbp": 1, "sin_vincular": 2, "no_vincular": 0}
        assert cuerpo["en_piloto"] == 1
        assert cuerpo["gbp_leido_el"] is None

    def test_a_doubt_row_has_the_tn_data_both_links_and_the_ean_candidates(
        self, client, auth_headers, catalogo, puede_ver
    ) -> None:
        r = client.get(URL, headers=auth_headers, params={"estado": "duda"})

        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert (cuerpo["total"], cuerpo["page"]) == (1, 1)
        fila = cuerpo["filas"][0]
        assert fila["tn_variant_id"] == 13 and fila["tn_product_id"] == 2
        assert (fila["producto_nombre"], fila["variant_sku"], fila["published"], fila["activo"]) == (
            "Toner",
            "7790003",
            True,
            True,
        )
        assert (fila["precio_tn"], fila["precio_promocional_tn"]) == ("500.00", "450.00")
        assert fila["item"] == {"item_id": 30, "codigo": "7790003", "descripcion": "Toner negro"}
        assert fila["gbp_item"] == {"item_id": 30, "codigo": "7790003", "descripcion": "Toner negro"}
        assert fila["sku_item"] is None
        assert [c["item_id"] for c in fila["candidatos_ean"]] == [30, 31]
        assert (fila["origen"], fila["estado"], fila["motivo_estado"]) == ("gbp", "duda", "ean_ambiguo")
        assert fila["en_piloto"] is False and fila["gbp_last_price"] == "5.00"

    def test_sin_vincular_is_sorted_by_product_and_paginated(
        self, client, db, auth_headers, catalogo, puede_ver
    ) -> None:
        _variante(db, 0, 9, "otro", "Cargador")
        _vinculo(db, 9, 0, "sin_vincular")
        db.flush()

        pagina = client.get(URL, headers=auth_headers, params={"estado": "sin_vincular", "page": 2, "page_size": 2})
        todas = client.get(URL, headers=auth_headers, params={"estado": "sin_vincular"})

        assert pagina.status_code == 200, pagina.text
        assert pagina.json()["total"] == 3
        assert [f["tn_variant_id"] for f in pagina.json()["filas"]] == [15]
        assert [(f["tn_product_id"], f["tn_variant_id"]) for f in todas.json()["filas"]] == [(0, 9), (3, 14), (3, 15)]

    @pytest.mark.parametrize(
        ("q", "esperadas"),
        [("toner", [13]), ("7790003", [13]), ("13", [13]), ("mouse", [11, 12]), ("nada-asi", [])],
    )
    def test_q_matches_product_name_sku_item_code_or_variant(
        self, client, auth_headers, catalogo, puede_ver, q, esperadas
    ) -> None:
        filas = []
        for estado in ("ok", "duda", "falla_gbp"):
            r = client.get(URL, headers=auth_headers, params={"estado": estado, "q": q})
            assert r.status_code == 200, r.text
            filas += [f["tn_variant_id"] for f in r.json()["filas"]]

        assert sorted(filas) == esperadas

    @pytest.mark.parametrize(
        "params", [{"estado": "todos"}, {"estado": "ok", "page_size": 201}, {"estado": "ok", "page": 0}]
    )
    def test_bad_filters_are_a_422(self, client, auth_headers, catalogo, puede_ver, params) -> None:
        assert client.get(URL, headers=auth_headers, params=params).status_code == 422

    def test_items_search_by_code_or_description(self, client, auth_headers, catalogo, puede_ver) -> None:
        por_codigo = client.get(f"{URL}/items", headers=auth_headers, params={"q": "77900"})
        por_texto = client.get(f"{URL}/items", headers=auth_headers, params={"q": "notebook"})
        vacia = client.get(f"{URL}/items", headers=auth_headers)

        assert por_codigo.status_code == 200, por_codigo.text
        assert [i["item_id"] for i in por_codigo.json()] == [31, 10, 20, 30]  # by code
        assert por_texto.json() == [{"item_id": 50, "codigo": "NB-I5", "descripcion": "Notebook i5"}]
        assert vacia.json() == []


class TestConfirmarGbp:
    def test_confirms_gbp_item_as_manual_with_audit_and_baseline(
        self, client, db, auth_headers, active_user, catalogo, puede_corregir
    ) -> None:
        r = client.post(f"{URL}/13/confirmar-gbp", headers=auth_headers, json={})

        assert r.status_code == 200, r.text
        assert (r.json()["estado"], r.json()["origen"]) == ("ok", "manual")
        fila = _fila(db, 13)
        assert (fila.item_id, fila.origen, fila.estado, fila.motivo_estado) == (30, "manual", "ok", None)
        assert (fila.motivo, fila.updated_by) == ("Confirmado el vínculo de GBP", active_user.id)
        (audit,) = _auditoria(db, 13)
        assert audit.tipo_accion == TipoAccion.TN_VINCULO_CONFIRMADO
        assert (audit.item_id, audit.usuario_id, audit.comentario) == (
            30,
            active_user.id,
            "Confirmado el vínculo de GBP",
        )
        assert audit.valores_anteriores == {"item_id": 30, "origen": "gbp", "estado": "duda", "en_piloto": False}
        assert audit.valores_nuevos == {"item_id": 30, "origen": "manual", "estado": "ok", "en_piloto": False}
        assert _base(db, 13) == {
            "precio": ("500.00", None, None, None),
            "precio_promocional": ("450.00", None, None, None),
        }

    def test_without_a_gbp_link_it_is_a_409(self, client, db, auth_headers, catalogo, puede_corregir) -> None:
        r = client.post(f"{URL}/14/confirmar-gbp", headers=auth_headers, json=MOTIVO)

        assert r.status_code == 409, r.text
        assert _fila(db, 14).origen == "gbp" and _auditoria(db, 14) == []

    def test_an_unknown_variant_is_a_404(self, client, auth_headers, catalogo, puede_corregir) -> None:
        r = client.post(f"{URL}/999/confirmar-gbp", headers=auth_headers, json={})

        assert r.status_code == 404
        assert "No existe esa variante." in r.text


class TestCambiar:
    def test_changes_the_item_resets_the_baseline_with_our_price(
        self, client, db, auth_headers, active_user, catalogo, puede_corregir
    ) -> None:
        r = client.post(f"{URL}/11/cambiar", headers=auth_headers, json={"item_id": 20, **MOTIVO})

        assert r.status_code == 200, r.text
        fila = _fila(db, 11)
        # GBP still links item 10: the row stays a doubt until GBP is corrected too (S2).
        assert (fila.item_id, fila.origen, fila.estado, fila.motivo_estado) == (
            20,
            "manual",
            "duda",
            "gbp_distinto_de_manual",
        )
        assert fila.motivo == MOTIVO["motivo"]
        (audit,) = _auditoria(db, 11)
        assert audit.tipo_accion == TipoAccion.TN_VINCULO_CAMBIADO and audit.item_id == 20
        assert audit.valores_anteriores["item_id"] == 10 and audit.valores_nuevos["item_id"] == 20
        assert audit.comentario == MOTIVO["motivo"]

    def test_our_base_price_is_the_web_price_with_the_tn_card_percent(
        self, client, db, auth_headers, catalogo, puede_corregir
    ) -> None:
        # Back to the item GBP links: the link is changed, so the baseline is reset with our price for item 10.
        db.add(TnSyncCampo(tn_variant_id=13, campo="precio", valor_tn="1", empujado_valor="2"))
        db.flush()

        r = client.post(f"{URL}/13/cambiar", headers=auth_headers, json={"item_id": 10, **MOTIVO})

        assert r.status_code == 200, r.text
        assert _base(db, 13) == {
            "precio": ("500.00", "1100.00", None, None),
            "precio_promocional": ("450.00", None, None, None),
        }

    @pytest.mark.parametrize("cuerpo", [{"item_id": 31}, {"item_id": 31, "motivo": "   "}])
    def test_the_reason_is_required(self, client, db, auth_headers, catalogo, puede_corregir, cuerpo) -> None:
        r = client.post(f"{URL}/13/cambiar", headers=auth_headers, json=cuerpo)

        assert r.status_code == 400
        assert "Contá el motivo de la corrección." in r.text
        assert _fila(db, 13).item_id == 30 and _auditoria(db, 13) == [] and _base(db, 13) == {}

    def test_an_unknown_item_is_a_404(self, client, db, auth_headers, catalogo, puede_corregir) -> None:
        r = client.post(f"{URL}/13/cambiar", headers=auth_headers, json={"item_id": 999, **MOTIVO})

        assert r.status_code == 404, r.text
        assert _fila(db, 13).item_id == 30


class TestNoVincular:
    def test_unlinks_leaves_the_pilot_and_drops_the_baseline(
        self, client, db, auth_headers, catalogo, puede_corregir
    ) -> None:
        db.add(TnSyncCampo(tn_variant_id=12, campo="precio", valor_tn="100.00"))
        db.flush()

        r = client.post(f"{URL}/12/no-vincular", headers=auth_headers, json=MOTIVO)

        assert r.status_code == 200, r.text
        fila = _fila(db, 12)
        assert (fila.item_id, fila.origen, fila.estado, fila.en_piloto) == (None, "manual", "no_vincular", False)
        (audit,) = _auditoria(db, 12)
        assert audit.tipo_accion == TipoAccion.TN_VINCULO_NO_VINCULAR and audit.item_id is None
        assert audit.valores_anteriores == {"item_id": 20, "origen": "gbp", "estado": "falla_gbp", "en_piloto": True}
        assert audit.valores_nuevos == {
            "item_id": None,
            "origen": "manual",
            "estado": "no_vincular",
            "en_piloto": False,
        }
        assert _base(db, 12) == {}


def _relaciones() -> list[RelacionGbp]:
    def relacion(variant_id: int, product_id: int, item_id: int) -> RelacionGbp:
        cinco = Decimal("5")
        return RelacionGbp(product_id, variant_id, variant_id + 1000, item_id, cinco, Decimal("0"), cinco, None, False)

    return [relacion(11, 1, 10), relacion(12, 1, 20), relacion(13, 2, 30)]


class TestMarcarDuda:
    def test_an_ok_row_becomes_a_hand_marked_doubt_that_an_import_keeps(
        self, client, db, auth_headers, catalogo, puede_corregir
    ) -> None:
        r = client.post(f"{URL}/11/marcar-duda", headers=auth_headers, json=MOTIVO)

        assert r.status_code == 200, r.text
        fila = _fila(db, 11)
        assert (fila.item_id, fila.estado, fila.motivo_estado) == (10, "duda", "marcado_a_mano")
        (audit,) = _auditoria(db, 11)
        assert audit.tipo_accion == TipoAccion.TN_VINCULO_DUDA and audit.item_id == 10
        assert audit.valores_nuevos["estado"] == "duda"

        importar_desde_gbp(db, _relaciones())
        db.flush()

        assert (_fila(db, 11).estado, _fila(db, 11).motivo_estado) == ("duda", "marcado_a_mano")

    def test_only_an_ok_row_can_be_marked(self, client, db, auth_headers, catalogo, puede_corregir) -> None:
        r = client.post(f"{URL}/13/marcar-duda", headers=auth_headers, json=MOTIVO)

        assert r.status_code == 409, r.text
        assert _auditoria(db, 13) == []

    def test_a_correction_clears_the_mark(self, client, db, auth_headers, catalogo, puede_corregir) -> None:
        client.post(f"{URL}/11/marcar-duda", headers=auth_headers, json=MOTIVO)

        r = client.post(f"{URL}/11/confirmar-gbp", headers=auth_headers, json={})

        assert r.status_code == 200, r.text
        assert (_fila(db, 11).estado, _fila(db, 11).motivo_estado) == ("ok", None)


class TestVincularProducto:
    def test_links_every_active_variant_of_the_product(
        self, client, db, auth_headers, catalogo, puede_corregir
    ) -> None:
        r = client.post(f"{URL}/productos/3/vincular", headers=auth_headers, json={"item_id": 50, **MOTIVO})

        assert r.status_code == 200, r.text
        assert [f["tn_variant_id"] for f in r.json()] == [14, 15]
        for variant_id in (14, 15):
            fila = _fila(db, variant_id)
            assert (fila.item_id, fila.origen, fila.estado) == (50, "manual", "ok")
            (audit,) = _auditoria(db, variant_id)
            assert audit.tipo_accion == TipoAccion.TN_VINCULO_CAMBIADO
            assert audit.valores_anteriores["estado"] == "sin_vincular" and audit.valores_nuevos["item_id"] == 50
            assert set(_base(db, variant_id)) == {"precio", "precio_promocional"}
        assert _fila(db, 16) is None and _base(db, 16) == {}

    def test_a_product_without_active_variants_is_a_404(self, client, auth_headers, catalogo, puede_corregir) -> None:
        r = client.post(f"{URL}/productos/77/vincular", headers=auth_headers, json={"item_id": 50, **MOTIVO})

        assert r.status_code == 404, r.text


class TestHistorial:
    def test_lists_the_variant_audit_newest_first(
        self, client, db, auth_headers, catalogo, puede_ver, puede_corregir
    ) -> None:
        client.post(f"{URL}/11/marcar-duda", headers=auth_headers, json=MOTIVO)
        client.post(f"{URL}/11/confirmar-gbp", headers=auth_headers, json={"motivo": "Era correcto"})

        r = client.get(f"{URL}/11/historial", headers=auth_headers)

        assert r.status_code == 200, r.text
        historial = r.json()
        assert [h["tipo_accion"] for h in historial] == ["tn_vinculo_confirmado", "tn_vinculo_duda"]
        assert historial[0]["comentario"] == "Era correcto" and historial[0]["usuario"] == "Test User"
        assert historial[1]["valores_nuevos"]["estado"] == "duda"


class TestReleerGbp:
    def test_reads_gbp_full_list_and_imports_it(
        self, client, db, auth_headers, catalogo, puede_corregir, monkeypatch
    ) -> None:
        llamadas = []

        async def falso(item_id=None):
            llamadas.append(item_id)
            return _relaciones()

        monkeypatch.setattr(gbp_modulo, "leer_relaciones_gbp", falso)

        r = client.post(f"{URL}/releer-gbp", headers=auth_headers, json={})

        assert r.status_code == 200, r.text
        assert llamadas == [None]
        assert r.json()["por_estado"] == {"ok": 2, "duda": 1, "falla_gbp": 0, "sin_vincular": 2, "no_vincular": 0}
        assert _fila(db, 12).en_piloto is True
        assert _fila(db, 11).gbp_leido_el is not None

    @pytest.mark.parametrize("respuesta", [ErrorLecturaGbp("scriptTiendaNubeItems: secreto interno"), []])
    def test_a_failed_or_empty_read_is_a_502_without_details(
        self, client, db, auth_headers, catalogo, puede_corregir, monkeypatch, respuesta
    ) -> None:
        async def falso(item_id=None):
            if isinstance(respuesta, Exception):
                raise respuesta
            return respuesta

        monkeypatch.setattr(gbp_modulo, "leer_relaciones_gbp", falso)

        r = client.post(f"{URL}/releer-gbp", headers=auth_headers, json={})

        assert r.status_code == 502
        assert "No se pudo leer GBP. Probá de nuevo en un rato." in r.text
        assert "secreto" not in r.text and "scriptTiendaNubeItems" not in r.text
        assert _fila(db, 11).gbp_leido_el is None


class TestPrecioNuestro:
    def test_none_without_a_web_price_or_outside_web_transferencia(self, db, catalogo) -> None:
        db.add(ProductoPricing(item_id=20, participa_web_transferencia=False, precio_web_transferencia=Decimal("9")))
        db.flush()

        assert precio_tn_nuestro(db, 10) == Decimal("1100.00")
        assert precio_tn_nuestro(db, 20) is None
        assert precio_tn_nuestro(db, 30) is None

    def test_rounds_half_up_to_cents(self, db, catalogo) -> None:
        # 1000 x 1.123445 = 1123.445: half up gives .45 (half even would give .44).
        db.query(TiendaConfig).filter(TiendaConfig.clave == "porcentaje_tarjeta_tn").update({"valor": 12.3445})
        db.flush()

        assert precio_tn_nuestro(db, 10) == Decimal("1123.45")
