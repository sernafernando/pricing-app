"""Web Transferencia always congruent with Clásica (odd/tasks/web-transf-congruente.md).

Owner L1: "si gano 5% y pongo +15% tengo que ganar 20% en web transferencia, siempre congruente." L2: recompute "cada
vez que cambia" (the dollar); a per-product switch next to n; a floor and a rounding step in Setup Markups;
"preservar %" keeps n and the price still follows Clásica; a product without Clásica follows its cost with +n.

Method: SQLite `db` with the costo SI reader's 'lista' stand-in (`tests/costo_si_lista`), one Clásica commission
version, shipping at 0. Product C has a Clásica price, S has none, both USD 100 at TC 1000 unless a test says
otherwise. Invented data.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException

from app.api.endpoints import markups_tienda as emt
from app.api.endpoints import pricing as ep
from app.api.endpoints import productos_pricing as epp
from app.api.endpoints.productos_shared import CalculoWebMasivoRequest
from app.models.comision_versionada import ComisionBase, ComisionVersion
from app.models.markup_tienda import TiendaConfig
from app.models.producto import ProductoERP, ProductoPricing
from app.models.tipo_cambio import TipoCambio
from app.models.tn_vinculaciones import TnPushPendiente, TnVinculoVariante
from app.models.web_transferencia import WebTransferenciaCambio
from app.services import recalcular_markups_service as rms
from app.services import tipo_cambio_service
from app.services import web_transferencia as wt
from app.services.costo_si.despues import pricing as despues_pricing
from app.services.pricing_calculator import (
    calcular_precio_web_transferencia,
    limpio_web_transferencia,
    obtener_constantes_pricing,
)

pytestmark = pytest.mark.usefixtures("costo_si_lista")

C, S, SIN_COSTO_ID = 9301, 9302, 9303
TC = 1000.0
CLASICA = 250_000.0


@pytest.fixture()
def mundo(db, monkeypatch):
    for item_id, costo in ((C, 100), (S, 100), (SIN_COSTO_ID, 0)):
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"C{item_id}",
                descripcion="Producto",
                costo=costo,
                moneda_costo="USD",
                iva=21.0,
                envio=0.0,
                activo=True,
            )
        )
    db.add(TipoCambio(fecha=date.today(), moneda="USD", compra=TC, venta=TC))
    version = ComisionVersion(nombre="Test", fecha_desde=date(2000, 1, 1), activo=True)
    db.add(version)
    db.flush()
    db.add(ComisionBase(version_id=version.id, grupo_id=1, comision_base=12.0))
    db.flush()
    monkeypatch.setattr(ep, "resolver_costo_envio", lambda db, producto, **k: 0.0)
    monkeypatch.setattr("app.services.envio_real_service.resolver_costo_envio", lambda db, producto, **k: 0.0)
    for mod in (epp, rms, wt):
        monkeypatch.setattr(mod, "resolver_costos_envio_batch", lambda db, ids: {})
    monkeypatch.setattr("app.services.permisos_service.verificar_permiso", lambda *a, **k: True)
    monkeypatch.setattr(emt, "verificar_permiso", lambda *a, **k: True)
    return db


def _pricing(db, item_id: int, **valores) -> ProductoPricing:
    base = {"participa_web_transferencia": True, "porcentaje_markup_web": 12.0}
    fila = ProductoPricing(item_id=item_id, **{**base, **valores})
    db.add(fila)
    db.flush()
    return fila


def _fila(db, item_id: int) -> ProductoPricing:
    db.expire_all()
    return db.query(ProductoPricing).filter_by(item_id=item_id).one()


def _vivo(db, item_id: int) -> float:
    """The live Clásica markup of `item_id` (the same helper the recompute uses)."""
    pricing = _fila(db, item_id)
    producto = db.get(ProductoERP, item_id)
    return rms.markup_clasica_vivo(db, pricing, producto, 100 * TC, 0.0, 1)


def _markup_web(db, item_id: int, costo: float = 100 * TC) -> float:
    precio = float(_fila(db, item_id).precio_web_transferencia)
    k = obtener_constantes_pricing(db)
    return (limpio_web_transferencia(precio, 21.0, k["comision_tienda_nube"], k["costo_d"]) - costo) / costo * 100


def _config(db, clave: str, valor: float) -> None:
    db.add(TiendaConfig(clave=clave, valor=valor))
    db.flush()


def _cambios(db, item_id: int):
    return db.query(WebTransferenciaCambio).filter_by(item_id=item_id).order_by(WebTransferenciaCambio.id).all()


# --- the rule ------------------------------------------------------------------------------------------------------


def test_owner_example_5_percent_plus_15_earns_20_on_web(mundo, monkeypatch) -> None:
    """L1 verbatim: "si gano 5% y pongo +15% tengo que ganar 20% en web transferencia"."""
    monkeypatch.setattr(rms, "markup_clasica_vivo", lambda *a, **k: 5.0)
    _pricing(mundo, C, precio_lista_ml=CLASICA, porcentaje_markup_web=15.0)

    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)

    assert wt.markup_objetivo(5.0, 15.0, None) == 20.0
    assert _markup_web(mundo, C) == pytest.approx(20.0, abs=0.02)
    assert float(_fila(mundo, C).markup_web_real) == pytest.approx(20.0, abs=0.02)


def test_target_is_the_live_clasica_markup_not_the_stored_one(mundo) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=50.0)  # stale stored markup
    vivo = _vivo(mundo, C)
    assert vivo != pytest.approx(50.0, abs=1)

    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)

    assert _markup_web(mundo, C) == pytest.approx(vivo + 12.0, abs=0.02)
    cambio = _cambios(mundo, C)[-1]
    assert float(cambio.markup_clasica) == pytest.approx(vivo, abs=0.01)


def test_without_clasica_price_the_web_price_is_cost_plus_n(mundo) -> None:
    """L2 Q7 ("claro"): a product without Clásica follows its cost and the dollar with +n."""
    _pricing(mundo, S, porcentaje_markup_web=12.0)

    wt.recalcular_precios_web(mundo, [S], wt.MOTIVO_CLASICA)

    assert _markup_web(mundo, S) == pytest.approx(12.0, abs=0.02)
    assert _cambios(mundo, S)[-1].markup_clasica is None


def test_floor_raises_the_target_and_holds_after_rounding(mundo, monkeypatch) -> None:
    """L2 Q2 "también pongamos el piso": Clásica −20 % + 12 = −8 %, floor 10 % → at least 10 %."""
    monkeypatch.setattr(rms, "markup_clasica_vivo", lambda *a, **k: -20.0)
    _config(mundo, wt.CLAVE_PISO_ACTIVO, 1)
    _config(mundo, wt.CLAVE_PISO, 10)
    _config(mundo, wt.CLAVE_REDONDEO, 1000)
    _pricing(mundo, C, precio_lista_ml=CLASICA)

    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)

    assert _markup_web(mundo, C) >= 10.0
    assert float(_fila(mundo, C).precio_web_transferencia) % 1000 == 0
    assert float(_cambios(mundo, C)[-1].piso) == 10.0


def test_floor_off_keeps_todays_behaviour(mundo, monkeypatch) -> None:
    """Default until the owner sets it: no floor (a saved floor with the switch at 0 is ignored)."""
    monkeypatch.setattr(rms, "markup_clasica_vivo", lambda *a, **k: -20.0)
    _config(mundo, wt.CLAVE_PISO, 10)
    _pricing(mundo, C, precio_lista_ml=CLASICA)

    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)

    assert _markup_web(mundo, C) == pytest.approx(-8.0, abs=0.02)


@pytest.mark.parametrize(("guardado", "paso"), [(None, 10), (1, 1), (100, 100), (1000, 1000), (7, 10)])
def test_rounding_step_comes_from_setup_markups(mundo, guardado, paso) -> None:
    """L2 Q5: a rounding selector in Setup Markups; missing or unknown → $10, today's step."""
    if guardado is not None:
        _config(mundo, wt.CLAVE_REDONDEO, guardado)
    assert wt.leer_ajustes(mundo).redondeo == paso


def test_calculator_rounds_to_the_given_step() -> None:
    for paso in (1, 10, 100, 1000):
        r = calcular_precio_web_transferencia(123_456.0, 21.0, 0.2, 1.0, 7.2, redondeo=paso)
        assert r["precio"] % paso == 0
    assert calcular_precio_web_transferencia(123_456.0, 21.0, 0.2, 1.0, 7.2)["precio"] % 10 == 0


# --- who is written -------------------------------------------------------------------------------------------------


