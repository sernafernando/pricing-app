"""The "Vinculaciones TN" API (tn-vinculaciones T2: S3 API, S4, S5, S6): the tabs' lists and counts, the audited
corrections, the per-field baseline they reset, and "Releer GBP"; and T3 (S6, S7): TN's live read, the pilot and
"Empujar ahora". GBP and TN are faked: nothing leaves the test.

Catalog: product 1 "Mouse Inalámbrico" (variant 11 ok, 12 GBP failure in the pilot), product 2 "Toner" (13, an
ambiguous EAN doubt), product 3 "Notebook" (14 and 15 sin vincular, 16 inactive).
"""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal

import pytest

from app.core.config import settings
from app.api.endpoints import tn_vinculaciones as tn_vinculaciones_endpoint
from app.models.auditoria import Auditoria, TipoAccion
from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tienda_nube_producto import TiendaNubeProducto
from app.models.tn_vinculaciones import TnPushLog, TnPushPendiente, TnSyncCampo, TnVinculoVariante
from app.services import tn_reconciliation_service
from app.services.tienda_nube_product_client import TiendaNubeProductClient, TnProductLookupError, TnRateLimited
from app.services.tn_vinculaciones import empuje
from app.services.tn_vinculaciones import gbp as gbp_modulo
from app.services.tn_vinculaciones.encolar import PUSH_ERROR, PUSH_PENDIENTE
from app.services.tn_vinculaciones.baseline import precio_tn_nuestro
from app.services.tn_vinculaciones.gbp import ErrorLecturaGbp, RelacionGbp
from app.services.tn_vinculaciones.importar import ImportEnCurso, importar_desde_gbp

URL = "/api/tn-vinculaciones"
VER = "tn.vinculaciones.ver"
CORREGIR = "tn.vinculaciones.corregir"
MOTIVO = {"motivo": "El EAN es del otro modelo"}


def _item(db, item_id: int, codigo: str, descripcion: str, stock: int | None = 0) -> None:
    db.add(ProductoERP(item_id=item_id, codigo=codigo, descripcion=descripcion, stock=stock))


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
    _item(db, 10, "7790001", "Mouse inalámbrico", stock=7)
    _item(db, 20, "7790002", "Mouse con cable", stock=-3)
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

    def test_an_import_already_running_is_a_409_and_writes_nothing(
        self, client, db, auth_headers, catalogo, puede_corregir, monkeypatch
    ) -> None:
        async def falso(item_id=None):
            return _relaciones()

        def en_curso(*_args, **_kwargs):
            raise ImportEnCurso("Ya hay una importación de vínculos de Tienda Nube en curso")

        monkeypatch.setattr(gbp_modulo, "leer_relaciones_gbp", falso)
        monkeypatch.setattr(tn_vinculaciones_endpoint, "importar_desde_gbp", en_curso)

        r = client.post(f"{URL}/releer-gbp", headers=auth_headers, json={})

        assert r.status_code == 409
        assert "Ya se están releyendo los vínculos de GBP. Probá de nuevo en un rato." in r.text
        assert _fila(db, 11).gbp_leido_el is None


class TestPrecioNuestro:
    def test_none_without_a_web_price_or_outside_web_transferencia(self, db, catalogo) -> None:
        db.add(ProductoPricing(item_id=20, participa_web_transferencia=False, precio_web_transferencia=Decimal("9")))
        db.flush()

        assert precio_tn_nuestro(db, 10) == Decimal("1100.00")
        assert precio_tn_nuestro(db, 20) is None
        assert precio_tn_nuestro(db, 30) is None

    def test_rounds_to_a_multiple_of_ten_like_the_web_export(self, db, catalogo) -> None:
        # 1000 x 1.123445 = 1123.445 -> 1120 (owner 16/12: the web export's rounding).
        db.query(TiendaConfig).filter(TiendaConfig.clave == "porcentaje_tarjeta_tn").update({"valor": 12.3445})
        db.flush()

        assert str(precio_tn_nuestro(db, 10)) == "1120.00"


