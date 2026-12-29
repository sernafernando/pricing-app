"""Pricing products -> Odoo (odoo-roadmap P3) on Postgres, against an in-memory Odoo that refuses what the real one
refuses (a repeated barcode or product number). `odoo_productos` comes from its migration. Every product is invented."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

import pytest
from app.models.combo_componente import ComboComponente
from app.models.configuracion import Configuracion
from app.models.odoo_producto import OBSERVADO, PENDIENTE, SINCRONIZADO, OdooProducto
from app.models.producto_categoria import ProductoCategoria, ProductoSubcategoria
from app.models.producto_marca import ProductoMarca
from app.models.producto_propio import ProductoPropio
from app.models.tb_brand import TBBrand
from app.models.tb_category import TBCategory
from app.models.tb_item import TBItem
from app.models.tb_item_taxes import TBItemTaxes
from app.models.tb_subcategory import TBSubCategory
from app.models.tb_tax_name import TBTaxName
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct, TrialProductPart
from app.scripts import odoo_productos as script
from app.services import trial_products
from app.services.combos.componentes import CombosNoSincronizados
from app.services.odoo import productos as servicio
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, OdooNoResponde, OdooPermiso, OdooValidacion
from app.workers.context import WorkerContext
from app.workers.handlers.odoo_productos import handler
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

pytestmark = pytest.mark.postgres

_PATH = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "20270188_odoo_productos.py"
_TABLAS = [
    m.__table__
    for m in (
        TBItem,
        TBItemTaxes,
        TBTaxName,
        TBBrand,
        TBCategory,
        TBSubCategory,
        ProductoCategoria,
        ProductoSubcategoria,
        ProductoMarca,
        ProductoPropio,
        ComboComponente,
        Configuracion,
        TrialProduct,
        TrialProductPart,
    )
]
EAN_A, EAN_B = "4006381333931", "5901234123457"


class FakeOdoo:
    """Products, categories and taxes in memory. `fallar` maps `model.method` to the errors its next calls raise;
    `perder_respuesta` makes the next create succeed and its answer never arrive."""

    def __init__(self, con_stock: bool = False, addon: bool = True) -> None:
        self.con_stock, self.addon = con_stock, addon
        self.marcas: Optional[dict[int, str]] = None  # None: `product_brand` is not installed
        self.productos: dict[int, dict[str, Any]] = {}
        self.categorias: dict[int, dict[str, Any]] = {}
        self.impuestos = [
            {"id": 1, "type_tax_use": "sale", "amount": 21.0},
            {"id": 2, "type_tax_use": "purchase", "amount": 21.0},
            {"id": 3, "type_tax_use": "sale", "amount": 10.5},
            {"id": 4, "type_tax_use": "purchase", "amount": 10.5},
        ]
        self.fallar: dict[str, list[Exception]] = {}
        self.perder_respuesta = False
        self.escrituras: list[str] = []
        self._siguiente = 100

    def execute_kw(self, identidad: Identidad, model: str, method: str, args=(), kwargs=None) -> Any:
        operacion = f"{model}.{method}"
        if self.fallar.get(operacion):
            raise self.fallar[operacion].pop(0)
        if method in ("create", "write"):
            self.escrituras.append(operacion)
        if operacion == "product.product.search_read":
            args = (*args, (kwargs or {}).get("context") or {})
        return getattr(self, f"_{model.replace('.', '_')}_{method}")(*args)

    def por_numero(self, item_id: int) -> dict[str, Any]:
        (producto,) = [p for p in self.productos.values() if p.get("pricing_item_id") == item_id]
        return producto

    def _product_product_fields_get(self, _campos) -> dict:
        campos = ["name", *(["pricing_item_id"] if self.addon else []), *(["tracking", "is_storable"] * self.con_stock)]
        campos += ["product_brand_id"] * (self.marcas is not None)
        return {campo: {"type": "x"} for campo in campos}

    def _product_product_search_read(self, dominio, contexto) -> list[dict]:
        if dominio == [("pricing_item_id", ">", 0)]:
            elegidos = [p for p in self.productos.values() if p.get("pricing_item_id")]
        else:
            ((_, _, ids), sin_numero) = dominio
            assert sin_numero == ("pricing_item_id", "in", [False, 0])
            elegidos = [p for i, p in self.productos.items() if i in ids and not p.get("pricing_item_id")]
        return [
            {**p, "product_tmpl_id": [p["product_tmpl_id"], "x"]}
            for p in elegidos
            if p["active"] or contexto.get("active_test") is False
        ]

    def _validar(self) -> None:
        for campo in ("barcode", "pricing_item_id"):
            # Odoo only compares the barcodes of the active products.
            valores = [
                p[campo] for p in self.productos.values() if p.get(campo) and (p["active"] or campo != "barcode")
            ]
            if len(valores) != len(set(valores)):
                raise OdooValidacion("product.product.create", f"repeated {campo}")

    def _product_product_create(self, nuevos) -> list[int]:
        antes, ids = dict(self.productos), []
        for valores in nuevos:
            assert "active" not in valores, "a new Odoo template is always active: archive it afterwards"
            self._siguiente += 1
            ids.append(self._siguiente)
            self.productos[self._siguiente] = {
                **valores,
                "id": self._siguiente,
                "product_tmpl_id": self._siguiente + 5000,
                "active": True,
            }
        try:
            self._validar()
        except OdooValidacion:
            self.productos = antes
            raise
        if self.perder_respuesta:
            self.perder_respuesta = False
            raise OdooNoResponde("product.product.create", "connection error (ReadTimeout)")
        return ids

    def _product_product_read(self, ids) -> list[dict]:
        return [{"id": i, "product_tmpl_id": [self.productos[i]["product_tmpl_id"], "x"]} for i in ids]

    def _product_product_write(self, ids, valores) -> bool:
        assert "active" not in valores, "archiving goes through the template"
        antes = {i: dict(self.productos[i]) for i in ids}
        for i in ids:
            self.productos[i] = {**self.productos[i], **valores}
        try:
            self._validar()
        except OdooValidacion:
            self.productos.update(antes)
            raise
        return True

    def _product_template_write(self, ids, valores) -> bool:
        assert set(valores) == {"active"}
        for producto in self.productos.values():
            if producto["product_tmpl_id"] in ids:
                producto["active"] = valores["active"]
        return True

    def _product_category_search_read(self, _dominio) -> list[dict]:
        return [
            {**c, "parent_id": [c["parent_id"], "x"] if c["parent_id"] else False} for c in self.categorias.values()
        ]

    def _product_category_create(self, nuevas) -> list[int]:
        ids = []
        for valores in nuevas:
            self._siguiente += 1
            self.categorias[self._siguiente] = {**valores, "id": self._siguiente}
            ids.append(self._siguiente)
        return ids

    def _product_category_write(self, ids, valores) -> bool:
        for i in ids:
            self.categorias[i].update(valores)
        return True

    def _product_brand_search_read(self, _dominio) -> list[dict]:
        return [{"id": i, "name": nombre} for i, nombre in sorted(self.marcas.items(), reverse=True)]

    def _product_brand_create(self, nuevas) -> list[int]:
        ids = [900 + len(self.marcas) + n for n in range(len(nuevas))]
        self.marcas.update(zip(ids, (v["name"] for v in nuevas), strict=True))
        return ids

    def _account_tax_search_read(self, _dominio) -> list[dict]:
        return self.impuestos


@pytest.fixture()
def sesion(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def build(eng) -> None:
        with eng.begin() as conn:
            for tabla in _TABLAS:
                tabla.create(bind=conn)
        run_migration(eng, "upgrade", _PATH)

    with throwaway_schema(build) as eng:
        Sesion = sessionmaker(bind=eng)

        @contextmanager
        def abrir() -> Iterator[Session]:
            with Sesion() as db, db.begin():
                yield db

        monkeypatch.setattr(servicio, "get_background_db", abrir)
        monkeypatch.setattr("app.workers.handlers.odoo_productos.get_background_db", abrir)
        with abrir() as db:
            db.add_all(
                [
                    TBTaxName(comp_id=1, tax_id=1, tax_desc="IVA 21", tax_percentage=21),
                    TBTaxName(comp_id=1, tax_id=2, tax_desc="IVA 10.5", tax_percentage=Decimal("10.5")),
                    TBTaxName(comp_id=1, tax_id=3, tax_desc="Exento", tax_percentage=0),
                    TBTaxName(comp_id=1, tax_id=4, tax_desc="IVA 27", tax_percentage=27),
                    TBBrand(comp_id=1, brand_id=5, brand_desc="BLACK &AMP; DEMO"),
                    TBCategory(comp_id=1, cat_id=10, cat_desc="REDES"),
                    TBSubCategory(comp_id=1, cat_id=10, subcat_id=20, subcat_desc="ROUTERS"),
                    ProductoCategoria(id=10),
                    ProductoCategoria(id=11, nombre="Otra"),
                    ProductoMarca(id=5),
                    ProductoMarca(id=6, nombre="Marca propia"),
                    # Combos are told apart only when this table has rows.
                    ComboComponente(combo_item_id=999, componente_item_id=998, cantidad=1),
                ]
            )
            db.flush()
            db.add(ProductoSubcategoria(id=20, categoria_id=10))
        yield abrir


@pytest.fixture()
def odoo(monkeypatch: pytest.MonkeyPatch) -> FakeOdoo:
    fake = FakeOdoo()
    monkeypatch.setattr(servicio, "identidad_sistema", lambda: Identidad(7, "clave-de-prueba-no-real"))
    monkeypatch.setattr(servicio, "cliente", lambda: fake)
    return fake


def _item(sesion, item_id: int, codigo: Optional[str] = None, ivas=(1,), raw: Optional[dict] = None, **campos) -> None:
    datos = {"item_desc": f"producto {item_id}", "cat_id": 10, "subcat_id": 20, "brand_id": 5, "item_expser": True}
    with sesion() as db:
        db.add(
            TBItem(comp_id=1, item_id=item_id, item_code=codigo or f"COD-{item_id}", raw=raw or {}, **datos | campos)
        )
        db.add_all([TBItemTaxes(comp_id=1, item_id=item_id, tax_id=t) for t in ivas])


def _cambiar(sesion, item_id: int, **campos) -> None:
    with sesion() as db:
        for campo, valor in campos.items():
            setattr(db.get(TBItem, (1, item_id)), campo, valor)


def _filas(sesion) -> dict[int, tuple]:
    with sesion() as db:
        return {
            f.pricing_item_id: (f.estado, f.odoo_product_id, f.odoo_template_id, f.ultimo_error)
            for f in db.query(OdooProducto)
        }


def test_a_product_is_created_with_its_data_and_mapped_both_ways(sesion, odoo) -> None:
    _item(sesion, 1, EAN_A, ivas=(2,))

    resumen = servicio.ejecutar(aplicar=True)

    producto = odoo.por_numero(1)
    subcategoria = odoo.categorias[producto["categ_id"]]
    assert (resumen.a_crear, resumen.creados, resumen.fallidos, resumen.categorias_nuevas) == (1, 1, 0, 2)
    assert {k: v for k, v in producto.items() if k not in ("id", "product_tmpl_id", "categ_id")} == {
        "name": "PRODUCTO 1",
        "default_code": EAN_A,
        "barcode": EAN_A,
        "type": "consu",
        "sale_ok": True,
        "taxes_id": [[6, 0, [3]]],
        "supplier_taxes_id": [[6, 0, [4]]],
        "pricing_item_id": 1,
        "list_price": 0.0,
        "active": True,
    }
    assert (subcategoria["name"], subcategoria["pricing_clave"]) == ("ROUTERS", "S20")
    assert odoo.categorias[subcategoria["parent_id"]]["pricing_clave"] == "C10"
    assert _filas(sesion) == {1: (SINCRONIZADO, producto["id"], producto["product_tmpl_id"], None)}
    with sesion() as db:
        assert db.get(OdooProducto, 1).gbp_item_id == 1


def test_a_second_run_writes_nothing(sesion, odoo) -> None:
    _item(sesion, 1)
    servicio.ejecutar(aplicar=True)
    odoo.escrituras.clear()

    resumen = servicio.ejecutar(aplicar=True)

    assert (resumen.sin_cambios, resumen.a_crear, resumen.a_actualizar, odoo.escrituras) == (1, 0, 0, [])


def test_dry_run_and_data_only_write_nothing_anywhere(sesion, odoo, monkeypatch) -> None:
    _item(sesion, 1)
    _item(sesion, 2, ivas=())

    simulada = servicio.ejecutar()

    assert (simulada.a_crear, simulada.creados, simulada.observados) == (1, 0, {2: servicio.SIN_IVA})
    monkeypatch.setattr(servicio, "cliente", lambda: pytest.fail("data only must not reach Odoo"))
    assert servicio.ejecutar(solo_datos=True).observados == {2: servicio.SIN_IVA}
    assert (odoo.escrituras, _filas(sesion)) == ([], {})
    with sesion() as db:
        assert not servicio.activa(db)


def test_only_the_changed_product_is_updated(sesion, odoo) -> None:
    _item(sesion, 1)
    _item(sesion, 2)
    servicio.ejecutar(aplicar=True)
    ids = _filas(sesion)
    _cambiar(sesion, 1, item_desc="otro nombre")
    odoo.escrituras.clear()

    resumen = servicio.ejecutar(aplicar=True)

    assert (resumen.actualizados, resumen.sin_cambios, odoo.escrituras) == (1, 1, ["product.product.write"])
    assert odoo.por_numero(1)["name"] == "OTRO NOMBRE"
    assert _filas(sesion) == ids


def test_the_pricing_master_wins_over_gbp(sesion, odoo) -> None:
    _item(sesion, 1, EAN_A)
    odoo.marcas = {}
    with sesion() as db:
        db.add(ProductoPropio(item_id=1, nombre="Nombre propio", ean=EAN_B, marca_id=6, categoria_id=11))

    servicio.ejecutar(aplicar=True)

    producto = odoo.por_numero(1)
    assert (producto["name"], producto["barcode"]) == ("Nombre propio", EAN_B)
    assert odoo.marcas[producto["product_brand_id"]] == "Marca propia"
    assert producto["default_code"] == EAN_A
    # GBP's subcategory belongs to another category: the product goes to its own category.
    assert odoo.categorias[producto["categ_id"]]["pricing_clave"] == "C11"


def test_a_lost_create_answer_is_linked_and_never_repeated(sesion, odoo) -> None:
    _item(sesion, 1)
    odoo.perder_respuesta = True

    with pytest.raises(servicio.Interrumpida):
        servicio.ejecutar(aplicar=True)
    assert (len(odoo.productos), _filas(sesion)) == (1, {})

    resumen = servicio.ejecutar(aplicar=True)

    assert (len(odoo.productos), resumen.creados, resumen.actualizados) == (1, 0, 1)
    assert _filas(sesion)[1][:2] == (SINCRONIZADO, odoo.por_numero(1)["id"])


def test_a_refused_product_does_not_stop_its_batch(sesion, odoo) -> None:
    for item_id, codigo in ((1, None), (2, EAN_A), (3, None)):
        _item(sesion, item_id, codigo)
    # Someone typed the same barcode by hand in Odoo.
    odoo.productos[50] = {"id": 50, "product_tmpl_id": 5050, "barcode": EAN_A, "active": True}

    resumen = servicio.ejecutar(aplicar=True)

    assert (resumen.creados, resumen.fallidos) == (2, 1)
    assert resumen.errores == {2: "OdooValidacion product.product.create"}
    assert _filas(sesion)[2] == (PENDIENTE, None, None, "OdooValidacion product.product.create")
    with sesion() as db:
        assert db.get(OdooProducto, 2).intentos == 1
        assert not servicio.activa(db)

    del odoo.productos[50]
    assert servicio.ejecutar(aplicar=True).creados == 1
    assert _filas(sesion)[2][0] == SINCRONIZADO


@pytest.mark.parametrize("error", [OdooNoResponde("x.y", "HTTP 502"), OdooPermiso("x.y", "no")])
def test_when_odoo_is_down_or_refuses_the_operator_the_run_stops_and_the_next_goes_on(
    sesion, odoo, monkeypatch, error
) -> None:
    monkeypatch.setattr(servicio, "LOTE", 1)
    for item_id in (1, 2, 3):
        _item(sesion, item_id)
    original = odoo._product_product_create

    def crear(nuevos):
        if nuevos[0]["pricing_item_id"] == 2:
            raise error
        return original(nuevos)

    monkeypatch.setattr(odoo, "_product_product_create", crear)
    with pytest.raises(servicio.Interrumpida) as parada:
        servicio.ejecutar(aplicar=True)
    assert (parada.value.resumen.creados, parada.value.resumen.pendientes) == (1, 2)
    assert set(_filas(sesion)) == {1}

    monkeypatch.setattr(odoo, "_product_product_create", original)
    assert servicio.ejecutar(aplicar=True).creados == 2


def test_a_product_missing_after_an_odoo_restore_is_created_again(sesion, odoo) -> None:
    _item(sesion, 1)
    _item(sesion, 2)
    servicio.ejecutar(aplicar=True)
    viejo_1, viejo_2 = odoo.por_numero(1)["id"], odoo.por_numero(2)["id"]
    odoo.productos.clear()
    odoo._siguiente = viejo_1  # the restored Odoo gives product 1 the id product 2 had
    assert viejo_2 == viejo_1 + 1

    assert servicio.ejecutar(aplicar=True).creados == 2
    assert _filas(sesion)[1][1] == viejo_2


def test_a_repeated_ean_goes_to_the_only_enabled_product(sesion, odoo) -> None:
    _item(sesion, 1, EAN_A)
    _item(sesion, 2, EAN_A, raw={"item_disabled": "1"})
    _item(sesion, 3, EAN_B)
    _item(sesion, 4, EAN_B)

    resumen = servicio.ejecutar(aplicar=True)

    assert resumen.ean_repetidos == {EAN_A: [1, 2], EAN_B: [3, 4]}
    assert [odoo.por_numero(i)["barcode"] for i in (1, 2, 3, 4)] == [EAN_A, False, False, False]
    assert [odoo.por_numero(i)["default_code"] for i in (1, 2, 3, 4)] == [EAN_A, EAN_A, EAN_B, EAN_B]


def test_a_barcode_moves_from_one_product_to_another_in_one_run(sesion, odoo) -> None:
    _item(sesion, 1, "SIN-EAN")
    _item(sesion, 2, EAN_A)
    servicio.ejecutar(aplicar=True)
    _cambiar(sesion, 1, item_code=EAN_A)
    _cambiar(sesion, 2, item_code="SIN-EAN")

    assert servicio.ejecutar(aplicar=True).fallidos == 0
    assert (odoo.por_numero(1)["barcode"], odoo.por_numero(2)["barcode"]) == (EAN_A, False)


@pytest.mark.parametrize(
    ("ivas", "motivo"),
    [
        ((), servicio.SIN_IVA),
        ((1, 2), servicio.VARIOS_IVA),
        ((3,), servicio.IVA_CERO),
        ((4,), servicio.IVA_NO_ESTA_EN_ODOO),
    ],
)
def test_a_product_with_a_doubtful_vat_is_not_sent_until_it_is_fixed(sesion, odoo, ivas, motivo) -> None:
    _item(sesion, 1, ivas=ivas)

    resumen = servicio.ejecutar(aplicar=True)

    assert (resumen.observados, odoo.productos) == ({1: motivo}, {})
    assert _filas(sesion) == {1: (OBSERVADO, None, None, motivo)}

    with sesion() as db:
        db.query(TBItemTaxes).delete()
        db.add(TBItemTaxes(comp_id=1, item_id=1, tax_id=1))
    servicio.ejecutar(aplicar=True)
    assert _filas(sesion)[1][0] == SINCRONIZADO


def test_a_disabled_product_is_archived_and_restored_with_the_same_ids(sesion, odoo) -> None:
    _item(sesion, 1, raw={"item_disabled": "1", "item_not4Sale": "1"})
    servicio.ejecutar(aplicar=True)
    ids = _filas(sesion)
    assert (odoo.por_numero(1)["active"], odoo.por_numero(1)["sale_ok"]) == (False, False)

    _cambiar(sesion, 1, raw={"item_disabled": "0"})
    servicio.ejecutar(aplicar=True)

    assert (odoo.por_numero(1)["active"], odoo.por_numero(1)["sale_ok"]) == (True, True)
    assert _filas(sesion) == ids


def test_a_category_not_for_sale_is_never_created_and_archives_what_was(sesion, odoo) -> None:
    _item(sesion, 1)
    _item(sesion, 2, cat_id=72)
    _item(sesion, 3, cat_id=1)
    assert servicio.ejecutar(aplicar=True).no_corresponde == 2
    assert [p["pricing_item_id"] for p in odoo.productos.values()] == [1]

    _cambiar(sesion, 1, cat_id=72)
    servicio.ejecutar(aplicar=True)
    assert odoo.por_numero(1)["active"] is False


def test_types_and_serials_once_odoo_has_stock(sesion, odoo) -> None:
    _item(sesion, 1)
    _item(sesion, 2, item_expser=False)
    _item(sesion, 3, item_expser=None)
    _item(sesion, 4, cat_id=servicio.CATEGORIA_SERVICIOS)
    _item(sesion, 5)
    with sesion() as db:
        db.add(ComboComponente(combo_item_id=5, componente_item_id=1, cantidad=1))
    servicio.ejecutar(aplicar=True)
    assert "tracking" not in odoo.por_numero(1)

    odoo.con_stock = True  # track A installs `stock`
    assert servicio.ejecutar(aplicar=True).actualizados == 5

    leidos = {i: odoo.por_numero(i) for i in range(1, 6)}
    assert {i: (p["type"], p["is_storable"], p["tracking"]) for i, p in leidos.items()} == {
        1: ("consu", True, "serial"),
        2: ("consu", True, "none"),
        3: ("consu", True, "serial"),
        4: ("service", False, "none"),
        5: ("consu", False, "none"),
    }


def test_brands_are_sent_once_odoo_has_them_and_never_repeated(sesion, odoo) -> None:
    _item(sesion, 1)
    _item(sesion, 2)
    _item(sesion, 3, brand_id=None)
    servicio.ejecutar(aplicar=True)
    assert "product_brand_id" not in odoo.por_numero(1)

    odoo.marcas = {30: "BLACK & DEMO", 31: "BLACK & DEMO"}  # track A installs `product_brand`
    assert servicio.ejecutar(aplicar=True).actualizados == 3

    assert [odoo.por_numero(i)["product_brand_id"] for i in (1, 2, 3)] == [30, 30, False]
    assert len(odoo.marcas) == 2


def test_a_renamed_category_is_renamed_in_odoo(sesion, odoo) -> None:
    _item(sesion, 1)
    servicio.ejecutar(aplicar=True)
    with sesion() as db:
        db.get(ProductoCategoria, 10).nombre = "Conectividad"

    servicio.ejecutar(aplicar=True)

    assert sorted(c["name"] for c in odoo.categorias.values()) == ["Conectividad", "ROUTERS"]


@pytest.mark.parametrize("cambio", [{"raw": {"item_disabled": "1"}}, {"cat_id": 72}])
def test_a_disabled_product_is_archived_even_with_a_doubtful_vat(sesion, odoo, cambio) -> None:
    _item(sesion, 1)
    servicio.ejecutar(aplicar=True)
    _cambiar(sesion, 1, item_desc="otro nombre", **cambio)
    with sesion() as db:
        db.query(TBItemTaxes).delete()

    assert servicio.ejecutar(aplicar=False).a_archivar == 1
    assert odoo.por_numero(1)["active"] is True
    assert servicio.ejecutar(aplicar=True).a_archivar == 1

    # Only the archiving: the rest waits for its VAT.
    assert (odoo.por_numero(1)["active"], odoo.por_numero(1)["name"]) == (False, "PRODUCTO 1")
    assert servicio.ejecutar(aplicar=True).a_archivar == 0


def test_two_products_swap_their_barcodes_in_one_run(sesion, odoo) -> None:
    _item(sesion, 1, EAN_A)
    _item(sesion, 2, EAN_B)
    servicio.ejecutar(aplicar=True)
    _cambiar(sesion, 1, item_code=EAN_B)
    _cambiar(sesion, 2, item_code=EAN_A)

    assert servicio.ejecutar(aplicar=True).fallidos == 0
    assert (odoo.por_numero(1)["barcode"], odoo.por_numero(2)["barcode"]) == (EAN_B, EAN_A)
    assert servicio.ejecutar(aplicar=True).sin_cambios == 2


def test_a_run_stops_when_too_many_products_disappear_from_odoo(sesion, odoo, monkeypatch) -> None:
    monkeypatch.setattr(servicio, "SALTO_MINIMO", 1)
    for item_id in (1, 2, 3):
        _item(sesion, item_id)
    servicio.ejecutar(aplicar=True)
    antes = _filas(sesion)
    odoo.productos.clear()
    ctx = WorkerContext(deadline=datetime.now(UTC) + timedelta(minutes=5))

    assert servicio.ejecutar().perdidos == 3
    odoo.categorias.clear()  # the addon was reinstalled: the categories lost their keys too
    odoo.marcas = {}
    odoo.escrituras.clear()
    assert "3" in (handler.run(ctx).error or "")
    assert (odoo.escrituras, odoo.categorias, odoo.marcas) == ([], {}, {})
    assert (odoo.productos, _filas(sesion)) == ({}, antes)

    assert script.main(["--aplicar"]) == 1
    assert script.main(["--aplicar", "--aceptar-cambios"]) == 0
    assert len(odoo.productos) == 3


def test_a_product_that_only_lost_its_number_gets_it_back(sesion, odoo) -> None:
    _item(sesion, 1)
    _item(sesion, 2, raw={"item_disabled": "1"})
    servicio.ejecutar(aplicar=True)
    antes = _filas(sesion)
    for producto in odoo.productos.values():
        producto["pricing_item_id"] = False

    odoo.escrituras.clear()
    assert (servicio.ejecutar().a_reenlazar, odoo.escrituras) == (2, [])
    resumen = servicio.ejecutar(aplicar=True)

    assert (resumen.creados, resumen.a_reenlazar, len(odoo.productos)) == (0, 2, 2)
    assert _filas(sesion) == antes
    assert odoo.por_numero(1)["id"] == antes[1][1] and odoo.por_numero(2)["id"] == antes[2][1]
    assert servicio.ejecutar(aplicar=True).sin_cambios == 2


def test_a_product_without_number_and_with_another_code_is_left_for_a_person(sesion, odoo) -> None:
    _item(sesion, 1)
    servicio.ejecutar(aplicar=True)
    antes = _filas(sesion)[1]
    odoo.por_numero(1).update(pricing_item_id=False, default_code="OTRO")

    for _ in range(2):  # and it stays so: the link that tells it apart is kept
        resumen = servicio.ejecutar(aplicar=True)
        assert (resumen.creados, resumen.observados) == (0, {1: servicio.NUMERO_PERDIDO})
    assert len(odoo.productos) == 1
    assert _filas(sesion)[1][1:3] == antes[1:3]


def test_a_run_stops_when_too_many_products_lose_their_vat(sesion, odoo, monkeypatch) -> None:
    monkeypatch.setattr(servicio, "SALTO_MINIMO", 1)
    for item_id in (1, 2, 3):
        _item(sesion, item_id)
    servicio.ejecutar(aplicar=True)
    antes = _filas(sesion)
    odoo.impuestos.clear()  # e.g. the VAT tax archived by mistake

    with pytest.raises(servicio.CambioSospechoso):
        servicio.ejecutar(aplicar=True)
    assert _filas(sesion) == antes


def test_the_deadline_is_checked_between_updates(sesion, odoo) -> None:
    for item_id in (1, 2, 3):
        _item(sesion, item_id)
    servicio.ejecutar(aplicar=True)
    for item_id in (1, 2, 3):
        _cambiar(sesion, item_id, item_desc="nuevo")
    respuestas = iter([True, True, False])

    resumen = servicio.ejecutar(aplicar=True, seguir=lambda: next(respuestas, False))

    assert (resumen.actualizados, resumen.pendientes) == (1, 2)
    assert servicio.ejecutar(aplicar=True).actualizados == 2


def test_the_worker_waits_for_a_full_load(sesion, odoo) -> None:
    for item_id in (1, 2, 3):
        _item(sesion, item_id)
    ctx = WorkerContext(deadline=datetime.now(UTC) + timedelta(minutes=5))

    assert servicio.ejecutar(aplicar=True, limite=1).pendientes == 2
    assert handler.run(ctx).detail == {"skipped": "first load not done"}
    assert len(odoo.productos) == 1

    servicio.ejecutar(aplicar=True)
    _item(sesion, 4)
    resultado = handler.run(ctx)

    assert (resultado.success, resultado.detail["creados"], len(odoo.productos)) == (True, 1, 4)


def test_the_worker_out_of_time_leaves_the_rest_for_the_next_run(sesion, odoo) -> None:
    servicio.ejecutar(aplicar=True)
    _item(sesion, 1)
    vencido = WorkerContext(deadline=datetime.now(UTC) - timedelta(seconds=1))

    assert handler.run(vencido).detail["pendientes"] == 1
    assert odoo.productos == {}


def test_one_run_at_a_time(sesion, odoo) -> None:
    _item(sesion, 1)
    with servicio._bloqueo():
        with pytest.raises(servicio.OtraCorridaEnCurso):
            servicio.ejecutar(aplicar=True)
    assert servicio.ejecutar(aplicar=True).creados == 1


def test_it_refuses_to_start_without_the_addon_the_combos_or_a_single_vat_tax(sesion, odoo) -> None:
    _item(sesion, 1)
    odoo.addon = False
    with pytest.raises(OdooNoConfigurado, match="18.0.1.4.0"):
        servicio.ejecutar(aplicar=True)
    odoo.addon = True
    odoo.impuestos.append({"id": 9, "type_tax_use": "sale", "amount": 21.0})
    with pytest.raises(OdooNoConfigurado, match="21 %"):
        servicio.ejecutar(aplicar=True)
    odoo.impuestos.pop()
    with sesion() as db:
        db.query(ComboComponente).delete()
    with pytest.raises(CombosNoSincronizados):
        servicio.ejecutar(aplicar=True)
    assert odoo.escrituras == []


def test_the_script_is_a_dry_run_unless_told_otherwise(sesion, odoo, capsys) -> None:
    _item(sesion, 1)
    _item(sesion, 2, ivas=())

    assert script.main([]) == 0
    salida = capsys.readouterr().out
    assert "a_crear: 1" in salida and "sin_iva: 2" in salida and odoo.productos == {}
    assert script.main(["--aplicar"]) == 0
    assert len(odoo.productos) == 1
    odoo.fallar["product.product.fields_get"] = [OdooNoResponde("product.product.fields_get", "HTTP 502")]
    assert script.main([]) == 1


@pytest.mark.parametrize(
    "argumentos", [["--limite", "5"], ["--aplicar", "--limite", "0"], ["--aplicar", "--solo-datos"]]
)
def test_the_script_refuses_contradictory_options(argumentos) -> None:
    with pytest.raises(SystemExit):
        script.main(argumentos)


@pytest.mark.parametrize(
    ("codigo", "valido"),
    [
        (EAN_A, True),
        ("96385074", True),
        ("036000291452", True),
        ("4006381333932", False),
        ("0000000000000", False),
        ("2611", False),
        (f"{EAN_A}-OB", False),
        ("４００６３８１３３３９３１", False),
        (None, False),
    ],
)
def test_only_a_real_gtin_is_a_barcode(codigo, valido) -> None:
    assert servicio.es_gtin(codigo) is valido


@pytest.mark.parametrize(
    ("columnas", "restriccion"),
    [
        ("(2, 1, NULL, NULL, 'pendiente', NULL)", "odoo_productos_gbp_item_id_key"),
        ("(2, 2, 10, 21, 'pendiente', NULL)", "odoo_productos_odoo_product_id_key"),
        ("(2, 2, 11, 20, 'pendiente', NULL)", "odoo_productos_odoo_template_id_key"),
        ("(2, 2, 11, NULL, 'pendiente', NULL)", "ck_odoo_productos_ids_odoo"),
        ("(2, 2, NULL, NULL, 'sincronizado', 'h')", "ck_odoo_productos_sincronizado"),
        ("(2, 2, NULL, NULL, 'otro', NULL)", "ck_odoo_productos_estado"),
        ("(0, NULL, NULL, NULL, 'pendiente', NULL)", "ck_odoo_productos_pricing_item_id_positivo"),
    ],
)
def test_the_database_keeps_the_map_unique_both_ways(sesion, columnas, restriccion) -> None:
    insertar = (
        "INSERT INTO odoo_productos (pricing_item_id, gbp_item_id, odoo_product_id, odoo_template_id, estado, "
        "hash_enviado) VALUES "
    )
    with sesion() as db:
        db.execute(text(insertar + "(1, 1, 10, 20, 'sincronizado', 'h'), (3, NULL, NULL, NULL, 'pendiente', NULL)"))
    with pytest.raises(IntegrityError, match=restriccion), sesion() as db:
        db.execute(text(insertar + columnas))


def test_the_migration_matches_the_model_and_its_downgrade_drops_it() -> None:
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    assert modulo.TABLA == OdooProducto.__tablename__
    with throwaway_schema(lambda eng: run_migration(eng, "upgrade", _PATH)) as eng:
        with eng.connect() as conn:
            columnas = conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'odoo_productos'"
                )
            ).scalars()
            assert set(columnas) == {c.name for c in OdooProducto.__table__.columns}
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('odoo_productos')")).scalar() is None


UNIT, UNLIMITED, PC = FIRST_TRIAL_ITEM, FIRST_TRIAL_ITEM + 1, FIRST_TRIAL_ITEM + 2


def add_trial_products(sesion) -> None:
    with sesion() as db:
        for item_id, code, units, needs_serial, active in (
            (UNIT, "PRUEBA-SERIE", 10, True, True),
            (UNLIMITED, "PRUEBA-ILIMITADO", None, False, True),
            (PC, "PRUEBA-PC", None, False, False),
        ):
            db.add(
                TrialProduct(
                    item_id=item_id,
                    code=code,
                    name=f"{code} de prueba",
                    ean={UNIT: "2900000000018", UNLIMITED: "2900000000025", PC: "2900000000032"}[item_id],
                    vat="10.5" if item_id == PC else "21",
                    cost=1,
                    price=2,
                    units=units,
                    needs_serial=needs_serial,
                    active=active,
                )
            )
        db.flush()
        db.add(TrialProductPart(item_id=PC, part_item_id=UNIT, quantity=1))


def switch_trial_products(sesion, value: str) -> None:
    with sesion() as db:
        db.merge(Configuracion(clave=trial_products.ODOO_SWITCH, valor=value, tipo="string"))


@pytest.mark.parametrize("value", [None, "apagada"])
def test_no_run_sends_a_trial_product_until_their_own_switch_is_on(sesion, odoo, value) -> None:
    """Neither the first load nor the one of every 30 minutes, which is on in production."""
    _item(sesion, 1)
    add_trial_products(sesion)
    if value:
        switch_trial_products(sesion, value)
    assert servicio.ejecutar(aplicar=True).creados == 1
    result = handler.run(WorkerContext(stop_requested=lambda: False, deadline=datetime.now(UTC) + timedelta(minutes=4)))
    assert (result.success, result.detail["creados"]) == (True, 0)
    assert ([p["pricing_item_id"] for p in odoo.productos.values()], list(_filas(sesion))) == ([1], [1])


def test_a_trial_product_goes_with_its_own_data_and_no_gbp_number(sesion, odoo) -> None:
    _item(sesion, 1)
    add_trial_products(sesion)
    switch_trial_products(sesion, trial_products.ODOO_ON)
    odoo.con_stock = True

    assert servicio.ejecutar(aplicar=True).creados == 4

    sent = {i: odoo.por_numero(i) for i in (UNIT, UNLIMITED, PC)}
    assert {i: (p["type"], p["is_storable"], p["tracking"], p["active"]) for i, p in sent.items()} == {
        UNIT: ("consu", True, "serial", True),
        UNLIMITED: ("service", False, "none", True),
        PC: ("consu", False, "none", False),
    }
    assert (sent[UNIT]["default_code"], sent[UNIT]["barcode"]) == ("PRUEBA-SERIE", "2900000000018")
    assert sent[UNIT]["taxes_id"] != sent[PC]["taxes_id"]
    with sesion() as db:
        assert (db.get(OdooProducto, UNIT).gbp_item_id, db.get(OdooProducto, 1).gbp_item_id) == (None, 1)
    assert servicio.ejecutar(aplicar=True).sin_cambios == 4


def test_turning_their_switch_off_leaves_the_trial_products_that_are_in_odoo(sesion, odoo) -> None:
    _item(sesion, 1)
    add_trial_products(sesion)
    switch_trial_products(sesion, trial_products.ODOO_ON)
    servicio.ejecutar(aplicar=True)
    before = (_filas(sesion), {i: dict(p) for i, p in odoo.productos.items()})
    switch_trial_products(sesion, "apagada")
    odoo.escrituras.clear()
    summary = servicio.ejecutar(aplicar=True)
    assert (summary.sin_cambios, summary.perdidos, odoo.escrituras) == (1, 0, [])
    assert (_filas(sesion), odoo.productos) == before