def test_switch_off_is_not_followed_automatically_but_an_explicit_edit_prices_it(mundo) -> None:
    """L2 Q2 "que se pueda habilitar por producto tal como está el adicional"."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_web_transferencia=1.0, web_transf_sigue_clasica=False)

    wt.recalcular_precios_web(mundo, None, wt.MOTIVO_TC)
    assert float(_fila(mundo, C).precio_web_transferencia) == 1.0

    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_N, forzar=True)
    assert float(_fila(mundo, C).precio_web_transferencia) != 1.0


def test_existing_products_follow_by_default(mundo) -> None:
    """Owner "claro"/"siguen": the switch defaults to on."""
    assert _pricing(mundo, C).web_transf_sigue_clasica is True


def test_not_participating_and_unknown_cost_are_never_written(mundo) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, participa_web_transferencia=False, precio_web_transferencia=5.0)
    _pricing(mundo, SIN_COSTO_ID, precio_web_transferencia=7.0)

    resumen = wt.recalcular_precios_web(mundo, None, wt.MOTIVO_TC)

    assert float(_fila(mundo, C).precio_web_transferencia) == 5.0
    assert float(_fila(mundo, SIN_COSTO_ID).precio_web_transferencia) == 7.0
    assert (SIN_COSTO_ID, wt.SIN_COSTO) in resumen.omitidos
    assert _cambios(mundo, C) == [] and _cambios(mundo, SIN_COSTO_ID) == []


def test_recompute_is_idempotent_and_keeps_a_backup_row(mundo) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_web_transferencia=100_000.0, markup_web_real=1.0)

    primero = wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA, usuario_id=7)
    segundo = wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)

    assert primero.cambiados == [C] and segundo.cambiados == [] and segundo.sin_cambio == 1
    (cambio,) = _cambios(mundo, C)
    assert float(cambio.precio_anterior) == 100_000.0
    assert float(cambio.precio_nuevo) == float(_fila(mundo, C).precio_web_transferencia)
    assert float(cambio.markup_web_anterior) == 1.0
    assert cambio.motivo == wt.MOTIVO_CLASICA and cambio.lote_id == primero.lote_id and cambio.usuario_id == 7
    assert float(cambio.porcentaje_markup_web) == 12.0 and cambio.redondeo == 10
    assert float(cambio.costo_ars) == 100_000.0 and float(cambio.tipo_cambio) == TC


# --- triggers --------------------------------------------------------------------------------------------------------


def test_dollar_change_recomputes_every_following_product_once(mundo) -> None:
    """L2 Q1 "cada vez que cambia": a new rate moves the web price of a USD product; the same inputs do nothing."""
    _pricing(mundo, C, precio_lista_ml=CLASICA)
    _pricing(mundo, S)
    assert wt.recalcular_si_cambio_global(mundo) is not None
    antes = {i: float(_fila(mundo, i).precio_web_transferencia) for i in (C, S)}
    assert wt.recalcular_si_cambio_global(mundo) is None

    mundo.query(TipoCambio).filter_by(moneda="USD").update({"venta": 1100.0})
    mundo.flush()
    resumen = wt.recalcular_si_cambio_global(mundo)

    assert resumen is not None and sorted(resumen.cambiados) == [C, S]
    assert float(_fila(mundo, S).precio_web_transferencia) > antes[S]
    assert float(_fila(mundo, C).precio_web_transferencia) != antes[C]
    assert _cambios(mundo, S)[-1].motivo == wt.MOTIVO_TC
    assert wt.recalcular_si_cambio_global(mundo) is None


def test_a_dollar_change_enqueues_the_linked_items_whose_web_price_moved_for_the_tn_push(mundo) -> None:
    """The daily dollar recompute does not go through the shared price hook: the web price writer itself enqueues
    the items it changed (tn-vinculaciones outbox), so their TN price does not wait for the nightly review."""
    _pricing(mundo, C, precio_lista_ml=CLASICA)
    _pricing(mundo, S)
    mundo.add(TnVinculoVariante(tn_variant_id=9001, tn_product_id=1, item_id=S, origen="gbp", estado="ok"))
    wt.recalcular_si_cambio_global(mundo)
    mundo.query(TnPushPendiente).delete()
    mundo.flush()

    mundo.query(TipoCambio).filter_by(moneda="USD").update({"venta": 1100.0})
    mundo.flush()
    wt.recalcular_si_cambio_global(mundo)

    mundo.expire_all()
    assert {f.item_id: f.motivo for f in mundo.query(TnPushPendiente).all()} == {S: "precio"}


def test_saving_the_rounding_recomputes_on_the_next_pass(mundo) -> None:
    _pricing(mundo, S)
    wt.recalcular_si_cambio_global(mundo)
    _config(mundo, wt.CLAVE_REDONDEO, 1000)

    assert wt.recalcular_si_cambio_global(mundo) is not None
    assert float(_fila(mundo, S).precio_web_transferencia) % 1000 == 0


def test_bna_rate_change_wakes_the_web_recompute(mundo, monkeypatch) -> None:
    avisos = []
    monkeypatch.setattr(wt, "notificar", lambda db: avisos.append(1))
    monkeypatch.setattr(tipo_cambio_service.sell_out_queue, "enqueue_por_bna", lambda db, hoy: None)

    tipo_cambio_service.guardar_cotizacion_bna(mundo, 1050.0, 1100.0)
    assert avisos == [1]
    tipo_cambio_service.guardar_cotizacion_bna(mundo, 1050.0, 1100.0)  # same rate: nothing to follow
    assert avisos == [1]


def test_clasica_edit_moves_the_web_price(mundo, active_user) -> None:
    """L1: "si precio clásica cambia se tiene que recalcular" — the price modal (`/precios/set`)."""
    _pricing(mundo, C, precio_lista_ml=CLASICA)
    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)
    antes = float(_fila(mundo, C).precio_web_transferencia)

    ep.setear_precio(ep.SetPrecioRequest(item_id=C, precio_lista_ml=CLASICA * 1.2), db=mundo, current_user=active_user)

    assert float(_fila(mundo, C).precio_web_transferencia) > antes
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 12.0, abs=0.02)
    assert _cambios(mundo, C)[-1].usuario_id == active_user.id


def test_quick_clasica_edit_moves_the_web_price_and_keeps_preserved_n(mundo, active_user) -> None:
    """L2 Q6: "siguen a clásica, lo que se preserva es el +n"."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, porcentaje_markup_web=20.0, preservar_porcentaje_web=True)

    ep.setear_precio_rapido(
        C, precio=CLASICA * 1.1, recalcular_cuotas=False, lista_tipo="web", db=mundo, current_user=active_user
    )

    fila = _fila(mundo, C)
    assert float(fila.porcentaje_markup_web) == 20.0
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 20.0, abs=0.02)


def test_quick_clasica_edit_with_n_zero_makes_the_web_earn_the_clasica_markup(mundo, active_user) -> None:
    """+0 % means web = Clásica's markup (S1). Before this change a 0 % skipped the quick-edit web recompute."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, porcentaje_markup_web=0.0, precio_web_transferencia=1.0)

    ep.setear_precio_rapido(
        C, precio=CLASICA * 1.1, recalcular_cuotas=False, lista_tipo="web", db=mundo, current_user=active_user
    )

    assert float(_fila(mundo, C).precio_web_transferencia) != 1.0
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C), abs=0.02)


def test_quick_clasica_edit_skips_a_product_whose_switch_is_off(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_web_transferencia=1.0, web_transf_sigue_clasica=False)

    ep.setear_precio_rapido(
        C, precio=CLASICA * 1.1, recalcular_cuotas=False, lista_tipo="web", db=mundo, current_user=active_user
    )

    assert float(_fila(mundo, C).precio_web_transferencia) == 1.0


def test_bulk_clasica_markup_moves_the_web_price(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA)

    ep.aplicar_markup_masivo(
        ep.AplicarMarkupMasivoRequest(markup_objetivo=30.0, recalcular_cuotas=False, item_ids=[C]),
        db=mundo,
        current_user=active_user,
    )

    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 12.0, abs=0.02)


def test_bulk_clasica_markup_marks_the_clasica_origin_manual(mundo, active_user) -> None:
    """odd/tasks/clasica-precio-mas-bajo.md S5: the bulk markup is a manual Clásica price, so the lowest-publication
    rule does not overwrite it until the winning publication changes after it (prod 19/11: item 22 reverted)."""
    from app.models.producto_precio_origen import ProductoPrecioOrigen

    _pricing(mundo, C, precio_lista_ml=CLASICA)

    ep.aplicar_markup_masivo(
        ep.AplicarMarkupMasivoRequest(markup_objetivo=30.0, recalcular_cuotas=False, item_ids=[C]),
        db=mundo,
        current_user=active_user,
    )

    origin = (
        mundo.query(ProductoPrecioOrigen)
        .filter(ProductoPrecioOrigen.item_id == C, ProductoPrecioOrigen.column_key == "precio_lista_ml")
        .one()
    )
    assert origin.origen == "manual"


def test_costo_si_change_moves_the_web_price(mundo, monkeypatch) -> None:
    """L1: "si cambia el markup de clásica también se tiene que re calcular" — the costo SI follow-up."""
    monkeypatch.setattr(despues_pricing.lote, "combos_con", lambda db, ids: {})
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_web_transferencia=1.0)

    despues_pricing.recalcular_markups(mundo, C, date.today())

    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 12.0, abs=0.02)
    assert _cambios(mundo, C)[-1].motivo == wt.MOTIVO_COSTO_SI


def test_a_web_recompute_failure_never_blocks_the_costo_si_pass(mundo, monkeypatch) -> None:
    """#2420 review: the costo SI follow-up recomputes the markups even if the web recompute fails; the failure is
    logged and the web prices are queued again (the worker's next pass redoes them all)."""
    monkeypatch.setattr(despues_pricing.lote, "combos_con", lambda db, ids: {})
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=999.0)
    wt.guardar_firma(mundo, wt.firma_global(mundo))

    def falla(*a, **k):
        raise RuntimeError("web down")

    monkeypatch.setattr(despues_pricing, "recalcular_precios_web", falla)

    despues_pricing.recalcular_markups(mundo, C, date.today())

    assert float(_fila(mundo, C).markup_calculado) == pytest.approx(_vivo(mundo, C), abs=0.02)
    assert wt.firma_aplicada(mundo) is None