# --- T3: live TN read, pilot membership and "Empujar ahora" (S6, S7) -----------------------------------------------

PUBLICAR = "admin.gestionar_tn_publicacion"
ERROR_TN = "No se pudo leer Tienda Nube. Probá de nuevo en un rato."
OK_TN = {"ok": True, "status_code": 200, "ambiguous": False, "body": []}


@pytest.fixture()
def puede_publicar(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, PUBLICAR)


@pytest.fixture()
def falla_17(db, catalogo) -> None:
    """A second "Fallan en GBP" row, item 10 (our price 1100.00), not in the pilot."""
    _vinculo(db, 17, 1, "falla_gbp", item_id=10, motivo_estado="ultimos_en_cero")
    db.flush()


@pytest.fixture()
def tn_vivo(monkeypatch) -> dict:
    """Fakes TN's live variant read (by variant id: a dict, None for TN's 404, or an exception). Records every read.
    GBP's report 78 raises: the pilot takes our stock from `productos_erp.stock` (L11)."""
    estado = {
        "variantes": {
            12: {"id": 12, "price": "100.00", "promotional_price": None, "stock": None},
            17: {"id": 17, "price": "1300.00", "promotional_price": "1250.00", "stock": 2},
        },
        "lecturas": [],
    }

    async def get_variant(self, product_id, variant_id, *, pacer=None):
        estado["lecturas"].append((product_id, variant_id))
        respuesta = estado["variantes"].get(variant_id)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    def reporte_78(*args, **kwargs):
        raise AssertionError("GBP report 78 must not be read by the pilot")

    monkeypatch.setattr(TiendaNubeProductClient, "get_variant", get_variant)
    monkeypatch.setattr(tn_reconciliation_service, "fetch_gbp_report_78", reporte_78)
    return estado


def _stock(db, item_id: int, stock: int | None) -> None:
    db.query(ProductoERP).filter(ProductoERP.item_id == item_id).update({"stock": stock})
    db.flush()


def _pilotos(db, variant_id: int) -> list[Auditoria]:
    return [a for a in _auditoria(db, variant_id) if a.tipo_accion == TipoAccion.TN_VINCULO_PILOTO]


class TestTnEnVivo:
    def test_needs_ver(self, client, auth_headers, catalogo, tn_vivo) -> None:
        r = client.get(f"{URL}/12/tn-en-vivo", headers=auth_headers)

        assert r.status_code == 403 and VER in r.text
        assert tn_vivo["lecturas"] == []

    def test_returns_tns_live_price_promo_and_stock(self, client, auth_headers, falla_17, puede_ver, tn_vivo) -> None:
        infinito = client.get(f"{URL}/12/tn-en-vivo", headers=auth_headers)
        con_stock = client.get(f"{URL}/17/tn-en-vivo", headers=auth_headers)

        assert infinito.status_code == 200, infinito.text
        assert infinito.json() == {
            "tn_variant_id": 12,
            "precio": "100.00",
            "precio_promocional": None,
            "stock": None,
            "stock_ilimitado": True,
        }
        assert con_stock.json()["stock"] == 2 and con_stock.json()["stock_ilimitado"] is False
        assert tn_vivo["lecturas"] == [(1, 12), (1, 17)]

    def test_unknown_here_or_at_tn_is_a_404(self, client, auth_headers, catalogo, puede_ver, tn_vivo) -> None:
        tn_vivo["variantes"][12] = None

        assert client.get(f"{URL}/999/tn-en-vivo", headers=auth_headers).status_code == 404
        r = client.get(f"{URL}/12/tn-en-vivo", headers=auth_headers)
        assert r.status_code == 404 and "Tienda Nube no tiene esa variante." in r.text

    def test_a_tn_failure_is_a_502_without_details(self, client, auth_headers, catalogo, puede_ver, tn_vivo) -> None:
        tn_vivo["variantes"][12] = TnProductLookupError("TN devolvió 503 secreto")

        r = client.get(f"{URL}/12/tn-en-vivo", headers=auth_headers)

        assert r.status_code == 502 and ERROR_TN in r.text and "secreto" not in r.text

    def test_a_429_is_a_503_with_retry_after(self, client, auth_headers, catalogo, puede_ver, tn_vivo) -> None:
        tn_vivo["variantes"][12] = TnRateLimited(7)

        r = client.get(f"{URL}/12/tn-en-vivo", headers=auth_headers)

        assert r.status_code == 503 and r.headers["Retry-After"] == "7"


