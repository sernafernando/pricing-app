"""`calcular-web-masivo` / `calcular-pvp-masivo` / `recalcular-cuotas-masivo` with an explicit `item_ids` write set.

Publicaciones ML resolves its own filters to products (`/ml-publications/view/product-ids`) and asks the bulk
calculation over EXACTLY those ids. With `item_ids` the run touches those products and no other; `filtros` alongside
is refused (422), so no request can mean two sets at once. Without `item_ids` nothing changes (Productos' path).
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from pydantic import ValidationError

from app.api.endpoints.productos_pricing import (
    actualizar_config_cuotas_masivo,
    calcular_pvp_masivo,
    calcular_web_masivo,
    recalcular_cuotas_masivo,
)
from app.api.endpoints.productos_shared import (
    MAX_EXPLICIT_PRODUCT_IDS,
    CalculoPVPMasivoRequest,
    CalculoWebMasivoRequest,
    ConfigCuotasMasivoRequest,
    RecalcularCuotasMasivoRequest,
)
from app.models.auditoria import Auditoria
from app.models.producto import ProductoERP, ProductoPricing
from app.services.ml_publications.view import products as products_service
from tests.integration.test_productos_masivo_cross_db_filters import _seed
from tests.costo_si_lista import costo_si_lista  # noqa: F401  (fixture)

# Written before costo SI: on SQLite the cost reader answers the list cost ('lista', Q1).
pytestmark = [*globals().get("pytestmark", []), pytest.mark.usefixtures("costo_si_lista")]

WEB = {"porcentaje_con_precio": 6.0, "porcentaje_sin_precio": 6.0}
PVP = {"markup_pvp_clasica": 10.0, "adicional_cuotas": 0.0}

_ENDPOINTS = [
    pytest.param(calcular_web_masivo, CalculoWebMasivoRequest, WEB, id="web"),
    pytest.param(calcular_pvp_masivo, CalculoPVPMasivoRequest, PVP, id="pvp"),
]


def _touched(db) -> dict[int, object]:
    """When each product's pricing was last written: both runs stamp it on every product they process (the prices
    themselves need the pricing constants, absent in this harness)."""
    db.expire_all()
    return {p.item_id: p.fecha_modificacion for p in db.query(ProductoPricing).all()}


@pytest.mark.parametrize("endpoint, model, base", _ENDPOINTS)
class TestItemIds:
    def test_the_run_touches_exactly_the_named_products(self, db, endpoint, model, base) -> None:
        user = _seed(db)
        before = _touched(db)

        result = endpoint(request=model(**base, item_ids=[2]), db=db, current_user=user)

        after = _touched(db)
        assert result["procesados"] == 1
        assert after[1] == before[1]  # product 1 is in no filter's way: only the id list decides
        assert after[2] != before[2]

    def test_filtros_alongside_item_ids_is_refused(self, db, endpoint, model, base) -> None:
        with pytest.raises(ValidationError):
            model(**base, item_ids=[1], filtros={"search": "Producto"})

    def test_an_empty_id_list_is_refused_never_read_as_everything(self, db, endpoint, model, base) -> None:
        with pytest.raises(ValidationError):
            model(**base, item_ids=[])

    def test_without_item_ids_the_run_is_the_filtered_one_as_before(self, db, endpoint, model, base) -> None:
        user = _seed(db)

        everything = endpoint(request=model(**base), db=db, current_user=user)
        filtered = endpoint(request=model(**base, filtros={"search": "Producto 1"}), db=db, current_user=user)

        assert (everything["procesados"], filtered["procesados"]) == (2, 1)
        assert "item_ids" not in model(**base).model_dump(exclude_unset=True)

    def test_duplicate_ids_collapse_in_first_seen_order(self, db, endpoint, model, base) -> None:
        assert model(**base, item_ids=[2, 1, 2, 1, 2]).item_ids == [2, 1]

    def test_the_audit_counts_the_unique_ids(self, db, endpoint, model, base) -> None:
        user = _seed(db)

        endpoint(request=model(**base, item_ids=[2, 2, 2]), db=db, current_user=user)

        audit = db.query(Auditoria).order_by(Auditoria.id.desc()).first()
        assert audit.valores_nuevos["item_ids_explicitos"] == 1

    def test_duplicates_do_not_use_up_the_cap(self, db, endpoint, model, base) -> None:
        many = list(range(1, MAX_EXPLICIT_PRODUCT_IDS + 1))
        assert len(model(**base, item_ids=many + many).item_ids) == MAX_EXPLICIT_PRODUCT_IDS

    def test_exactly_the_cap_is_accepted(self, db, endpoint, model, base) -> None:
        many = list(range(1, MAX_EXPLICIT_PRODUCT_IDS + 1))
        assert model(**base, item_ids=many).item_ids == many

    def test_one_over_the_cap_is_refused(self, db, endpoint, model, base) -> None:
        with pytest.raises(ValidationError):
            model(**base, item_ids=list(range(1, MAX_EXPLICIT_PRODUCT_IDS + 2)))


def test_the_bulk_cap_is_the_resolvers_cap() -> None:
    """One constant, so the resolver can never hand the bulk endpoints a set they refuse."""
    assert MAX_EXPLICIT_PRODUCT_IDS == products_service.MAX_PRODUCT_IDS == 10000


GONE = 999  # linked from a publication, no longer in productos_erp


@pytest.mark.parametrize("endpoint, model, base", _ENDPOINTS)
def test_an_id_not_in_the_catalog_refuses_the_whole_run(db, endpoint, model, base) -> None:
    """Never a silent partial run: an explicit set with an unknown product writes nothing and names it."""
    user = _seed(db)
    before = _touched(db)

    with pytest.raises(HTTPException) as exc_info:
        endpoint(request=model(**base, item_ids=[2, GONE]), db=db, current_user=user)

    assert exc_info.value.status_code == 422
    assert str(GONE) in str(exc_info.value.detail)
    assert _touched(db) == before


def test_config_cuotas_with_an_id_not_in_the_catalog_writes_nothing(db, monkeypatch) -> None:
    """It used to create a pricing row for it (a foreign key error, a 500, on Postgres)."""
    monkeypatch.setattr("app.services.permisos_service.verificar_permiso", lambda *a, **k: True)
    user = _seed(db)
    before = _touched(db)

    with pytest.raises(HTTPException) as exc_info:
        actualizar_config_cuotas_masivo(
            body=ConfigCuotasMasivoRequest(item_ids=[2, GONE], recalcular_cuotas_auto=True), db=db, current_user=user
        )

    assert exc_info.value.status_code == 422
    assert str(GONE) in str(exc_info.value.detail)
    assert _touched(db) == before


_CUOTAS = [pytest.param("web", id="cuotas-web"), pytest.param("pvp", id="cuotas-pvp")]


def _loaded(monkeypatch) -> list[list[int]]:
    """The products each `recalcular-cuotas-masivo` run loads. The harness has no ML commissions, so the run skips
    every product before stamping it; the set it loads (handed to the shipping-cost batch) is the one it would write."""
    calls: list[list[int]] = []

    def spy(_db, item_ids):
        calls.append(sorted(item_ids))
        return {}

    monkeypatch.setattr("app.api.endpoints.productos_pricing.resolver_costos_envio_batch", spy)
    return calls


@pytest.mark.parametrize("lista_tipo", _CUOTAS)
class TestRecalcularCuotasItemIds:
    def test_the_run_loads_exactly_the_named_products(self, db, monkeypatch, lista_tipo) -> None:
        user = _seed(db)
        loaded = _loaded(monkeypatch)

        recalcular_cuotas_masivo(
            request=RecalcularCuotasMasivoRequest(lista_tipo=lista_tipo, item_ids=[2]), db=db, current_user=user
        )

        assert loaded == [[2]]

    def test_without_item_ids_the_run_is_the_filtered_one_as_before(self, db, monkeypatch, lista_tipo) -> None:
        user = _seed(db)
        loaded = _loaded(monkeypatch)

        for filtros in ({}, {"filtros": {"search": "Producto 1"}}):
            recalcular_cuotas_masivo(
                request=RecalcularCuotasMasivoRequest(lista_tipo=lista_tipo, **filtros), db=db, current_user=user
            )

        assert loaded == [[1, 2], [1]]

    def test_filtros_alongside_item_ids_is_refused(self, db, lista_tipo) -> None:
        with pytest.raises(ValidationError):
            RecalcularCuotasMasivoRequest(lista_tipo=lista_tipo, item_ids=[1], filtros={"search": "Producto"})

    def test_an_empty_id_list_is_refused_never_read_as_everything(self, db, lista_tipo) -> None:
        with pytest.raises(ValidationError):
            RecalcularCuotasMasivoRequest(lista_tipo=lista_tipo, item_ids=[])

    def test_the_audit_counts_the_unique_ids(self, db, lista_tipo) -> None:
        user = _seed(db)

        recalcular_cuotas_masivo(
            request=RecalcularCuotasMasivoRequest(lista_tipo=lista_tipo, item_ids=[2, 2, 2]), db=db, current_user=user
        )

        audit = db.query(Auditoria).order_by(Auditoria.id.desc()).first()
        assert audit.valores_nuevos["item_ids_explicitos"] == 1

    def test_an_id_not_in_the_catalog_refuses_the_whole_run(self, db, monkeypatch, lista_tipo) -> None:
        user = _seed(db)
        loaded = _loaded(monkeypatch)

        with pytest.raises(HTTPException) as exc_info:
            recalcular_cuotas_masivo(
                request=RecalcularCuotasMasivoRequest(lista_tipo=lista_tipo, item_ids=[2, GONE]),
                db=db,
                current_user=user,
            )

        assert exc_info.value.status_code == 422
        assert str(GONE) in str(exc_info.value.detail)
        assert loaded == []


# Which products a run left without a price, and why (#2928's R1): the count alone did not say it.


def _skipped(result) -> dict[int, str]:
    return {row["item_id"]: row["reason"] for row in result["skipped"]}


@pytest.mark.parametrize("endpoint, model, base", _ENDPOINTS)
def test_the_run_names_the_product_without_cost_it_skipped(db, endpoint, model, base) -> None:
    user = _seed(db)
    db.get(ProductoERP, 2).costo = None
    db.commit()

    result = endpoint(request=model(**base, item_ids=[1, 2]), db=db, current_user=user)

    row = next(r for r in result["skipped"] if r["item_id"] == 2)
    assert row == {"item_id": 2, "codigo": "COD2", "descripcion": "Producto 2", "reason": "sin_costo"}
    assert result["calculated"] == 2 - len(result["skipped"])
    assert result["procesados"] == 1  # as before


def test_web_names_the_products_that_keep_their_own_percentage(db) -> None:
    user = _seed(db)
    db.query(ProductoPricing).filter_by(item_id=2).one().preservar_porcentaje_web = True
    db.commit()

    result = calcular_web_masivo(request=CalculoWebMasivoRequest(**WEB, item_ids=[1, 2]), db=db, current_user=user)

    assert _skipped(result)[2] == "preservar_porcentaje"


def test_web_names_the_products_whose_price_could_not_be_computed(db) -> None:
    """It sets n on them and counts them in `procesados`, but their price stays as it was."""
    user = _seed(db)
    db.get(ProductoERP, 2).iva = None
    db.commit()

    result = calcular_web_masivo(request=CalculoWebMasivoRequest(**WEB, item_ids=[2]), db=db, current_user=user)

    assert (result["procesados"], result["calculated"]) == (1, 0)
    assert _skipped(result) == {2: "sin_iva"}


def test_pvp_names_the_products_without_vat(db) -> None:
    user = _seed(db)
    db.get(ProductoERP, 2).iva = None
    db.commit()

    result = calcular_pvp_masivo(request=CalculoPVPMasivoRequest(**PVP, item_ids=[2]), db=db, current_user=user)

    assert (result["procesados"], result["calculated"]) == (0, 0)
    assert _skipped(result) == {2: "sin_iva"}


@pytest.mark.parametrize("fails", ["error", "raise", None])
def test_pvp_names_the_products_whose_calculation_failed(db, monkeypatch, fails) -> None:
    user = _seed(db)

    def calcular(**_kwargs):
        if fails == "raise":
            raise RuntimeError("invented failure")
        return {"error": "invented"} if fails == "error" else {"precio": 1500.0}

    monkeypatch.setattr("app.services.pricing_calculator.calcular_precio_producto", calcular)

    result = calcular_pvp_masivo(request=CalculoPVPMasivoRequest(**PVP, item_ids=[2]), db=db, current_user=user)

    assert _skipped(result) == ({2: "error_calculo"} if fails else {})
    assert result["calculated"] == (0 if fails else 1)


def test_pvp_names_the_products_in_dollars_without_an_exchange_rate(db, monkeypatch) -> None:
    user = _seed(db)
    db.get(ProductoERP, 2).moneda_costo = "USD"
    db.commit()
    monkeypatch.setattr("app.services.pricing_calculator.obtener_tipo_cambio_actual", lambda *_a, **_k: None)

    result = calcular_pvp_masivo(request=CalculoPVPMasivoRequest(**PVP, item_ids=[2]), db=db, current_user=user)

    assert _skipped(result) == {2: "sin_tipo_cambio"}


@pytest.mark.parametrize("endpoint, model, base", _ENDPOINTS)
def test_naming_the_skipped_products_reads_none_of_them_again(db, endpoint, model, base) -> None:
    """The commit expires the loaded products: naming them after it would be one query per product of the run."""
    user = _seed(db)
    for item_id in (1, 2):
        db.get(ProductoERP, item_id).costo = None
    db.commit()
    committed, reads = [], []
    event.listen(db, "after_commit", lambda _s: committed.append(1), once=True)

    def read(_conn, _cursor, statement, *_a):
        if committed and "FROM productos_erp" in statement:
            reads.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", read)
    try:
        result = endpoint(request=model(**base, item_ids=[1, 2]), db=db, current_user=user)
    finally:
        event.remove(engine, "before_cursor_execute", read)

    assert len(result["skipped"]) == 2
    assert committed and reads == []


def test_pvp_names_the_products_with_only_some_of_their_prices(db, monkeypatch) -> None:
    """One installment plan that cannot be computed keeps its old price: the product is not a plain success."""
    user = _seed(db)
    monkeypatch.setattr(
        "app.services.pricing_calculator.calcular_precio_producto",
        lambda **kwargs: {"error": "invented"} if kwargs["pricelist_id"] == 20 else {"precio": 1500.0},
    )

    result = calcular_pvp_masivo(request=CalculoPVPMasivoRequest(**PVP, item_ids=[2]), db=db, current_user=user)

    assert _skipped(result) == {2: "calculo_parcial"}
    assert float(db.query(ProductoPricing).filter_by(item_id=2).one().precio_pvp) == 1500.0