def test_one_failing_product_does_not_stop_the_others(mundo, monkeypatch) -> None:
    """#2420 review: a product whose computation raises is skipped and reported; the rest are still priced."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_web_transferencia=1.0)
    _pricing(mundo, S, precio_web_transferencia=1.0)
    original = rms.markup_clasica_vivo

    def falla_en_c(db, p, *a):
        if p.item_id == C:
            raise RuntimeError("boom")
        return original(db, p, *a)

    monkeypatch.setattr(rms, "markup_clasica_vivo", falla_en_c)

    resumen = wt.recalcular_precios_web(mundo, [C, S], wt.MOTIVO_TC)

    assert resumen.omitidos == [(C, wt.ERROR_CALCULO)] and resumen.cambiados == [S]
    assert float(_fila(mundo, C).precio_web_transferencia) == 1.0
    assert float(_fila(mundo, S).precio_web_transferencia) != 1.0


@pytest.mark.parametrize(
    ("guardado", "esperado"),
    [
        ({wt.CLAVE_REDONDEO: 37, wt.CLAVE_PISO_ACTIVO: 1, wt.CLAVE_PISO: 8}, (10, 8.0)),
        ({wt.CLAVE_REDONDEO: 100, wt.CLAVE_PISO_ACTIVO: 1, wt.CLAVE_PISO: 5000}, (100, None)),
        ({wt.CLAVE_REDONDEO: 1000, wt.CLAVE_PISO_ACTIVO: 7, wt.CLAVE_PISO: 8}, (1000, None)),
    ],
)
def test_each_web_setting_falls_back_to_its_default_on_its_own(mundo, guardado, esperado) -> None:
    """#2420 review: a bad stored value degrades only its own setting ($10 rounding / floor off), not the others."""
    for clave, valor in guardado.items():
        _config(mundo, clave, valor)

    ajustes = wt.leer_ajustes(mundo)

    assert (ajustes.redondeo, ajustes.piso) == esperado


def test_n_edit_prices_with_the_live_clasica_and_sets_the_switch(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=50.0)

    r = epp.actualizar_web_transferencia(
        C, participa=True, porcentaje_markup=15.0, sigue_clasica=False, db=mundo, current_user=active_user
    )

    fila = _fila(mundo, C)
    assert r["web_transf_sigue_clasica"] is False and fila.web_transf_sigue_clasica is False
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 15.0, abs=0.02)
    assert _cambios(mundo, C)[-1].motivo == wt.MOTIVO_N

    epp.actualizar_web_transferencia(C, participa=True, porcentaje_markup=15.0, db=mundo, current_user=active_user)
    assert _fila(mundo, C).web_transf_sigue_clasica is False  # None keeps it


def test_n_edit_without_cost_is_rejected_and_writes_nothing(mundo, active_user) -> None:
    _pricing(mundo, SIN_COSTO_ID, precio_web_transferencia=7.0, porcentaje_markup_web=12.0)

    with pytest.raises(HTTPException) as exc:
        epp.actualizar_web_transferencia(
            SIN_COSTO_ID, participa=True, porcentaje_markup=30.0, db=mundo, current_user=active_user
        )

    assert exc.value.status_code == 400
    fila = _fila(mundo, SIN_COSTO_ID)
    assert float(fila.precio_web_transferencia) == 7.0 and float(fila.porcentaje_markup_web) == 12.0


def test_bulk_web_tool_uses_the_live_clasica_and_skips_preserved_n(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=50.0, web_transf_sigue_clasica=False)
    _pricing(mundo, S, porcentaje_markup_web=20.0, preservar_porcentaje_web=True)

    r = epp.calcular_web_masivo(
        CalculoWebMasivoRequest(porcentaje_con_precio=6.0, porcentaje_sin_precio=9.0, item_ids=[C, S]),
        db=mundo,
        current_user=active_user,
    )

    assert r["procesados"] == 1 and r["precios_cambiados"] == 1 and r["sin_precio"] == 0
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 6.0, abs=0.02)
    assert float(_fila(mundo, S).porcentaje_markup_web) == 20.0
    assert _cambios(mundo, C)[-1].motivo == wt.MOTIVO_MASIVO


def test_a_price_that_does_not_converge_or_is_not_positive_is_never_written(mundo, monkeypatch) -> None:
    """Verifier #2420 B1: a Clásica markup far below -100 % (prod items 758/764/765, -4656 %) made the solver diverge
    to a NEGATIVE price, rewritten on every dollar pass. Such a product is skipped and reported, its price untouched."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_web_transferencia=5000.0, markup_web_real=3.0)
    monkeypatch.setattr(rms, "markup_clasica_vivo", lambda *a, **k: -4656.0)

    resumen = wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_TC)

    assert resumen.cambiados == [] and resumen.omitidos == [(C, wt.SIN_PRECIO_VALIDO)]
    fila = _fila(mundo, C)
    assert (float(fila.precio_web_transferencia), float(fila.markup_web_real)) == (5000.0, 3.0)
    assert _cambios(mundo, C) == []


def test_bulk_web_tool_locks_its_rows_before_changing_n(mundo, active_user, monkeypatch) -> None:
    """Verifier #2420 B2: the bulk tool set n on many rows (flushed in PK order) BEFORE the engine locked them in
    item order, so it could deadlock with a worker chunk. It now takes the item-ordered locks first."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, porcentaje_markup_web=3.0)
    vistos = []
    original = wt.bloquear_filas

    def espiar(db, item_ids):
        vistos.append((sorted(item_ids), float(_fila(db, C).porcentaje_markup_web)))
        return original(db, item_ids)

    monkeypatch.setattr(epp, "bloquear_filas", espiar)

    epp.calcular_web_masivo(
        CalculoWebMasivoRequest(porcentaje_con_precio=6.0, porcentaje_sin_precio=9.0, item_ids=[C]),
        db=mundo,
        current_user=active_user,
    )

    assert vistos[0] == ([C], 3.0)  # locked while n was still the old one
    assert float(_fila(mundo, C).porcentaje_markup_web) == 6.0


# --- Setup Markups settings ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("clave", "valor"),
    [(wt.CLAVE_REDONDEO, 50), (wt.CLAVE_PISO_ACTIVO, 2), (wt.CLAVE_PISO, -150), (wt.CLAVE_PISO, 5000)],
)
def test_invalid_web_settings_are_rejected(mundo, active_user, clave, valor) -> None:
    with pytest.raises(HTTPException) as exc:
        emt.actualizar_config_valor(clave, emt.ConfigUpdate(valor=valor), db=mundo, current_user=active_user)
    assert exc.value.status_code == 422
    assert mundo.query(TiendaConfig).filter_by(clave=clave).first() is None


def test_saving_a_web_setting_wakes_the_recompute_and_other_keys_do_not(mundo, active_user, monkeypatch) -> None:
    avisos = []
    monkeypatch.setattr(wt, "notificar", lambda db: avisos.append(1))

    emt.actualizar_config_valor(wt.CLAVE_REDONDEO, emt.ConfigUpdate(valor=100), db=mundo, current_user=active_user)
    emt.actualizar_config_valor("markup_web_tarjeta", emt.ConfigUpdate(valor=5), db=mundo, current_user=active_user)

    assert avisos == [1]
    assert wt.leer_ajustes(mundo).redondeo == 100


# --- worker ----------------------------------------------------------------------------------------------------------


def test_worker_recomputes_once_per_change_of_the_shared_inputs(mundo, monkeypatch) -> None:
    from contextlib import contextmanager

    from app.workers.handlers import web_transferencia_recalc as handler_mod

    @contextmanager
    def sesion():
        yield mundo

    monkeypatch.setattr(handler_mod, "get_background_db", sesion)
    _pricing(mundo, S)
    handler = handler_mod.web_transferencia_recalc

    assert (handler.name, handler.channels) == ("web_transf.recalc", (wt.CANAL,))
    primero = handler.run(None)
    segundo = handler.run(None)

    assert primero.success and primero.detail["recalculado"] is True and primero.detail["cambiados"] == 1
    assert segundo.success and segundo.detail == {"recalculado": False}


# --- every stored % follows a price write at once (owner: "tiene que ser inmediato se actualice un producto") -------


def _promo_en_clasica(db, monkeypatch, item_id: int, precio: float, pricelist_id: int = 4) -> None:
    """A price change on the product's publication. Clásica (4) arrives as the lowest ACTIVE Clásica publication
    (our link + ml_items gold_special active + the sale price the buyer pays); other lists as an applied ML promo
    written by the promo worker (`drain_promo_refresh`)."""
    from decimal import Decimal

    from app.core.config import settings
    from app.models.ml_publications import MlItem, MlItemProductLink, MlItemSalePrice
    from app.models.publicacion_ml import PublicacionML
    from app.services import promo_price_propagation as ppp

    mla = f"MLA{item_id}{pricelist_id}"
    db.add(PublicacionML(mla=mla, item_id=item_id, pricelist_id=pricelist_id))
    if pricelist_id == 4:
        db.add(
            MlItemProductLink(
                item_id=mla,
                variation_id=0,
                source="sku_auto",
                match_status="linked",
                producto_item_id=item_id,
                linked_at=datetime(2026, 6, 1, tzinfo=UTC),
            )
        )
        db.add(MlItem(item_id=mla, listing_type_id="gold_special", status="active"))
        db.add(MlItemSalePrice(item_id=mla, amount=Decimal(str(precio))))
    db.flush()
    monkeypatch.setattr(settings, "PROMOS_WRITE_ENABLED", True)
    monkeypatch.setattr(
        ppp,
        "fetch_item_promotions",
        lambda mla, active_only=True: [{"promotion_id": "P-1", "status": "started", "price": precio}],
    )
    ppp.recompute_item(db, item_id)
    db.commit()