class TestPiloto:
    def test_needs_the_tn_publishing_permission(
        self, client, db, auth_headers, falla_17, puede_ver, puede_corregir, tn_vivo
    ) -> None:
        r = client.post(f"{URL}/piloto", headers=auth_headers, json={"tn_variant_ids": [17], "incluir": True})

        assert r.status_code == 403 and PUBLICAR in r.text
        assert _fila(db, 17).en_piloto is False and tn_vivo["lecturas"] == []

    def test_includes_only_falla_gbp_rows_and_sets_the_full_baseline_from_tn_live(
        self, client, db, auth_headers, active_user, falla_17, puede_publicar, tn_vivo
    ) -> None:
        cuerpo = {"tn_variant_ids": [17, 12, 13, 11, 999, 17], "incluir": True, "motivo": "Piloto de diciembre"}

        r = client.post(f"{URL}/piloto", headers=auth_headers, json=cuerpo)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "actualizadas": [17, 12],
            "rechazadas": [
                {"tn_variant_id": 13, "motivo": "Solo se pueden incluir variantes de Fallan en GBP."},
                {"tn_variant_id": 11, "motivo": "Solo se pueden incluir variantes de Fallan en GBP."},
                {"tn_variant_id": 999, "motivo": "No existe esa variante."},
            ],
        }
        assert sorted(tn_vivo["lecturas"]) == [(1, 12), (1, 17)]
        assert _fila(db, 17).en_piloto is True and _fila(db, 13).en_piloto is False
        base = _base(db, 17)
        assert {campo: valores[:2] for campo, valores in base.items()} == {
            "precio": ("1300.00", "1100.00"),
            "precio_promocional": ("1250.00", None),
            "stock": ("2", "7"),
        }
        assert all(valores[2:] == (None, None) for valores in base.values())
        # TN's NULL stock (infinite); our stock is productos_erp.stock (-3 for item 20, sent as 0), no price of ours.
        assert {campo: valores[:2] for campo, valores in _base(db, 12).items()} == {
            "precio": ("100.00", None),
            "precio_promocional": (None, None),
            "stock": (None, "0"),
        }
        (auditoria,) = _pilotos(db, 17)
        assert (auditoria.valores_anteriores, auditoria.valores_nuevos) == ({"en_piloto": False}, {"en_piloto": True})
        assert (auditoria.comentario, auditoria.usuario_id, auditoria.item_id) == (
            "Piloto de diciembre",
            active_user.id,
            10,
        )
        assert _pilotos(db, 13) == [] and _auditoria(db, 11) == []
        assert db.query(TnPushLog).count() == 0

    @pytest.mark.parametrize(
        ("respuesta", "motivo"),
        [
            (TnProductLookupError("timeout"), "No se pudo leer Tienda Nube"),
            (TnRateLimited(3), "No se pudo leer Tienda Nube"),
            (None, "Tienda Nube no tiene esa variante."),
        ],
    )
    def test_a_variant_tn_cannot_read_is_rejected_and_not_half_enrolled(
        self, client, db, auth_headers, falla_17, puede_publicar, tn_vivo, respuesta, motivo
    ) -> None:
        tn_vivo["variantes"][17] = respuesta

        r = client.post(f"{URL}/piloto", headers=auth_headers, json={"tn_variant_ids": [17, 12], "incluir": True})

        limitado = isinstance(respuesta, TnRateLimited)  # TN asked to wait: the rest is not read either
        assert r.status_code == 200, r.text
        assert r.json()["rechazadas"] == [{"tn_variant_id": 17, "motivo": motivo}] + (
            [{"tn_variant_id": 12, "motivo": "No se pudo leer Tienda Nube"}] if limitado else []
        )
        assert r.json()["actualizadas"] == ([] if limitado else [12])
        assert _fila(db, 17).en_piloto is False and _base(db, 17) == {} and _pilotos(db, 17) == []

    def test_an_item_without_a_productos_erp_row_has_an_unknown_stock_of_ours(
        self, client, db, auth_headers, catalogo, puede_publicar, tn_vivo
    ) -> None:
        _vinculo(db, 18, 1, "falla_gbp", item_id=99, motivo_estado="ultimos_en_cero")
        db.flush()
        tn_vivo["variantes"][18] = {"id": 18, "price": "50.00", "promotional_price": None, "stock": 4}

        r = client.post(f"{URL}/piloto", headers=auth_headers, json={"tn_variant_ids": [18], "incluir": True})

        assert r.status_code == 200, r.text
        assert r.json() == {"actualizadas": [18], "rechazadas": []}
        assert {campo: valores[:2] for campo, valores in _base(db, 18).items()} == {
            "precio": ("50.00", None),
            "precio_promocional": (None, None),
            "stock": ("4", None),
        }

    def test_excluding_keeps_the_baseline_and_audits(
        self, client, db, auth_headers, falla_17, puede_publicar, tn_vivo
    ) -> None:
        db.add(TnSyncCampo(tn_variant_id=12, campo="precio", valor_tn="1.00", valor_nuestro_base="2.00"))
        db.flush()

        r = client.post(
            f"{URL}/piloto", headers=auth_headers, json={"tn_variant_ids": [12, 17], "incluir": False, "motivo": "x"}
        )

        assert r.status_code == 200, r.text
        assert r.json() == {
            "actualizadas": [12],
            "rechazadas": [{"tn_variant_id": 17, "motivo": "No estaba en el piloto."}],
        }
        assert _fila(db, 12).en_piloto is False and set(_base(db, 12)) == {"precio"}
        (auditoria,) = _pilotos(db, 12)
        assert (auditoria.valores_anteriores, auditoria.valores_nuevos) == ({"en_piloto": True}, {"en_piloto": False})
        assert tn_vivo["lecturas"] == []

    @pytest.mark.parametrize("ids", [[], list(range(1, 202))])
    def test_between_1_and_200_variants(self, client, auth_headers, catalogo, puede_publicar, ids) -> None:
        r = client.post(f"{URL}/piloto", headers=auth_headers, json={"tn_variant_ids": ids, "incluir": True})

        assert r.status_code == 422


