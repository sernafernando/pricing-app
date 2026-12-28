"""The Web Transferencia handlers and the TN push outbox (tn-vinculaciones): a linked item is enqueued (motivo
`web_transferencia`) in the same transaction when `participa_web_transferencia` flips, or when the handler sets or
clears `precio_web_transferencia`; nothing when neither moves. Covers the single toggle, the bulk calculation and the
bulk clean-up (`productos_pricing.py`) and the quick price's clear of the Web prices (`pricing.py`). Each handler's
response and data are as before.

The price engine is faked (`recalcular_precios_web` sets the price of `PRECIOS`): its own rules are pinned in
`tests/integration/test_web_transferencia_congruente.py`. Invented data on the SQLite `db`: items 10, 20 and 30 are
linked to TN, 40 is not."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from app.api.endpoints import pricing as ep
from app.api.endpoints import productos_pricing as epp
from app.api.endpoints.productos_shared import CalculoWebMasivoRequest
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tn_vinculaciones import TnPushPendiente, TnVinculoVariante
from app.services import pricing_calculator

MOTIVO = "web_transferencia"
PRECIOS = {10: Decimal("1000.00"), 20: Decimal("2000.00"), 30: Decimal("3000.00"), 40: Decimal("4000.00")}


@dataclass
class _Resumen:
    cambiados: list = field(default_factory=list)
    omitidos: list = field(default_factory=list)


def _recalcular(db, item_ids, motivo, forzar=False, usuario_id=None, **kwargs) -> _Resumen:
    resumen = _Resumen()
    for fila in db.query(ProductoPricing).filter(ProductoPricing.item_id.in_(list(item_ids))):
        nuevo = PRECIOS[fila.item_id]
        if fila.precio_web_transferencia is None or Decimal(str(fila.precio_web_transferencia)) != nuevo:
            resumen.cambiados.append(fila.item_id)
        fila.precio_web_transferencia = nuevo
    db.flush()
    return resumen


@pytest.fixture()
def mundo(db, monkeypatch: pytest.MonkeyPatch):
    for item_id in (10, 20, 30, 40):
        db.add(ProductoERP(item_id=item_id, codigo=f"C{item_id}", descripcion=f"Item {item_id}", costo=100, iva=21))
    for variant_id, item_id in ((101, 10), (201, 20), (301, 30)):
        db.add(TnVinculoVariante(tn_variant_id=variant_id, tn_product_id=1, item_id=item_id, origen="gbp", estado="ok"))
    db.flush()
    monkeypatch.setattr("app.services.permisos_service.verificar_permiso", lambda *a, **k: True)
    monkeypatch.setattr(pricing_calculator, "costo_ars_actual", lambda db, item_id: 100.0)
    monkeypatch.setattr(pricing_calculator, "costos_ars_actuales", lambda db, ids, tc=None: dict.fromkeys(ids, 100.0))
    monkeypatch.setattr(pricing_calculator, "obtener_tipo_cambio_actual", lambda db, moneda="USD": 1000.0)
    monkeypatch.setattr(epp, "recalcular_precios_web", _recalcular)
    return db


def _pricing(db, item_id: int, participa: bool, precio: str | None, **extra) -> None:
    db.add(
        ProductoPricing(
            item_id=item_id,
            participa_web_transferencia=participa,
            precio_web_transferencia=None if precio is None else Decimal(precio),
            porcentaje_markup_web=6.0,
            **extra,
        )
    )
    db.flush()


def _pendientes(db) -> dict[int, str]:
    db.expire_all()
    return {fila.item_id: fila.motivo for fila in db.query(TnPushPendiente).all()}


def _fila(db, item_id: int) -> ProductoPricing:
    db.expire_all()
    return db.query(ProductoPricing).filter_by(item_id=item_id).one()


class TestToggle:
    def test_turning_it_on_enqueues_the_item_and_answers_as_before(self, mundo, active_user) -> None:
        _pricing(mundo, 10, False, None)

        respuesta = epp.actualizar_web_transferencia(
            10, participa=True, porcentaje_markup=6.0, db=mundo, current_user=active_user
        )

        assert respuesta == {
            "item_id": 10,
            "participa_web_transferencia": True,
            "porcentaje_markup_web": 6.0,
            "web_transf_sigue_clasica": True,
            "precio_web_transferencia": 1000.0,
            "markup_web_real": None,
        }
        fila = _fila(mundo, 10)
        assert fila.participa_web_transferencia is True and Decimal(str(fila.precio_web_transferencia)) == 1000
        assert _pendientes(mundo) == {10: MOTIVO}

    def test_turning_it_off_enqueues_the_item_and_clears_the_price_as_before(self, mundo, active_user) -> None:
        _pricing(mundo, 10, True, "1000.00")

        respuesta = epp.actualizar_web_transferencia(
            10, participa=False, porcentaje_markup=6.0, db=mundo, current_user=active_user
        )

        assert respuesta["participa_web_transferencia"] is False and respuesta["precio_web_transferencia"] is None
        fila = _fila(mundo, 10)
        assert fila.participa_web_transferencia is False and fila.precio_web_transferencia is None
        assert _pendientes(mundo) == {10: MOTIVO}

    def test_no_flip_and_the_same_price_enqueue_nothing(self, mundo, active_user) -> None:
        _pricing(mundo, 10, True, "1000.00")
        _pricing(mundo, 20, False, None)

        epp.actualizar_web_transferencia(10, participa=True, porcentaje_markup=6.0, db=mundo, current_user=active_user)
        epp.actualizar_web_transferencia(20, participa=False, porcentaje_markup=6.0, db=mundo, current_user=active_user)

        assert _pendientes(mundo) == {}

    def test_a_new_price_without_a_flip_enqueues_the_item(self, mundo, active_user) -> None:
        _pricing(mundo, 10, True, "900.00")

        epp.actualizar_web_transferencia(10, participa=True, porcentaje_markup=8.0, db=mundo, current_user=active_user)

        assert _pendientes(mundo) == {10: MOTIVO}

    def test_an_item_without_a_tn_link_is_not_enqueued(self, mundo, active_user) -> None:
        _pricing(mundo, 40, False, None)

        respuesta = epp.actualizar_web_transferencia(
            40, participa=True, porcentaje_markup=6.0, db=mundo, current_user=active_user
        )

        assert respuesta["precio_web_transferencia"] == 4000.0
        assert _pendientes(mundo) == {}


class TestMasivo:
    def test_only_the_items_that_flip_or_get_a_new_price_are_enqueued(self, mundo, active_user) -> None:
        _pricing(mundo, 10, False, None)  # flips on
        _pricing(mundo, 20, True, "2000.00")  # stays on, same price
        _pricing(mundo, 30, True, "2500.00")  # stays on, new price

        respuesta = epp.calcular_web_masivo(
            CalculoWebMasivoRequest(porcentaje_con_precio=6.0, porcentaje_sin_precio=9.0, item_ids=[10, 20, 30]),
            db=mundo,
            current_user=active_user,
        )

        assert respuesta == {
            "procesados": 3,
            "precios_cambiados": 2,
            "sin_precio": 0,
            "calculated": 3,
            "skipped": [],
            "porcentaje_con_precio": 6.0,
            "porcentaje_sin_precio": 9.0,
        }
        assert all(_fila(mundo, i).participa_web_transferencia is True for i in (10, 20, 30))
        assert _pendientes(mundo) == {10: MOTIVO, 30: MOTIVO}

    def test_a_preserved_n_is_left_out_as_before(self, mundo, active_user) -> None:
        _pricing(mundo, 10, False, None, preservar_porcentaje_web=True)

        respuesta = epp.calcular_web_masivo(
            CalculoWebMasivoRequest(porcentaje_con_precio=6.0, porcentaje_sin_precio=9.0, item_ids=[10]),
            db=mundo,
            current_user=active_user,
        )

        assert respuesta["procesados"] == 0
        assert _fila(mundo, 10).participa_web_transferencia is False
        assert _pendientes(mundo) == {}


class TestLimpiar:
    def test_every_item_that_had_it_on_or_a_price_is_enqueued(self, mundo, active_user) -> None:
        _pricing(mundo, 10, True, "1000.00")
        _pricing(mundo, 20, False, "2000.00")
        _pricing(mundo, 30, False, None)
        _pricing(mundo, 40, True, "4000.00")  # not linked

        respuesta = epp.limpiar_web_transferencia(db=mundo, current_user=active_user)

        assert respuesta == {
            "mensaje": "Web transferencia desactivada en todos los productos",
            "productos_actualizados": 2,
        }
        for item_id in (10, 20, 30, 40):
            fila = _fila(mundo, item_id)
            assert fila.participa_web_transferencia is False and fila.precio_web_transferencia is None
        assert _pendientes(mundo) == {10: MOTIVO, 20: MOTIVO}


class TestPrecioRapido:
    @pytest.fixture(autouse=True)
    def _sin_recalculo(self, monkeypatch) -> None:
        # The shared recompute (#2737) runs PostgreSQL-only costo SI SQL; it is tested on its own
        # (`test_encolar.test_the_shared_price_hook_enqueues_its_linked_items`). Here: the handler's own enqueue.
        monkeypatch.setattr("app.api.endpoints.pricing.recalcular_tras_cambio_de_precio", lambda *_a, **_k: None)
        # Clearing the web prices goes through the shared Clásica deletion (clasica-auto-delete S4).
        monkeypatch.setattr("app.services.clasica_auto_delete.recalcular_tras_cambio_de_precio", lambda *_a, **_k: None)

    def test_clearing_the_web_prices_enqueues_an_item_that_had_a_transfer_price(self, mundo, active_user) -> None:
        _pricing(mundo, 10, True, "1000.00", precio_lista_ml=1500.0)
        _pricing(mundo, 20, False, None, precio_lista_ml=2500.0)

        respuesta = ep.setear_precio_rapido(
            10, precio=0, recalcular_cuotas=True, lista_tipo="web", db=mundo, current_user=active_user
        )
        ep.setear_precio_rapido(
            20, precio=0, recalcular_cuotas=True, lista_tipo="web", db=mundo, current_user=active_user
        )

        assert respuesta == {
            "message": "Precios Web borrados",
            "item_id": 10,
            "precios_borrados": True,
            "lista_tipo": "web",
        }
        fila = _fila(mundo, 10)
        assert fila.precio_web_transferencia is None and fila.precio_lista_ml is None
        assert _pendientes(mundo) == {10: MOTIVO}

    def test_clearing_the_pvp_prices_enqueues_nothing(self, mundo, active_user) -> None:
        _pricing(mundo, 10, True, "1000.00", precio_pvp=1800.0)

        respuesta = ep.setear_precio_rapido(
            10, precio=0, recalcular_cuotas=True, lista_tipo="pvp", db=mundo, current_user=active_user
        )

        assert respuesta["message"] == "Precios PVP borrados"
        fila = _fila(mundo, 10)
        assert fila.precio_pvp is None and Decimal(str(fila.precio_web_transferencia)) == 1000
        assert _pendientes(mundo) == {}