def test_lowest_clasica_publication_moves_the_stored_markup_and_the_web_price_at_once(mundo, monkeypatch) -> None:
    """Prod 2026-12-16, item 337: the Clásica price rose, the web price kept the old -6 % Clásica until someone saved
    the web modal, and the Clásica % waited for the next `sync_completo`."""
    _pricing(mundo, C, precio_lista_ml=CLASICA)
    rms.recalcular_markups_guardados(mundo, [C])
    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)
    mundo.commit()
    antes = float(_fila(mundo, C).precio_web_transferencia)

    _promo_en_clasica(mundo, monkeypatch, C, CLASICA * 1.2)

    fila = _fila(mundo, C)
    assert float(fila.precio_lista_ml) == CLASICA * 1.2
    assert float(fila.markup_calculado) == pytest.approx(_vivo(mundo, C), abs=0.01)
    assert float(fila.precio_web_transferencia) > antes
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 12.0, abs=0.02)
    assert float(fila.markup_web_real) == pytest.approx(_markup_web(mundo, C), abs=0.02)
    assert _cambios(mundo, C)[-1].motivo == wt.MOTIVO_PROMO


def test_promo_on_pvp_moves_the_stored_pvp_markup(mundo, monkeypatch) -> None:
    _pricing(mundo, C, precio_pvp=CLASICA, markup_pvp=-99.0)
    mundo.commit()

    _promo_en_clasica(mundo, monkeypatch, C, CLASICA * 1.2, pricelist_id=12)

    fila = _fila(mundo, C)
    assert float(fila.precio_pvp) == CLASICA * 1.2
    assert float(fila.markup_pvp) > 0


def test_clasica_cuota_edit_moves_the_stored_markup_and_the_web_price(mundo, active_user, monkeypatch) -> None:
    """`/precios/set-cuota` with `clasica` writes the Clásica price: its % and the web price follow in the same call."""
    monkeypatch.setattr("app.services.permisos_service.PermisosService.tiene_algun_permiso", lambda *a, **k: True)
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=-99.0)
    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)
    mundo.commit()
    antes = float(_fila(mundo, C).precio_web_transferencia)
    mundo.autoflush = False  # as prod's SessionLocal: the edited price must survive the recompute's row lock

    ep.setear_precio_cuota(C, "clasica", CLASICA * 1.2, lista_tipo="web", db=mundo, current_user=active_user)

    fila = _fila(mundo, C)
    assert float(fila.precio_lista_ml) == CLASICA * 1.2
    assert float(fila.markup_calculado) == pytest.approx(_vivo(mundo, C), abs=0.01)
    assert float(fila.precio_web_transferencia) > antes
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 12.0, abs=0.02)
    assert _cambios(mundo, C)[-1].usuario_id == active_user.id


def test_clearing_clasica_with_a_cuota_edit_reprices_the_web_over_cost_plus_n(mundo, active_user, monkeypatch) -> None:
    """Clearing the Clásica price (`set-cuota`, precio 0) leaves a product without Clásica: the web price targets n
    alone over its cost (L2 Q7) right away, not the markup of the price that was just removed."""
    monkeypatch.setattr("app.services.permisos_service.PermisosService.tiene_algun_permiso", lambda *a, **k: True)
    _pricing(mundo, C, precio_lista_ml=CLASICA)
    wt.recalcular_precios_web(mundo, [C], wt.MOTIVO_CLASICA)
    mundo.commit()
    mundo.autoflush = False

    ep.setear_precio_cuota(C, "clasica", 0, lista_tipo="web", db=mundo, current_user=active_user)

    fila = _fila(mundo, C)
    assert fila.precio_lista_ml is None
    assert (fila.markup_calculado, fila.markup_rebate, fila.markup_oferta) == (None, None, None)
    assert _markup_web(mundo, C) == pytest.approx(12.0, abs=0.02)
    assert float(fila.markup_web_real) == pytest.approx(_markup_web(mundo, C), abs=0.02)


# --- ONE rule: every price writer leaves every stored % equal to the one shared recompute's ------------------------

_MARKUPS = tuple(m for _, m in rms.MARKUPS_GUARDADOS)
_RANCIOS = dict.fromkeys(("markup_calculado", "markup_rebate", "markup_oferta", "markup_pvp"), -99.0)


def _markups(db, item_id: int) -> dict:
    fila = _fila(db, item_id)
    return {m: (None if getattr(fila, m) is None else round(float(getattr(fila, m)), 2)) for m in _MARKUPS}


def _congruente(db, item_id: int) -> dict:
    """The stored markups equal what the one shared recompute computes now (none left from an older price)."""
    antes = _markups(db, item_id)
    rms.recalcular_markups_guardados(db, [item_id])
    db.flush()
    assert _markups(db, item_id) == antes
    db.rollback()
    return antes


@pytest.fixture()
def permisos(monkeypatch):
    monkeypatch.setattr("app.services.permisos_service.PermisosService.tiene_algun_permiso", lambda *a, **k: True)
    monkeypatch.setattr(epp, "resolver_costos_envio_batch", lambda db, ids, **k: {})


def test_precios_set_stores_every_markup_through_the_shared_recompute(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, **_RANCIOS)
    mundo.autoflush = False

    r = ep.setear_precio(
        ep.SetPrecioRequest(item_id=C, precio_lista_ml=CLASICA * 1.2), db=mundo, current_user=active_user
    )

    markups = _congruente(mundo, C)
    assert markups["markup_calculado"] == pytest.approx(_vivo(mundo, C), abs=0.01) == r["markup"]
    assert markups["markup_rebate"] != -99.0 and markups["markup_oferta"] != -99.0


@pytest.mark.parametrize("lista_tipo", ["web", "pvp"])
def test_quick_edit_stores_every_markup_through_the_shared_recompute(mundo, active_user, lista_tipo) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_pvp=CLASICA, **_RANCIOS)
    mundo.autoflush = False

    r = ep.setear_precio_rapido(
        C, precio=CLASICA * 1.2, recalcular_cuotas=True, lista_tipo=lista_tipo, db=mundo, current_user=active_user
    )

    markups = _congruente(mundo, C)
    columna = "markup_pvp" if lista_tipo == "pvp" else "markup_calculado"
    assert markups[columna] == r[columna if lista_tipo == "pvp" else "markup"]
    assert -99.0 not in markups.values()


def test_quick_edit_clear_drops_the_cleared_prices_markups_and_keeps_the_web_price_cleared(mundo, active_user) -> None:
    _pricing(
        mundo,
        C,
        precio_lista_ml=CLASICA,
        precio_pvp=CLASICA,
        precio_web_transferencia=1000.0,
        markup_web_real=5.0,
        **_RANCIOS,
    )
    mundo.autoflush = False

    ep.setear_precio_rapido(C, precio=0, lista_tipo="web", db=mundo, current_user=active_user)

    fila = _fila(mundo, C)
    assert fila.precio_web_transferencia is None  # the Web list clear removes it on purpose: not repriced
    assert (fila.markup_calculado, fila.markup_rebate, fila.markup_oferta, fila.markup_web_real) == (None,) * 4
    assert float(fila.precio_pvp) == CLASICA  # the PVP list price was not touched; its markup is re-derived from it
    assert _congruente(mundo, C)["markup_pvp"] not in (None, -99.0)


def test_bulk_clasica_markup_stores_the_markup_of_the_stored_price(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, **_RANCIOS)
    mundo.autoflush = False

    r = ep.aplicar_markup_masivo(
        ep.AplicarMarkupMasivoRequest(markup_objetivo=30.0, recalcular_cuotas=True, item_ids=[C]),
        db=mundo,
        current_user=active_user,
    )

    markups = _congruente(mundo, C)
    assert markups["markup_calculado"] == r["resultados"][0]["markup_real"]
    assert markups["markup_rebate"] != -99.0


def test_cuotas_recompute_stores_the_pvp_cuota_markups(mundo, active_user) -> None:
    _pricing(mundo, C, precio_pvp=CLASICA, markup_pvp_3_cuotas=-99.0)
    mundo.autoflush = False

    r = ep.recalcular_cuotas_desde_clasica(C, lista_tipo="pvp", db=mundo, current_user=active_user)

    markups = _congruente(mundo, C)
    assert markups["markup_pvp_3_cuotas"] == r["markup_pvp_3_cuotas"] != -99.0


def test_bulk_cuotas_recompute_stores_the_pvp_cuota_markups(mundo, active_user, permisos) -> None:
    from app.api.endpoints.productos_shared import RecalcularCuotasMasivoRequest

    _pricing(mundo, C, precio_pvp=CLASICA, markup_pvp_3_cuotas=-99.0)
    mundo.commit()
    mundo.autoflush = False

    epp.recalcular_cuotas_masivo(
        RecalcularCuotasMasivoRequest(item_ids=[C], lista_tipo="pvp"), db=mundo, current_user=active_user
    )

    markups = _congruente(mundo, C)
    assert float(_fila(mundo, C).precio_pvp_3_cuotas) > 0
    assert markups["markup_pvp_3_cuotas"] not in (None, -99.0)