@pytest.fixture()
def piloto_17(db, falla_17) -> None:
    """Variant 17 in the pilot with its baseline: TN 1300.00 / stock 2, ours 1100.00 / stock 7."""
    _fila(db, 17).en_piloto = True
    for campo, tn, nuestro in (("precio", "1300.00", "1100.00"), ("stock", "2", "7")):
        db.add(TnSyncCampo(tn_variant_id=17, campo=campo, valor_tn=tn, valor_nuestro_base=nuestro))
    db.flush()


@pytest.fixture()
def tn_escritura(db, monkeypatch, tn_vivo) -> dict:
    """Fakes `patch_stock_price`; `respuesta` is returned (or raised). Item 10's `productos_erp.stock` is now 5."""
    estado = {"respuesta": OK_TN, "llamadas": []}
    _stock(db, 10, 5)

    async def patch_stock_price(self, items, *, pacer=None):
        estado["llamadas"].append(items)
        if isinstance(estado["respuesta"], Exception):
            raise estado["respuesta"]
        return estado["respuesta"]

    monkeypatch.setattr(TiendaNubeProductClient, "patch_stock_price", patch_stock_price)
    return estado


def _flag(monkeypatch, prendido: bool) -> None:
    monkeypatch.setattr(settings, "TN_PUSH_PILOTO_HABILITADO", prendido)


class TestEmpujarAhora:
    MOTIVO = {"motivo": "Precio nuevo de la lista"}

    def test_needs_the_tn_publishing_permission(
        self, client, db, auth_headers, piloto_17, puede_ver, puede_corregir, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)

        r = client.post(f"{URL}/17/empujar-ahora", headers=auth_headers, json=self.MOTIVO)

        assert r.status_code == 403 and PUBLICAR in r.text
        assert tn_escritura["llamadas"] == []

    def test_with_the_flag_off_it_is_a_409_and_writes_nothing(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, False)

        r = client.post(f"{URL}/17/empujar-ahora", headers=auth_headers, json=self.MOTIVO)

        assert r.status_code == 409 and "El envío a Tienda Nube está apagado." in r.text
        assert tn_escritura["llamadas"] == [] and db.query(TnPushLog).count() == 0
        assert _auditoria(db, 17) == []

    def test_pushes_our_price_and_stock_logs_updates_the_baseline_and_audits(
        self, client, db, auth_headers, active_user, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)

        r = client.post(f"{URL}/17/empujar-ahora", headers=auth_headers, json=self.MOTIVO)

        assert r.status_code == 200, r.text
        assert tn_escritura["llamadas"] == [
            [{"id": 1, "variants": [{"id": 17, "price": "1100.00", "inventory_levels": [{"stock": 5}]}]}]
        ]
        assert [(c["campo"], c["valor_tn"], c["valor_nuevo"], c["ok"], c["status_code"]) for c in r.json()] == [
            ("precio", "1300.00", "1100.00", True, 200),
            ("stock", "2", "5", True, 200),
        ]
        logs = db.query(TnPushLog).order_by(TnPushLog.id).all()
        assert [(f.campo, f.modo, f.ok, f.usuario_id) for f in logs] == [
            ("precio", "real", True, active_user.id),
            ("stock", "real", True, active_user.id),
        ]
        base = _base(db, 17)
        assert base["precio"][:2] == ("1100.00", "1100.00") and base["precio"][3] == "1100.00"
        assert base["stock"][:2] == ("5", "5") and base["stock"][2] is not None
        (auditoria,) = [a for a in _auditoria(db, 17) if a.tipo_accion == TipoAccion.TN_VINCULO_EMPUJADO]
        assert auditoria.valores_anteriores == {"precio": "1300.00", "stock": "2"}
        assert auditoria.valores_nuevos == {"precio": "1100.00", "stock": "5"}
        assert auditoria.comentario == "status 200 · Precio nuevo de la lista"
        assert auditoria.usuario_id == active_user.id

    def test_unknown_stock_pushes_the_price_only(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_vivo, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)
        _stock(db, 10, None)

        r = client.post(f"{URL}/17/empujar-ahora", headers=auth_headers, json=self.MOTIVO)

        assert r.status_code == 200, r.text
        assert tn_escritura["llamadas"] == [[{"id": 1, "variants": [{"id": 17, "price": "1100.00"}]}]]

    def test_an_ambiguous_result_keeps_the_baseline(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)
        tn_escritura["respuesta"] = {"ok": False, "status_code": 504, "ambiguous": True, "body": None}

        r = client.post(f"{URL}/17/empujar-ahora", headers=auth_headers, json=self.MOTIVO)

        assert r.status_code == 200, r.text
        assert {c["ok"] for c in r.json()} == {None}
        assert _base(db, 17)["precio"][:2] == ("1300.00", "1100.00")
        assert len(tn_escritura["llamadas"]) == 1

    def test_a_429_is_a_503_with_retry_after_and_is_logged(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)
        tn_escritura["respuesta"] = TnRateLimited(9)

        r = client.post(f"{URL}/17/empujar-ahora", headers=auth_headers, json=self.MOTIVO)

        assert r.status_code == 503 and r.headers["Retry-After"] == "9"
        assert len(tn_escritura["llamadas"]) == 1
        assert {(f.ok, f.status_code) for f in db.query(TnPushLog).all()} == {(False, 429)}

    @pytest.mark.parametrize(
        ("variante", "preparar", "mensaje"),
        [
            (17, lambda db: None, "La variante no está en el piloto."),
            (13, lambda db: setattr(_fila(db, 13), "en_piloto", True), "Solo se envían a Tienda Nube"),
        ],
    )
    def test_only_pilot_rows_in_fallan_en_gbp(
        self, client, db, auth_headers, falla_17, puede_publicar, tn_escritura, monkeypatch, variante, preparar, mensaje
    ) -> None:
        _flag(monkeypatch, True)
        preparar(db)
        db.flush()

        r = client.post(f"{URL}/{variante}/empujar-ahora", headers=auth_headers, json=self.MOTIVO)

        assert r.status_code == 409 and mensaje in r.text
        assert tn_escritura["llamadas"] == [] and db.query(TnPushLog).count() == 0

    @pytest.mark.parametrize(("cuerpo", "status"), [({}, 422), ({"motivo": "   "}, 400)])
    def test_the_reason_is_required(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch, cuerpo, status
    ) -> None:
        _flag(monkeypatch, True)

        r = client.post(f"{URL}/17/empujar-ahora", headers=auth_headers, json=cuerpo)

        assert r.status_code == status
        assert tn_escritura["llamadas"] == []