def test_bulk_pvp_stores_every_pvp_markup_through_the_shared_recompute(mundo, active_user, permisos) -> None:
    from app.api.endpoints.productos_shared import CalculoPVPMasivoRequest

    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_pvp=-99.0, markup_pvp_12_cuotas=-99.0)
    mundo.commit()
    mundo.autoflush = False

    epp.calcular_pvp_masivo(
        CalculoPVPMasivoRequest(item_ids=[C], markup_pvp_clasica=40.0, adicional_cuotas=5.0),
        db=mundo,
        current_user=active_user,
    )

    markups = _congruente(mundo, C)
    assert markups["markup_pvp"] == pytest.approx(40.0, abs=0.5)
    assert markups["markup_pvp_12_cuotas"] not in (None, -99.0)


@pytest.mark.parametrize(("tipo_cuota", "columna"), [("clasica", "markup_pvp"), ("3", "markup_pvp_3_cuotas")])
def test_pvp_cuota_edit_stores_its_markup(mundo, active_user, permisos, tipo_cuota, columna) -> None:
    _pricing(mundo, C, precio_pvp=CLASICA, precio_pvp_3_cuotas=CLASICA, markup_pvp=-99.0, markup_pvp_3_cuotas=-99.0)
    mundo.autoflush = False

    r = ep.setear_precio_cuota(C, tipo_cuota, CLASICA * 1.3, lista_tipo="pvp", db=mundo, current_user=active_user)

    markups = _congruente(mundo, C)
    assert markups[columna] == r[columna] != -99.0


def test_erp_initial_price_gets_its_markups_from_the_shared_recompute(mundo) -> None:
    from app.core.constants import SYSTEM_USERNAME
    from app.models.usuario import Usuario
    from tests.services.test_erp_sync_batch_prefetch import _producto, _run_sync

    mundo.add(Usuario(username=SYSTEM_USERNAME, nombre="Sistema"))
    mundo.commit()
    fila = _producto(S, codigo=f"C{S}", iva=21, precio_publicado=CLASICA, moneda_costo="USD", coslis_price=100)
    _run_sync(mundo, [fila], {}, mundo.query(Usuario).filter_by(username=SYSTEM_USERNAME).one())

    markups = _congruente(mundo, S)
    assert markups["markup_calculado"] == pytest.approx(_vivo(mundo, S), abs=0.01)


def test_lowest_clasica_publication_at_the_same_price_writes_nothing(mundo, monkeypatch) -> None:
    """(b) A publication price equal to the stored one is not a write: no recompute, no web change, no new origin date."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=-99.0)
    mundo.commit()
    antes = _fila(mundo, C).fecha_modificacion

    from decimal import Decimal

    from app.core.config import settings
    from app.models.ml_publications import MlItem, MlItemProductLink, MlItemSalePrice
    from app.models.publicacion_ml import PublicacionML
    from app.services import promo_price_propagation as ppp

    mla = f"MLA{C}"
    mundo.add(PublicacionML(mla=mla, item_id=C, pricelist_id=4))
    mundo.add(
        MlItemProductLink(
            item_id=mla,
            variation_id=0,
            source="sku_auto",
            match_status="linked",
            producto_item_id=C,
            linked_at=datetime(2026, 6, 1, tzinfo=UTC),
        )
    )
    mundo.add(MlItem(item_id=mla, listing_type_id="gold_special", status="active"))
    mundo.add(MlItemSalePrice(item_id=mla, amount=Decimal(str(CLASICA))))
    mundo.flush()
    monkeypatch.setattr(settings, "PROMOS_WRITE_ENABLED", True)
    monkeypatch.setattr(ppp, "fetch_item_promotions", lambda mla, active_only=True: [])
    resultado = ppp.recompute_item(mundo, C)
    mundo.commit()

    assert [(c.column_key, c.status) for c in resultado.columns] == [("precio_lista_ml", "skipped_unchanged")]
    from app.models.producto_precio_origen import ProductoPrecioOrigen

    origen = mundo.query(ProductoPrecioOrigen).filter_by(item_id=C, column_key="precio_lista_ml").one()
    assert (origen.origen, origen.mla) == ("publicacion", mla)  # the origin names the publication, not a promo
    fila = _fila(mundo, C)
    assert (float(fila.markup_calculado), fila.fecha_modificacion) == (-99.0, antes)
    assert _cambios(mundo, C) == []


def test_a_failing_web_recompute_keeps_the_price_and_markups_and_queues_the_worker(
    mundo, active_user, permisos, monkeypatch
) -> None:
    """The web recompute runs in its own savepoint: its failure is rolled back alone and queued, never the write."""
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=-99.0)
    mundo.commit()
    mundo.autoflush = False
    encolado = []

    def falla(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(wt, "recalcular_precios_web", falla)
    monkeypatch.setattr(wt, "invalidar_firma", lambda db: encolado.append(True))

    ep.setear_precio_cuota(C, "clasica", CLASICA * 1.2, lista_tipo="web", db=mundo, current_user=active_user)

    fila = _fila(mundo, C)
    assert float(fila.precio_lista_ml) == CLASICA * 1.2
    assert float(fila.markup_calculado) == pytest.approx(_vivo(mundo, C), abs=0.01)
    assert encolado == [True]


# --- (c) backfill: one-shot, idempotent, dry-run first ------------------------------------------------------------


def test_backfill_dry_run_lists_before_after_and_writes_nothing_then_applies_once(mundo) -> None:
    """A product a promo left drifted (stale Clásica % and web price) and one without cost (kept, never cleared)."""
    from app.services import markups_backfill as mb

    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=-6.44, precio_web_transferencia=40090.0)
    _pricing(mundo, SIN_COSTO_ID, precio_lista_ml=CLASICA, markup_calculado=7.0)
    mundo.commit()

    simulado = mb.backfill(mundo).diferencias

    por_columna = {(d.item_id, d.columna): d for d in simulado}
    assert por_columna[(C, "markup_calculado")].antes == -6.44
    assert por_columna[(C, "markup_calculado")].despues == pytest.approx(_vivo(mundo, C), abs=0.01)
    assert por_columna[(C, "precio_web_transferencia")].antes == 40090.0
    assert all(d.item_id != SIN_COSTO_ID for d in simulado)
    assert float(_fila(mundo, C).markup_calculado) == -6.44  # dry-run: nothing written
    assert float(_fila(mundo, C).precio_web_transferencia) == 40090.0

    aplicado = mb.backfill(mundo, aplicar=True).diferencias

    assert aplicado == simulado
    assert float(_fila(mundo, C).markup_calculado) == pytest.approx(_vivo(mundo, C), abs=0.01)
    assert _markup_web(mundo, C) == pytest.approx(_vivo(mundo, C) + 12.0, abs=0.02)
    assert float(_fila(mundo, SIN_COSTO_ID).markup_calculado) == 7.0
    assert mb.backfill(mundo).diferencias == []  # idempotent: a second run finds nothing


def test_one_product_whose_markups_fail_does_not_sink_the_others(mundo, active_user, permisos, monkeypatch) -> None:
    """Per-product savepoint in the shared recompute: a bulk run keeps the other products and the failing one's price."""
    from app.api.endpoints.productos_shared import CalculoPVPMasivoRequest

    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_pvp=-99.0)
    _pricing(mundo, S, precio_lista_ml=CLASICA, markup_pvp=-99.0)
    mundo.commit()
    mundo.autoflush = False
    real = rms.calcular_markup_rebate

    def rebate(db, producto, *a, **k):
        if producto.item_id == C:
            raise ValueError("dato raro")
        return real(db, producto, *a, **k)

    monkeypatch.setattr(rms, "calcular_markup_rebate", rebate)

    epp.calcular_pvp_masivo(
        CalculoPVPMasivoRequest(item_ids=[C, S], markup_pvp_clasica=40.0, adicional_cuotas=5.0),
        db=mundo,
        current_user=active_user,
    )

    assert float(_fila(mundo, S).markup_pvp) == pytest.approx(40.0, abs=0.5)
    assert float(_fila(mundo, C).precio_pvp) > 0  # its price is kept; its markups are not left as the old figures
    assert _fila(mundo, C).markup_pvp is None


def test_quick_pvp_edit_does_not_reprice_the_web(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_pvp=CLASICA, precio_web_transferencia=1000.0)
    mundo.autoflush = False

    ep.setear_precio_rapido(
        C, precio=CLASICA * 1.2, recalcular_cuotas=False, lista_tipo="pvp", db=mundo, current_user=active_user
    )

    assert float(_fila(mundo, C).precio_web_transferencia) == 1000.0
    assert _cambios(mundo, C) == []


def test_bulk_pvp_failing_mid_product_still_recomputes_the_prices_it_wrote(mundo, active_user, permisos, monkeypatch):
    """A product whose PVP cuota fails after its PVP Clásica was written keeps that price: its markup follows it."""
    from app.api.endpoints.productos_shared import CalculoPVPMasivoRequest
    from app.services import pricing_calculator as pc

    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_pvp=-99.0)
    mundo.commit()
    mundo.autoflush = False
    real = pc.calcular_precio_producto

    def precio(*a, **k):
        if k.get("pricelist_id") == 18:
            raise RuntimeError("cuota rota")
        return real(*a, **k)

    monkeypatch.setattr(pc, "calcular_precio_producto", precio)

    epp.calcular_pvp_masivo(
        CalculoPVPMasivoRequest(item_ids=[C], markup_pvp_clasica=40.0, adicional_cuotas=5.0),
        db=mundo,
        current_user=active_user,
    )

    assert float(_fila(mundo, C).precio_pvp) > 0
    assert _congruente(mundo, C)["markup_pvp"] == pytest.approx(40.0, abs=0.5)


def test_bulk_clasica_markup_answers_the_stored_price(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA)

    r = ep.aplicar_markup_masivo(
        ep.AplicarMarkupMasivoRequest(markup_objetivo=30.0, recalcular_cuotas=False, item_ids=[C]),
        db=mundo,
        current_user=active_user,
    )

    assert r["resultados"][0]["precio_nuevo"] == float(_fila(mundo, C).precio_lista_ml)


def test_backfill_runs_one_transaction_per_product_and_reports_the_failed_one(mundo, monkeypatch) -> None:
    """Review (1): a product whose recompute raises (a lock timeout, bad data) is rolled back alone, logged and
    reported as failed; the run goes on and commits the others."""
    from app.services import markups_backfill as mb

    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=-6.44)
    _pricing(mundo, S, precio_web_transferencia=1.0)  # no Clásica: its web price follows cost + n
    mundo.commit()
    real = mb.recalcular_tras_cambio_de_precio

    def recompute(db, ids, *a, **k):
        if C in ids:
            raise RuntimeError("canceling statement due to lock timeout")
        return real(db, ids, *a, **k)

    monkeypatch.setattr(mb, "recalcular_tras_cambio_de_precio", recompute)

    resultado = mb.backfill(mundo, aplicar=True)

    assert resultado.fallidos == [C]
    assert resultado.ok == [S] and resultado.cambiados == [S]
    assert {d.item_id for d in resultado.diferencias} == {S}
    assert float(_fila(mundo, C).markup_calculado) == -6.44  # rolled back alone
    assert float(_fila(mundo, S).precio_web_transferencia) != 1.0  # committed
    monkeypatch.setattr(mb, "recalcular_tras_cambio_de_precio", real)
    segundo = mb.backfill(mundo, [S])
    assert (segundo.ok, segundo.cambiados, segundo.fallidos, segundo.diferencias) == ([S], [], [], [])


def test_backfill_script_prints_the_summary_even_when_the_run_breaks(monkeypatch, capsys) -> None:
    import sys
    from types import SimpleNamespace

    from app.scripts import backfill_markups_productos as script

    def corre(db, items, *, aplicar, resultado, web=True):
        resultado.ok.extend([C, S])
        resultado.cambiados.append(S)
        resultado.fallidos.append(SIN_COSTO_ID)
        raise RuntimeError("se cortó la conexión")

    monkeypatch.setattr(script, "backfill", corre)
    monkeypatch.setattr(script, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(sys, "argv", ["backfill_markups_productos"])

    with pytest.raises(RuntimeError):
        script.main()

    salida = capsys.readouterr().out
    assert "ok 2, cambiados 1, fallidos 1" in salida
    assert f"cambiados: {S}" in salida and f"fallidos: {SIN_COSTO_ID}" in salida


# --- review (2): the bulk paths load the shared pricing inputs once per batch, not per product ----------------------

TRES = (9311, 9312, 9313)
SUBCATEGORIA = 77


def _tres_de_una_subcategoria(db) -> list:
    for item_id in TRES:
        db.add(
            ProductoERP(
                item_id=item_id,
                codigo=f"C{item_id}",
                descripcion="Producto",
                costo=100,
                moneda_costo="USD",
                iva=21.0,
                envio=0.0,
                activo=True,
                subcategoria_id=SUBCATEGORIA,
            )
        )
        _pricing(db, item_id, precio_lista_ml=CLASICA, precio_pvp=CLASICA, participa_rebate=True)
    return list(TRES)


def _contar(monkeypatch, nombre: str) -> list:
    """Record every call of `pricing_calculator.<nombre>`, wherever the app imported it by name."""
    import sys

    from app.services import pricing_calculator as pc

    real = getattr(pc, nombre)
    llamadas: list = []

    def contador(db, *args, **kwargs):
        llamadas.append(args + tuple(kwargs.values()))
        return real(db, *args, **kwargs)

    for modulo in list(sys.modules.values()):
        if getattr(modulo, "__name__", "").startswith("app.") and getattr(modulo, nombre, None) is real:
            monkeypatch.setattr(modulo, nombre, contador)
    return llamadas


def _una_vez_cada_una(llamadas: list) -> bool:
    return len(llamadas) == len(set(llamadas))


def test_stored_markups_recompute_loads_constants_group_and_commission_once_per_batch(mundo, monkeypatch) -> None:
    ids = _tres_de_una_subcategoria(mundo)
    constantes = _contar(monkeypatch, "obtener_constantes_pricing")
    grupos = _contar(monkeypatch, "obtener_grupo_subcategoria")
    comisiones = _contar(monkeypatch, "obtener_comision_base")

    rms.recalcular_markups_guardados(mundo, ids)

    assert len(constantes) == 1, constantes
    assert grupos == [(SUBCATEGORIA,)], grupos
    assert _una_vez_cada_una(comisiones) and (4, 1) in comisiones and (12, 1) in comisiones, comisiones
    for item_id in ids:  # same figures as before the cache
        assert float(_fila(mundo, item_id).markup_calculado) == _formula_vieja(mundo, CLASICA, 4)


def test_bulk_clasica_markup_loads_constants_group_and_commission_once_per_request(
    mundo, active_user, monkeypatch
) -> None:
    ids = _tres_de_una_subcategoria(mundo)
    mundo.commit()
    mundo.autoflush = False
    constantes = _contar(monkeypatch, "obtener_constantes_pricing")
    grupos = _contar(monkeypatch, "obtener_grupo_subcategoria")
    comisiones = _contar(monkeypatch, "obtener_comision_base")

    r = ep.aplicar_markup_masivo(
        ep.AplicarMarkupMasivoRequest(markup_objetivo=30.0, recalcular_cuotas=True, item_ids=ids),
        db=mundo,
        current_user=active_user,
    )

    assert r["ok"] == 3
    assert len(constantes) == 1, constantes
    assert grupos == [(SUBCATEGORIA,)], grupos
    assert _una_vez_cada_una(comisiones) and (4, 1) in comisiones and (17, 1) in comisiones, comisiones


# --- review (3): the rebate toggle goes through the one shared recompute ---------------------------------------------


def test_rebate_toggle_stores_the_shared_recompute_figures(mundo, active_user) -> None:
    from app.api.endpoints.productos_shared import RebateUpdate

    _pricing(mundo, C, precio_lista_ml=CLASICA, **_RANCIOS)
    mundo.commit()
    mundo.autoflush = False

    epp.actualizar_rebate(
        C, RebateUpdate(participa_rebate=True, porcentaje_rebate=5.0), db=mundo, current_user=active_user
    )

    markups = _congruente(mundo, C)
    vieja = _formula_vieja(mundo, CLASICA / (1 - 5.0 / 100), 4)
    assert (markups["markup_rebate"], markups["markup_calculado"]) == (77.25, 68.39), (markups, vieja)
    assert markups["markup_rebate"] == vieja

    epp.actualizar_rebate(
        C, RebateUpdate(participa_rebate=True, porcentaje_rebate=8.0), db=mundo, current_user=active_user
    )

    markups = _congruente(mundo, C)
    vieja = _formula_vieja(mundo, CLASICA / (1 - 8.0 / 100), 4)
    assert markups["markup_rebate"] == 83.03 == vieja, (markups, vieja)

    epp.actualizar_rebate(
        C, RebateUpdate(participa_rebate=False, porcentaje_rebate=8.0), db=mundo, current_user=active_user
    )

    assert _congruente(mundo, C)["markup_rebate"] is None


# --- review (5): every writer stores the exact figures the formula before the shared recompute gave ----------------
# Fixed inputs: USD 100 at TC 1000 (costo SI 100 000), IVA 21, Clásica commission 12 %, shipping 0, n = 12.
# `_formula_vieja` is the inline computation the writers ran at base 7af63d4fa (e.g. `setear_precio`): commission →
# limpio → markup over cost, as a % rounded to 2 decimals. Each test asserts stored == old formula == literal.

NUEVO = CLASICA * 1.2  # 300 000


def _formula_vieja(db, precio: float, pricelist_id: int, costo_ars: float = 100 * TC) -> float:
    from app.services.pricing_calculator import (
        calcular_comision_ml_total,
        calcular_limpio,
        markup_sobre_costo,
        obtener_comision_base,
        pct,
    )

    comision_base = obtener_comision_base(db, pricelist_id, 1)
    comisiones = calcular_comision_ml_total(precio, comision_base, 21.0, db=db)
    limpio = calcular_limpio(precio, 21.0, 0.0, comisiones["comision_total"], db=db, grupo_id=1)
    return pct(markup_sobre_costo(limpio, costo_ars))


def _exactos(db, item_id: int, *columnas: str) -> dict:
    fila = _fila(db, item_id)
    return {c: (None if getattr(fila, c) is None else round(float(getattr(fila, c)), 2)) for c in columnas}


_WEB = ("precio_web_transferencia", "markup_web_real")


def test_exact_precios_set(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, **_RANCIOS)
    mundo.autoflush = False

    ep.setear_precio(ep.SetPrecioRequest(item_id=C, precio_lista_ml=NUEVO), db=mundo, current_user=active_user)

    obtenido = _exactos(mundo, C, "markup_calculado", *_WEB)
    vieja = _formula_vieja(mundo, NUEVO, 4)
    assert obtenido == {"markup_calculado": 102.07, "precio_web_transferencia": 280660.0, "markup_web_real": 114.07}, (
        obtenido,
        vieja,
    )
    assert obtenido["markup_calculado"] == vieja


@pytest.mark.parametrize(
    ("lista_tipo", "columna", "pricelist_id", "esperado"),
    [("web", "markup_calculado", 4, 102.07), ("pvp", "markup_pvp", 12, 102.07)],
)
def test_exact_quick_edit(mundo, active_user, lista_tipo, columna, pricelist_id, esperado) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_pvp=CLASICA, **_RANCIOS)
    mundo.autoflush = False

    ep.setear_precio_rapido(
        C, precio=NUEVO, recalcular_cuotas=False, lista_tipo=lista_tipo, db=mundo, current_user=active_user
    )

    obtenido = _exactos(mundo, C, columna)[columna]
    vieja = _formula_vieja(mundo, NUEVO, pricelist_id)
    assert obtenido == esperado == vieja, (obtenido, vieja)