class TestEmpujarVarios:
    """L-bulk: "Empujar ahora" for the ticked rows or every pilot row, one reason and one confirmation for the batch,
    the single push's gates, never while a drain runs, and a summary of sent and failed variants with the reasons."""

    URL_MASIVO = f"{URL}/empujar"
    MOTIVO = {"motivo": "Precios nuevos de la lista"}

    def test_needs_the_tn_publishing_permission(
        self, client, db, auth_headers, piloto_17, puede_ver, puede_corregir, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)

        r = client.post(self.URL_MASIVO, headers=auth_headers, json={"todos": True, **self.MOTIVO})

        assert r.status_code == 403 and PUBLICAR in r.text
        assert tn_escritura["llamadas"] == []

    def test_with_the_flag_off_it_is_a_409_and_writes_nothing(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, False)

        r = client.post(self.URL_MASIVO, headers=auth_headers, json={"todos": True, **self.MOTIVO})

        assert r.status_code == 409 and "El envío a Tienda Nube está apagado." in r.text
        assert tn_escritura["llamadas"] == [] and db.query(TnPushLog).count() == 0

    def test_ticked_rows_go_in_one_request_and_the_others_are_listed_with_the_reason(
        self, client, db, auth_headers, active_user, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)

        r = client.post(
            self.URL_MASIVO, headers=auth_headers, json={"tn_variant_ids": [17, 12, 13, 999], **self.MOTIVO}
        )

        assert r.status_code == 200, r.text
        assert r.json() == {
            "enviadas": [17, 12],
            "fallidas": [
                {"tn_variant_id": 13, "motivo": "La variante no está en el piloto."},
                {"tn_variant_id": 999, "motivo": "No existe esa variante."},
            ],
        }
        assert tn_escritura["llamadas"] == [
            [
                {
                    "id": 1,
                    "variants": [
                        {"id": 17, "price": "1100.00", "inventory_levels": [{"stock": 5}]},
                        {"id": 12, "inventory_levels": [{"stock": 0}]},
                    ],
                }
            ]
        ]
        empujes = [
            a
            for variante in (12, 17)
            for a in _auditoria(db, variante)
            if a.tipo_accion == TipoAccion.TN_VINCULO_EMPUJADO
        ]
        assert [(a.entidad_id, a.comentario, a.usuario_id) for a in empujes] == [
            (12, "status 200 · Precios nuevos de la lista", active_user.id),
            (17, "status 200 · Precios nuevos de la lista", active_user.id),
        ]

    def test_todos_pushes_every_pilot_row_in_fallan_en_gbp(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)
        _fila(db, 13).en_piloto = True  # in the pilot but not in Fallan en GBP: never pushed
        db.flush()

        r = client.post(self.URL_MASIVO, headers=auth_headers, json={"todos": True, **self.MOTIVO})

        assert r.status_code == 200, r.text
        assert r.json() == {"enviadas": [12, 17], "fallidas": []}
        assert [v["id"] for v in tn_escritura["llamadas"][0][0]["variants"]] == [12, 17]

    def test_a_rejection_is_listed_with_tns_reason(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)
        tn_escritura["respuesta"] = {"ok": False, "status_code": 422, "ambiguous": False, "body": {"price": "inválido"}}

        r = client.post(self.URL_MASIVO, headers=auth_headers, json={"tn_variant_ids": [17], **self.MOTIVO})

        assert r.status_code == 200, r.text
        assert r.json()["enviadas"] == []
        ((fallida),) = r.json()["fallidas"]
        assert fallida["tn_variant_id"] == 17 and fallida["motivo"].startswith("precio: status 422")

    def test_a_429_lists_the_variants_as_not_sent(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)
        tn_escritura["respuesta"] = TnRateLimited(9)

        r = client.post(self.URL_MASIVO, headers=auth_headers, json={"tn_variant_ids": [17], **self.MOTIVO})

        assert r.status_code == 200, r.text
        assert r.json()["enviadas"] == []
        assert "429" in r.json()["fallidas"][0]["motivo"]
        assert len(tn_escritura["llamadas"]) == 1

    def test_while_a_drain_runs_nothing_is_sent(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)

        @contextmanager
        def ocupado(_db):
            yield "drenaje_en_curso"

        monkeypatch.setattr(empuje, "_un_drenaje", ocupado)

        r = client.post(self.URL_MASIVO, headers=auth_headers, json={"todos": True, **self.MOTIVO})

        assert r.status_code == 409 and "Hay un envío automático en curso, probá en un minuto." in r.text
        assert tn_escritura["llamadas"] == [] and db.query(TnPushLog).count() == 0

    def test_a_given_up_item_goes_back_to_the_queue(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch
    ) -> None:
        _flag(monkeypatch, True)
        db.add(TnPushPendiente(item_id=10, token="viejo", motivo="stock", intentos=10, estado=PUSH_ERROR))
        db.flush()

        r = client.post(self.URL_MASIVO, headers=auth_headers, json={"tn_variant_ids": [17], **self.MOTIVO})

        assert r.status_code == 200, r.text
        db.expire_all()
        fila = db.get(TnPushPendiente, 10)
        assert (fila.estado, fila.intentos, fila.token != "viejo") == (PUSH_PENDIENTE, 0, True)

    @pytest.mark.parametrize(
        ("cuerpo", "status"),
        [
            ({"motivo": "x"}, 422),  # neither rows nor todos
            ({"tn_variant_ids": [17], "todos": True, "motivo": "x"}, 422),  # both
            ({"tn_variant_ids": [], "motivo": "x"}, 422),
            ({"tn_variant_ids": list(range(1, 202)), "motivo": "x"}, 422),
            ({"todos": True}, 422),
            ({"todos": True, "motivo": "   "}, 400),
        ],
    )
    def test_rows_or_todos_and_one_reason_are_required(
        self, client, db, auth_headers, piloto_17, puede_publicar, tn_escritura, monkeypatch, cuerpo, status
    ) -> None:
        _flag(monkeypatch, True)

        r = client.post(self.URL_MASIVO, headers=auth_headers, json=cuerpo)

        assert r.status_code == status
        assert tn_escritura["llamadas"] == []


class TestBaseDeStockAlCorregir:
    def test_a_link_change_drops_the_stock_baseline_of_the_old_item(
        self, client, db, auth_headers, catalogo, puede_corregir
    ) -> None:
        db.add(TnSyncCampo(tn_variant_id=12, campo="stock", valor_tn="2", valor_nuestro_base="7"))
        db.flush()

        r = client.post(f"{URL}/12/cambiar", headers=auth_headers, json={"item_id": 10, **MOTIVO})

        assert r.status_code == 200, r.text
        assert set(_base(db, 12)) == {"precio", "precio_promocional"}