@pytest.mark.parametrize(
    ("tipo_cuota", "lista_tipo", "columna", "pricelist_id", "esperado"),
    [("clasica", "web", "markup_calculado", 4, 102.07), ("3", "pvp", "markup_pvp_3_cuotas", 18, 102.07)],
)
def test_exact_cuota_edit(mundo, active_user, permisos, tipo_cuota, lista_tipo, columna, pricelist_id, esperado):
    _pricing(mundo, C, precio_lista_ml=CLASICA, precio_pvp=CLASICA, precio_pvp_3_cuotas=CLASICA, **_RANCIOS)
    mundo.autoflush = False

    ep.setear_precio_cuota(C, tipo_cuota, NUEVO, lista_tipo=lista_tipo, db=mundo, current_user=active_user)

    obtenido = _exactos(mundo, C, columna)[columna]
    vieja = _formula_vieja(mundo, NUEVO, pricelist_id)
    assert obtenido == esperado == vieja, (obtenido, vieja)


def test_exact_cuotas_recompute(mundo, active_user) -> None:
    _pricing(mundo, C, precio_pvp=CLASICA, markup_pvp_3_cuotas=-99.0)
    mundo.autoflush = False

    ep.recalcular_cuotas_desde_clasica(C, lista_tipo="pvp", db=mundo, current_user=active_user)

    obtenido = _exactos(mundo, C, "precio_pvp_3_cuotas", "markup_pvp_3_cuotas", "precio_pvp_12_cuotas")
    vieja = _formula_vieja(mundo, obtenido["precio_pvp_3_cuotas"], 18)
    assert obtenido == {
        "precio_pvp_3_cuotas": 256006.0,
        "markup_pvp_3_cuotas": 72.43,
        "precio_pvp_12_cuotas": 256006.0,
    }, (
        obtenido,
        vieja,
    )
    assert obtenido["markup_pvp_3_cuotas"] == vieja


def test_exact_bulk_clasica_markup(mundo, active_user) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, **_RANCIOS)
    mundo.autoflush = False

    ep.aplicar_markup_masivo(
        ep.AplicarMarkupMasivoRequest(markup_objetivo=30.0, recalcular_cuotas=False, item_ids=[C]),
        db=mundo,
        current_user=active_user,
    )

    obtenido = _exactos(mundo, C, "precio_lista_ml", "markup_calculado", *_WEB)
    vieja = _formula_vieja(mundo, obtenido["precio_lista_ml"], 4)
    esperado = {
        "precio_lista_ml": 192944.0,
        "markup_calculado": 29.96,
        "precio_web_transferencia": 186120.0,
        "markup_web_real": 41.96,
    }
    assert obtenido == esperado, (obtenido, vieja)
    assert obtenido["markup_calculado"] == vieja


def test_exact_bulk_pvp(mundo, active_user, permisos) -> None:
    from app.api.endpoints.productos_shared import CalculoPVPMasivoRequest

    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_pvp=-99.0, markup_pvp_12_cuotas=-99.0)
    mundo.commit()
    mundo.autoflush = False

    epp.calcular_pvp_masivo(
        CalculoPVPMasivoRequest(item_ids=[C], markup_pvp_clasica=40.0, adicional_cuotas=5.0),
        db=mundo,
        current_user=active_user,
    )

    obtenido = _exactos(mundo, C, "precio_pvp", "markup_pvp", "precio_pvp_12_cuotas", "markup_pvp_12_cuotas")
    vieja = (
        _formula_vieja(mundo, obtenido["precio_pvp"], 12),
        _formula_vieja(mundo, obtenido["precio_pvp_12_cuotas"], 21),
    )
    esperado = {
        "precio_pvp": 207886.0,
        "markup_pvp": 40.02,
        "precio_pvp_12_cuotas": 215137.0,
        "markup_pvp_12_cuotas": 44.91,
    }
    assert obtenido == esperado, (obtenido, vieja)
    assert (obtenido["markup_pvp"], obtenido["markup_pvp_12_cuotas"]) == vieja


def test_exact_bulk_cuotas_recompute(mundo, active_user, permisos) -> None:
    from app.api.endpoints.productos_shared import RecalcularCuotasMasivoRequest

    _pricing(mundo, C, precio_pvp=CLASICA, markup_pvp_3_cuotas=-99.0)
    mundo.commit()
    mundo.autoflush = False

    epp.recalcular_cuotas_masivo(
        RecalcularCuotasMasivoRequest(item_ids=[C], lista_tipo="pvp"), db=mundo, current_user=active_user
    )

    obtenido = _exactos(mundo, C, "precio_pvp_3_cuotas", "markup_pvp_3_cuotas")
    vieja = _formula_vieja(mundo, obtenido["precio_pvp_3_cuotas"], 18)
    assert obtenido == {"precio_pvp_3_cuotas": 256006.0, "markup_pvp_3_cuotas": 72.43}, (obtenido, vieja)
    assert obtenido["markup_pvp_3_cuotas"] == vieja


def test_exact_lowest_clasica_publication(mundo, monkeypatch) -> None:
    _pricing(mundo, C, precio_lista_ml=CLASICA, markup_calculado=-99.0)
    mundo.commit()

    _promo_en_clasica(mundo, monkeypatch, C, NUEVO)

    obtenido = _exactos(mundo, C, "precio_lista_ml", "markup_calculado", *_WEB)
    vieja = _formula_vieja(mundo, NUEVO, 4)
    esperado = {
        "precio_lista_ml": NUEVO,
        "markup_calculado": 102.07,
        "precio_web_transferencia": 280660.0,
        "markup_web_real": 114.07,
    }
    assert obtenido == esperado, (obtenido, vieja)
    assert obtenido["markup_calculado"] == vieja


def test_exact_erp_initial_price(mundo) -> None:
    from app.core.constants import SYSTEM_USERNAME
    from app.models.usuario import Usuario
    from tests.services.test_erp_sync_batch_prefetch import _producto, _run_sync

    mundo.add(Usuario(username=SYSTEM_USERNAME, nombre="Sistema"))
    mundo.commit()
    fila = _producto(S, codigo=f"C{S}", iva=21, precio_publicado=CLASICA, moneda_costo="USD", coslis_price=100)
    _run_sync(mundo, [fila], {}, mundo.query(Usuario).filter_by(username=SYSTEM_USERNAME).one())

    obtenido = _exactos(mundo, S, "precio_lista_ml", "markup_calculado")
    vieja = _formula_vieja(mundo, CLASICA, 4)
    assert obtenido == {"precio_lista_ml": CLASICA, "markup_calculado": 68.39}, (obtenido, vieja)
    assert obtenido["markup_calculado"] == vieja


# --- stored markups follow the dollar (owner: "si se recalculaba el dólar se tienen que recalcular las métricas") ----
# The Productos screen computes the rebate and PVP markups live over today's costo SI; the stored ones (which
# Publicaciones ML sorts and filters by) must follow every dollar change, not only a price write.

ARS = 9304
TC_NUEVO = 1100.0
_PRECIOS_GUARDADOS = ("precio_lista_ml", "precio_pvp", "precio_pvp_3_cuotas")
_STALE = {"markup_rebate": -99.0, "markup_pvp": -99.0, "markup_pvp_3_cuotas": -99.0}


def _con_precios(db, item_id: int, **valores) -> None:
    _pricing(
        db,
        item_id,
        precio_lista_ml=CLASICA,
        precio_pvp=CLASICA,
        precio_pvp_3_cuotas=CLASICA,
        participa_rebate=True,
        **{**_STALE, **valores},
    )


def _producto_ars(db) -> None:
    db.add(
        ProductoERP(
            item_id=ARS,
            codigo=f"C{ARS}",
            descripcion="Producto",
            costo=100_000,
            moneda_costo="ARS",
            iva=21.0,
            envio=0.0,
            activo=True,
        )
    )
    db.flush()


def _sube_el_dolar(db, venta: float = TC_NUEVO) -> None:
    db.query(TipoCambio).filter_by(moneda="USD").update({"venta": venta})
    db.commit()


def _esperado(db, costo_ars: float) -> dict:
    """The live figures of a product with Clásica = PVP = PVP 3 cuotas = CLASICA over `costo_ars` (rebate 3.8 %)."""
    rebate = _formula_vieja(db, CLASICA / (1 - 3.8 / 100), 4, costo_ars)
    return {
        "markup_rebate": rebate,
        "markup_pvp": _formula_vieja(db, CLASICA, 12, costo_ars),
        "markup_pvp_3_cuotas": _formula_vieja(db, CLASICA, 18, costo_ars),
    }


def test_dollar_change_recomputes_the_stored_markups_of_usd_products(mundo) -> None:
    _con_precios(mundo, C)
    mundo.commit()
    _sube_el_dolar(mundo)

    assert wt.recalcular_si_cambio_global(mundo) is not None

    obtenido = _exactos(mundo, C, *_STALE)
    esperado = _esperado(mundo, 100 * TC_NUEVO)
    assert obtenido == pytest.approx(esperado, abs=0.01), (obtenido, esperado)
    assert obtenido["markup_rebate"] != _esperado(mundo, 100 * TC)["markup_rebate"]  # today's dollar, not the old one
    assert _exactos(mundo, C, *_PRECIOS_GUARDADOS) == dict.fromkeys(_PRECIOS_GUARDADOS, CLASICA)  # no price written
    assert _congruente(mundo, C)["markup_rebate"] is not None


def test_dollar_pass_follows_the_cost_the_markups_use_not_the_erp_currency(mundo, monkeypatch) -> None:
    """The markups use the cost `lote` resolves (a costo SI row or a combo's components can be in USD while the ERP
    list cost is in ARS): the pass takes every priced product, so such a cost follows the dollar too."""
    from types import SimpleNamespace

    from app.services.costo_si import lote

    mundo.query(ProductoERP).filter_by(item_id=S).update({"moneda_costo": "ARS"})
    _con_precios(mundo, S, participa_web_transferencia=False)
    mundo.commit()
    real = lote.actuales

    def actuales(db, ids, tipo_cambio=None):
        costos = real(db, ids, tipo_cambio=tipo_cambio)
        if S in costos and tipo_cambio:  # costo SI in USD 100 for an ERP list cost in ARS
            costos[S] = SimpleNamespace(costo=100.0, moneda="USD", costo_ars=100.0 * tipo_cambio)
        return costos

    monkeypatch.setattr(lote, "actuales", actuales)
    _sube_el_dolar(mundo)

    wt.recalcular_si_cambio_global(mundo)

    obtenido = _exactos(mundo, S, *_STALE)
    assert obtenido == pytest.approx(_esperado(mundo, 100 * TC_NUEVO), abs=0.01), obtenido


def test_dollar_pass_keeps_ars_figures_and_skips_an_unchanged_signature(mundo) -> None:
    _producto_ars(mundo)
    _con_precios(mundo, ARS, participa_web_transferencia=False)
    _con_precios(mundo, C)
    mundo.commit()
    _sube_el_dolar(mundo)

    wt.recalcular_si_cambio_global(mundo)

    obtenido = _exactos(mundo, ARS, *_STALE)  # an ARS cost does not move with the dollar: its live figures
    assert obtenido == pytest.approx(_esperado(mundo, 100_000), abs=0.01), obtenido
    _fila(mundo, C).markup_rebate = -99.0
    mundo.commit()
    assert wt.recalcular_si_cambio_global(mundo) is None  # same inputs: nothing runs
    assert _exactos(mundo, C, "markup_rebate") == {"markup_rebate": -99.0}


def test_sync_markup_recompute_also_refreshes_stale_rebate_and_pvp_markups(mundo) -> None:
    """sync_completo (every 10 min) and /sync/recalcular-markups rewrite every stored markup, not only Clásica's."""
    _con_precios(mundo, C, markup_calculado=-99.0)
    mundo.commit()

    resultado = rms.recalcular_markups(mundo)

    assert resultado == {"status": "success", "actualizados": 1, "errores": 0}
    obtenido = _exactos(mundo, C, *_STALE)
    assert obtenido == pytest.approx(_esperado(mundo, 100 * TC), abs=0.01), obtenido
    assert _exactos(mundo, C, "markup_calculado") == {"markup_calculado": _formula_vieja(mundo, CLASICA, 4)}
    assert _exactos(mundo, C, *_PRECIOS_GUARDADOS) == dict.fromkeys(_PRECIOS_GUARDADOS, CLASICA)


def test_backfill_without_web_fixes_the_markups_and_keeps_the_web_price(mundo) -> None:
    """--sin-web: the web price is never moved; its markup is recomputed over the stored web price and today's cost."""
    from app.services import markups_backfill as mb

    _con_precios(mundo, C, precio_web_transferencia=40090.0, markup_web_real=-99.0)
    mundo.commit()

    resultado = mb.backfill(mundo, aplicar=True, web=False)

    assert resultado.fallidos == [] and resultado.cambiados == [C]
    fila = _fila(mundo, C)
    assert float(fila.precio_web_transferencia) == 40090.0
    assert _cambios(mundo, C) == []
    assert float(fila.markup_web_real) == pytest.approx(_markup_web(mundo, C), abs=0.01)
    assert _exactos(mundo, C, *_STALE) == pytest.approx(_esperado(mundo, 100 * TC), abs=0.01)


def test_backfill_script_sin_web_passes_web_false(monkeypatch, capsys) -> None:
    import sys
    from types import SimpleNamespace

    from app.scripts import backfill_markups_productos as script

    llamadas: list = []

    def corre(db, items, *, aplicar, resultado, web=True):
        llamadas.append(web)

    monkeypatch.setattr(script, "backfill", corre)
    monkeypatch.setattr(script, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    for argv, esperado in ((["x", "--sin-web"], False), (["x"], True)):
        monkeypatch.setattr(sys, "argv", argv)
        assert script.main() == 0
        assert llamadas[-1] is esperado


def test_shared_recompute_reads_publications_and_offers_once_per_batch(mundo) -> None:
    """The 10-minute sync runs the shared recompute over every product: the offer markup reads the publications and
    the current offers once per batch, not once per product, and gives the same figure as the one-product read."""
    from datetime import timedelta

    from sqlalchemy import event

    from app.models.oferta_ml import OfertaML
    from app.models.publicacion_ml import PublicacionML
    from app.services import pricing_calculator as pc

    hoy = date.today()
    for item_id in (C, S):
        _pricing(mundo, item_id, precio_lista_ml=CLASICA, markup_oferta=-99.0)
        mundo.add(PublicacionML(mla=f"MLA{item_id}9", item_id=item_id, pricelist_id=4))
    mundo.flush()
    mundo.add(
        OfertaML(
            mla=f"MLA{C}9",
            fecha_desde=hoy - timedelta(days=5),
            fecha_hasta=hoy + timedelta(days=5),
            pvp_seller=240_000.0,
        )
    )
    mundo.add(
        OfertaML(
            mla=f"MLA{C}9",
            fecha_desde=hoy - timedelta(days=1),
            fecha_hasta=hoy + timedelta(days=5),
            pvp_seller=230_000.0,
        )
    )  # the latest started offer wins
    mundo.add(
        OfertaML(
            mla=f"MLA{S}9", fecha_desde=hoy - timedelta(days=9), fecha_hasta=hoy - timedelta(days=1), pvp_seller=1.0
        )
    )  # expired: no offer markup
    mundo.commit()
    uno_a_uno = {i: pc.calcular_markup_oferta(mundo, mundo.get(ProductoERP, i), TC) for i in (C, S)}

    sentencias: list[str] = []

    def contar(conn, cursor, statement, *args) -> None:
        sentencias.append(statement)

    event.listen(mundo.get_bind(), "before_cursor_execute", contar)
    try:
        rms.recalcular_markups_guardados(mundo, [C, S])
    finally:
        event.remove(mundo.get_bind(), "before_cursor_execute", contar)

    assert sum("FROM publicaciones_ml" in s for s in sentencias) == 1
    assert sum("FROM ofertas_ml" in s for s in sentencias) == 1
    assert uno_a_uno[C] is not None and uno_a_uno[S] is None
    assert _fila(mundo, C).markup_oferta == pytest.approx(uno_a_uno[C])
    assert _fila(mundo, S).markup_oferta is None


def test_sync_without_the_clasica_commission_keeps_the_stored_rebate_and_offer(mundo) -> None:
    """The 10-minute sync runs over every product: a missing commission keeps every ML markup as stored (Clásica,
    rebate and offer alike), never wiping them across the catalog."""
    _con_precios(mundo, C, markup_calculado=11.0, markup_rebate=7.0, markup_oferta=3.0)
    mundo.query(ComisionBase).delete()
    mundo.commit()

    rms.recalcular_markups(mundo)

    assert _exactos(mundo, C, "markup_calculado", "markup_rebate", "markup_oferta") == {
        "markup_calculado": 11.0,
        "markup_rebate": 7.0,
        "markup_oferta": 3.0,
    }
