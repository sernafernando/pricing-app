"""Sell out of a product TODAY, for the Productos screens (sell-in-sell-out T9; costo SI T5 PR B).

`resolver_sell_in_out_batch` reads, for a page of products, the campaigns that would credit the next sale, and
`markups(...)` turns each product's already-computed `limpio` values into the markups with sell out over costo SI
(D1). No sell in any more: costo SI replaced the FIFO lots and the per-sale cost bonuses, which these tests still
load to prove they give nothing. Postgres only, like the allocators it reads after (`sell_in._world`,
`sell_out._world`).
"""

from __future__ import annotations

from datetime import date
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import sessionmaker

from app.models.commercial_transaction import CommercialTransaction
from app.models.item_cost_list_history import ItemCostListHistory
from app.models.item_transaction import ItemTransaction
from app.models.producto import ProductoERP
from app.models.sell_in import SellInBonoItem
from app.models.tactical import TacticalCobranza
from app.services.productos_sell_in_out import resolver_sell_in_out_batch
from app.services.sell_out import alcance, asignacion
from tests.services.sell._schema import throwaway_schema
from tests.services.sell_in import _bono_world as bw
from tests.services.sell_in import _world as si
from tests.services.sell_out import _world as so

pytestmark = pytest.mark.postgres

D = date
HOY = D(2026, 11, 10)
ROUTER = 2964  # TP-LINK Routers, iva 21, cost 50000 ARS
SWITCH = 2270  # TP-LINK Switches, iva 10.5, no sell in nor sell out anywhere

# CommercialTransaction / ItemTransaction / ItemCostListHistory: the costo SI start (`fuentes.inicio_de`) the c/SO
# credit's override filter shares with the engine.
TABLES = list(
    dict.fromkeys(
        [
            *si.TABLES,
            SellInBonoItem.__table__,
            TacticalCobranza.__table__,
            *so.TABLES,
            CommercialTransaction.__table__,
            ItemTransaction.__table__,
            ItemCostListHistory.__table__,
        ]
    )
)
STUBS = [
    *si.STUBS,
    so.STUBS[-1],
    # what the costo SI start reads (`fuentes.inicio_de`), the filter the c/SO credit shares with the engine
    "CREATE TABLE IF NOT EXISTS pedido_compra_facturas (id BIGSERIAL PRIMARY KEY, pedido_id BIGINT NOT NULL, "
    "ct_transaction_id BIGINT NOT NULL, fecha_factura DATE)",
    "CREATE TABLE IF NOT EXISTS v_facturas_compra_vigentes (ct_transaction BIGINT PRIMARY KEY, clasificacion TEXT, "
    "ct_docnumber TEXT)",
]  # usuarios / proveedores / pedidos_compra + offsets_ganancia
# statements of a page's batch with a USD campaign (TestNoData); +1 the costo SI overrides read; +1 the page's bill of
# materials (a pack shows its components' sell out, owner 2026-12-02 "d.")
BUDGET = 7


def _install(engine: Engine) -> None:
    si.install(engine)
    with engine.begin() as conn:
        for item_id, (marca, categoria, sub, iva) in so.PRODUCTOS.items():
            conn.execute(
                text(
                    "UPDATE productos_erp SET marca = :m, categoria = :c, subcategoria_id = :s, iva = :iva, "
                    "costo = 50000, moneda_costo = 'ARS' WHERE item_id = :i"
                ),
                {"i": item_id, "m": marca, "c": categoria, "s": sub, "iva": iva},
            )


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("productos_sio", TABLES, STUBS, after=_install) as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    si.clean(engine)
    so.clean(engine)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM costo_si_overrides"))
        conn.execute(text("DELETE FROM sell_in_bonos_marca"))  # items and consumptions cascade
        conn.execute(text("DELETE FROM tactical_cobranzas"))
        conn.execute(text("DELETE FROM tacticals"))


def _recompute_sell_out(engine: Engine, *ids: int) -> None:
    with sessionmaker(bind=engine)() as db:
        asignacion.recalcular(db, ids)
        db.commit()


def _payload(engine: Engine, item_id: int = ROUTER, limpio: Optional[float] = 60000.0, **kwargs):
    """The product's `sell_in_out` after recording the clásica (60000 ARS) and the best offer."""
    with sessionmaker(bind=engine)() as db:
        producto = db.get(ProductoERP, item_id)
        batch = resolver_sell_in_out_batch(db, [item_id], HOY)
        acc = batch.markups(producto, precio_lista_ml=kwargs.get("precio_lista_ml"), tipo_cambio=kwargs.get("tc"))
        if limpio is not None:
            acc.record("clasica", limpio)
            acc.record("mejor_oferta", limpio, percent=False)
        return acc.payload()


def _bono_costo(engine, porcentaje: str = "3.00", **kw) -> int:
    """A % of cost bonus (T25) over TP-LINK, current on `HOY`."""
    kw.setdefault("desde", D(2026, 11, 1))
    kw.setdefault("hasta", D(2026, 11, 30))
    return bw.bono_costo(engine, porcentaje, **kw)


def _consumido(engine, bono_id: int, unidades: int, descuento: str) -> None:
    """What the allocator already gave a sale from the bonus (`sell_in_bono_consumos`)."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sell_in_bono_consumos (bono_id, canal, venta_ref, item_id, fecha_venta, unidades, "
                "descuento_ars) VALUES (:b, 'fuera', :r, :i, :f, :u, :d)"
            ),
            {"b": bono_id, "r": 900_000 + bono_id, "i": ROUTER, "f": D(2026, 11, 5), "u": unidades, "d": descuento},
        )


def _bono_usd(engine) -> int:
    """A tactical's USD 10 per unit cost bonus over TP-LINK at a fixed rate, current on `HOY`."""
    with engine.begin() as conn:
        tactical = conn.execute(
            text(
                "INSERT INTO tacticals (tipo, nombre, marca, fecha_desde, fecha_hasta, moneda, tc_modo, tipo_cambio, "
                "usuario_id) VALUES ('sell_in', 'Synthetic', 'TP-LINK', :d, :h, 'USD', 'fijo', 1000, 7) RETURNING id"
            ),
            {"d": D(2026, 11, 1), "h": D(2026, 11, 30)},
        ).scalar()
        return conn.execute(
            text(
                "INSERT INTO sell_in_bonos_marca (base, alcance, marca, tipo, monto_unit, moneda, fecha_desde, "
                "fecha_hasta, usuario_id, tactical_id, tactical_linea) VALUES ('costo_venta', 'marca', 'TP-LINK', "
                "'por_unidad', 10, 'USD', :d, :h, 7, :t, 1) RETURNING id"
            ),
            {"d": D(2026, 11, 1), "h": D(2026, 11, 30), "t": tactical},
        ).scalar()


_FUENTES_SELL_IN = {
    "fifo_lot": lambda engine: si.compra(engine, [(ROUTER, 2, "200.00")], D(2026, 10, 1)),
    "usd_fifo_lot": lambda engine: si.compra(
        engine, [(ROUTER, 2, "10.00")], D(2026, 10, 1), moneda="USD", tipo_cambio="1000"
    ),
    "percentage_cost_bonus": lambda engine: _bono_costo(engine),
    "per_unit_cost_bonus": lambda engine: _bono_costo(engine, monto_unit="2000.00"),
    "usd_tactical_cost_bonus": _bono_usd,
}


class TestNoSellIn:
    """costo SI replaced the FIFO lots and the per-sale cost bonuses (owner L24: no per-sale loyalty ever): the
    payload has no sell in part any more, only the sell out ("c/ SO") and its markups over costo SI (D1)."""

    @pytest.mark.parametrize("fuente", sorted(_FUENTES_SELL_IN))
    def test_a_lot_or_a_cost_bonus_alone_gives_no_payload(self, engine, fuente):
        _FUENTES_SELL_IN[fuente](engine)

        assert _payload(engine) is None

    @pytest.mark.parametrize("fuente", sorted(_FUENTES_SELL_IN))
    def test_with_sell_out_the_payload_has_no_sell_in_part_and_the_markup_is_unchanged(self, engine, fuente):
        _FUENTES_SELL_IN[fuente](engine)
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], monto_unit="500.00")

        payload = _payload(engine)

        assert payload.model_dump() == {
            "sell_out": {"monto_unit": 500.0, "campana_ids": [cid], "topes": []},
            "markups_sell_in": {},  # D1: never filled
            "markups_sell_in_out": {
                "clasica": round((60000 + 500 - 50000) / 50000 * 100, 2),
                "mejor_oferta": (60000 + 500 - 50000) / 50000,
            },
        }

    def test_the_batch_holds_no_lot_nor_cost_bonus(self, engine):
        si.compra(engine, [(ROUTER, 2, "200.00")], D(2026, 10, 1))
        _bono_costo(engine)
        with sessionmaker(bind=engine)() as db:
            batch = resolver_sell_in_out_batch(db, [ROUTER, SWITCH], HOY)

        assert not hasattr(batch, "sell_in")
        assert not hasattr(batch, "bonos_costo")

    def test_campaigns_are_read_the_same_with_lots_and_cost_bonuses_on_the_page(self, engine):
        si.compra(engine, [(ROUTER, 2, "200.00")], D(2026, 10, 1))
        gid = so.grupo(engine, [{"marca": "TP-LINK"}])
        campanas = [so.campana(engine, [gid], monto_unit="10.00"), so.campana(engine, [gid], monto_unit="20.00")]
        _bono_costo(engine)
        ids = [ROUTER, SWITCH, 950]
        with sessionmaker(bind=engine)() as db:
            solo = alcance.campanas_por_item(db, {(i, HOY) for i in ids})
            batch = resolver_sell_in_out_batch(db, ids, HOY)
            switch = batch.markups(db.get(ProductoERP, SWITCH)).payload()
            router = batch.markups(db.get(ProductoERP, ROUTER)).payload()

        assert solo == {ROUTER: set(campanas), SWITCH: set(campanas)}
        assert {i: [x.campana.id for x in xs] for i, xs in batch.campanas.items()} == {
            i: sorted(cs) for i, cs in solo.items()
        }
        assert (switch.sell_out.campana_ids, switch.sell_out.monto_unit) == (campanas, 30.0)
        assert (router.sell_out.campana_ids, router.sell_out.monto_unit) == (campanas, 30.0)

    def _statements(self, engine) -> int:
        statements = []
        with sessionmaker(bind=engine)() as db:
            conn = db.connection()
            event.listen(conn, "before_cursor_execute", lambda *a: statements.append(a[2]))
            resolver_sell_in_out_batch(db, [ROUTER, SWITCH, 950], HOY)
        return len(statements)

    def test_lots_and_cost_bonuses_cost_no_query(self, engine):
        nada = self._statements(engine)
        si.compra(engine, [(ROUTER, 2, "200.00")], D(2026, 10, 1))
        _bono_costo(engine)
        _bono_costo(engine, alcance="modelos", modelos=(SWITCH,))

        assert self._statements(engine) == nada


class TestSellOut:
    def test_percentage_campaign_on_the_product_cost(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], tipo="porcentaje", monto_unit=None, porcentaje="2", base_porcentaje="costo")

        payload = _payload(engine)

        assert "sell_in" not in payload.model_dump()
        assert payload.sell_out.monto_unit == 1000.0  # 2% of 50000
        assert payload.sell_out.campana_ids == [cid]
        assert payload.markups_sell_in == {}
        assert payload.markups_sell_in_out["clasica"] == round((61000 / 50000 - 1) * 100, 2)

    def test_sell_out_adds_to_profit_and_a_fifo_lot_never_comes_off_the_cost(self, engine):
        # D1 (owner L12): "el costo siso no existe, es costo SI y SO va en la venta, como ganancia adicional".
        si.compra(engine, [(ROUTER, 2, "2000.00")], D(2026, 10, 1))  # a FIFO lot of 1000 per unit
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid], monto_unit="500.00")

        payload = _payload(engine)

        assert payload.markups_sell_in == {}  # no "c/ sell in" figure on top of costo SI
        assert payload.markups_sell_in_out["clasica"] == round((60000 + 500 - 50000) / 50000 * 100, 2)
        assert payload.markups_sell_in_out["mejor_oferta"] == (60000 + 500 - 50000) / 50000


class TestCostoSi:
    """sell-in-costo-si S13 / D1: the cost of every sell in / sell out markup is costo SI (`lote.actuales`), whatever
    cost the caller's product carries: Productos, Tienda, the Publicaciones panel and the promos price on the same."""

    @staticmethod
    def _costo_si(engine, item_id: int, promedio: str, moneda: str = "ARS") -> None:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO costo_si_pasos (item_id, orden, tipo, fecha, cantidad, stock_antes, stock_base, "
                    "stock_despues, promedio_usd, moneda) VALUES (:i, 0, 'inicio', '2026-01-01', 0, 0, 0, 0, :p, :m)"
                ),
                {"i": item_id, "p": promedio, "m": moneda},
            )

    @pytest.fixture(autouse=True)
    def _clean_costo_si(self, engine):
        yield
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM costo_si_pasos"))

    def test_the_sell_out_markup_is_over_costo_si_not_the_list_cost(self, engine):
        self._costo_si(engine, ROUTER, "40000")
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid], monto_unit="500.00")

        payload = _payload(engine)  # the product still carries its list cost 50000

        assert payload.markups_sell_in_out["clasica"] == round((60000 + 500 - 40000) / 40000 * 100, 2)

    def test_a_cost_based_sell_out_is_a_percentage_of_costo_si(self, engine):
        # Q7 (orchestrator): base='costo' = % of costo SI (L4.7, one cost everywhere).
        self._costo_si(engine, ROUTER, "40000")
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid], tipo="porcentaje", monto_unit=None, porcentaje="2", base_porcentaje="costo")

        payload = _payload(engine)

        assert payload.sell_out.monto_unit == 800.0  # 2% of 40000, not of the list 50000
        assert payload.markups_sell_in_out["clasica"] == round((60000 + 800 - 40000) / 40000 * 100, 2)

    def test_a_usd_costo_si_is_priced_at_the_latest_usd_rate(self, engine):
        self._costo_si(engine, ROUTER, "40", moneda="USD")
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO tipo_cambio (fecha, moneda, compra, venta) VALUES ('2026-01-02', 'USD', 1, 1000)")
            )
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid], monto_unit="500.00")
        try:
            payload = _payload(engine)
        finally:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM tipo_cambio"))

        assert payload.markups_sell_in_out["clasica"] == round((60000 + 500 - 40000) / 40000 * 100, 2)

    def test_usd_per_unit_campaign_with_vat_converts_at_its_rate(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(
            engine, [gid], moneda="USD", monto_unit="1.21", monto_incluye_iva=True, tc_modo="fijo", tipo_cambio="1000"
        )

        assert _payload(engine).sell_out.monto_unit == 1000.0  # 1.21 / 1.21 = 1 USD at 1000

    def test_a_non_stackable_campaign_takes_precedence_by_id(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        primera = so.campana(engine, [gid], monto_unit="10.00", acumulable=False)
        so.campana(engine, [gid], monto_unit="20.00")

        sell_out = _payload(engine).sell_out

        assert sell_out.campana_ids == [primera]
        assert sell_out.monto_unit == 10.0

    def test_stackable_campaigns_add_up(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        ids = [so.campana(engine, [gid], monto_unit="10.00"), so.campana(engine, [gid], monto_unit="20.00")]

        sell_out = _payload(engine).sell_out

        assert sell_out.campana_ids == ids
        assert sell_out.monto_unit == 30.0

    def test_a_campaign_whose_cap_is_used_up_counts_zero(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        topada = so.campana(engine, [gid], monto_unit="10.00", acumulable=False, tope_unidades=1)
        siguiente = so.campana(engine, [gid], monto_unit="20.00")
        si.venta(engine, "fuera", ROUTER, 1, D(2026, 11, 5))
        _recompute_sell_out(engine, topada, siguiente)

        sell_out = _payload(engine).sell_out

        assert sell_out.campana_ids == [siguiente]
        assert sell_out.monto_unit == 20.0

    def test_money_cap_left_limits_the_unit_credit(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], monto_unit="10.00", tope_monto="25.00")
        si.venta(engine, "fuera", ROUTER, 2, D(2026, 11, 5))
        _recompute_sell_out(engine, cid)

        assert _payload(engine).sell_out.monto_unit == 5.0

    def test_a_unit_cap_shows_the_units_sold_and_the_cap(self, engine):
        # Owner (2026-12-02, "c. mostrar las unidades vendidas y las que totalizan el so, o la cantidad que quedan
        # con s.o."): a capped campaign carries what it sold against its cap; an uncapped one carries nothing.
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        topada = so.campana(engine, [gid], monto_unit="10.00", tope_unidades=62)
        libre = so.campana(engine, [gid], monto_unit="20.00")
        si.venta(engine, "fuera", ROUTER, 60, D(2026, 11, 5))
        _recompute_sell_out(engine, topada, libre)

        topes = _payload(engine).sell_out.topes

        assert [t.model_dump() for t in topes] == [
            {
                "campana_id": topada,
                "tope_unidades": 62,
                "vendidas": 60,
                "tope_monto": None,
                "monto_restante": None,
                "moneda": "ARS",
            }
        ]

    def test_a_money_cap_shows_what_is_left_of_it(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], monto_unit="10.00", tope_monto="25.00")
        si.venta(engine, "fuera", ROUTER, 2, D(2026, 11, 5))
        _recompute_sell_out(engine, cid)

        (tope,) = _payload(engine).sell_out.topes

        assert (tope.tope_monto, tope.monto_restante, tope.vendidas) == (25.0, 5.0, 2)

    def test_a_product_with_its_own_amount_shows_it_and_the_others_the_campaign_one(self, engine):
        # T22b S25: a grouped campaign, the router with its own amount, the switch with the campaign's.
        gid = so.grupo(engine, [{"marca": "TP-LINK"}])
        cid = so.campana(engine, [gid], monto_unit="10.00")
        so.monto_item(engine, cid, ROUTER, "35.00")

        assert _payload(engine).sell_out.monto_unit == 35.0
        assert _payload(engine, SWITCH).sell_out.monto_unit == 10.0

    def test_campaign_outside_today_or_voided_does_not_apply(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid], D(2026, 10, 1), D(2026, 10, 31))
        so.campana(engine, [gid], estado="anulada")

        assert _payload(engine) is None

    def test_missing_rate_leaves_the_credit_unknown_not_guessed(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], moneda="USD", monto_unit="1.00", tc_modo="al_cobro")

        payload = _payload(engine)

        assert payload.sell_out.campana_ids == [cid]
        assert payload.sell_out.monto_unit is None
        assert payload.markups_sell_in_out == {}


class TestNoData:
    def test_no_sell_in_nor_sell_out_is_null(self, engine):
        si.compra(engine, [(ROUTER, 2, "200.00")], D(2026, 10, 1))  # another product's lot
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid])

        assert _payload(engine, SWITCH) is None

    def test_batch_reads_a_bounded_number_of_queries(self, engine):
        si.compra(engine, [(ROUTER, 2, "200.00")], D(2026, 10, 1))
        gid = so.grupo(engine, [{"marca": "TP-LINK"}])
        cid = so.campana(engine, [gid], moneda="USD", monto_unit="1.00", tc_modo="dia_venta")
        so.monto_item(engine, cid, ROUTER, "2.00")
        so.tipo_cambio(engine, D(2026, 11, 9), 1000)
        statements = []
        with sessionmaker(bind=engine)() as db:
            conn = db.connection()
            event.listen(conn, "before_cursor_execute", lambda *a: statements.append(a[2]))
            resolver_sell_in_out_batch(db, [ROUTER, SWITCH, 950], HOY)

        # Sell out (campaigns, their consumptions, their rows, today's BNA for the USD one) and the products' costo
        # SI (`lote.actuales`): no FIFO, cost-mode or cost-bonus read any more (costo SI T5 PR B).
        assert len(statements) <= BUDGET


class TestPendienteDeAprobacion:
    """Tacticals approval S2/S6: a load waiting for approval (`estado = 'pendiente'`) applies to no markup. A cost
    bonus never reaches the payload any more (its sell in is inside costo SI), so only the campaign is checked."""

    def test_a_pending_campaign_is_no_sell_out(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid], monto_unit="500.00", estado="pendiente")

        assert _payload(engine) is None  # active, it is its sell out (`TestSellOut`)


def _override(engine, item_id: int, desde: date, tipos=(), campanas=(), anulado: bool = False) -> None:
    """A costo SI override of `item_id` from `desde` that excludes the given sell out kinds / campaigns."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO costo_si_overrides (item_id, fecha_desde, costo, moneda, se_actualiza, "
                "sell_in_alcances_excluidos, sell_in_bonos_excluidos, sell_in_compras_excluidas, "
                "sell_out_tipos_excluidos, sell_out_campanas_excluidas, motivo, anulado_at, anulado_motivo) "
                "VALUES (:i, :d, 100, 'ARS', true, '{}', '{}', '{}', :t, :c, 'test', "
                + ("now(), 'quitado'" if anulado else "NULL, NULL")
                + ")"
            ),
            {"i": item_id, "d": desde, "t": list(tipos), "c": list(campanas)},
        )


class TestOverrideExclusions:
    """costo-si-override S4 (owner L73: "si pongo que un sell out no aplique no aplique"): a campaign the product's
    costo SI override excludes today is no credit of its next sale, like it is no consumption of its sales."""

    def test_a_campaign_excluded_by_tipo_today_gives_no_sell_out(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        so.campana(engine, [gid], monto_unit="500.00")
        _override(engine, ROUTER, D(2026, 11, 1), tipos=["por_unidad"])

        assert _payload(engine) is None

    def test_only_the_excluded_campaign_is_dropped(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        excluida = so.campana(engine, [gid], monto_unit="500.00")
        sigue = so.campana(engine, [gid], monto_unit="300.00")
        _override(engine, ROUTER, D(2026, 11, 1), campanas=[excluida])

        payload = _payload(engine)

        assert payload.sell_out.campana_ids == [sigue]
        assert payload.sell_out.monto_unit == 300.0

    def test_an_override_from_tomorrow_or_removed_excludes_nothing_today(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], monto_unit="500.00")
        _override(engine, ROUTER, HOY.replace(day=HOY.day + 1), tipos=["por_unidad"])
        _override(engine, ROUTER, D(2026, 11, 1), campanas=[cid], anulado=True)

        payload = _payload(engine)

        assert payload.sell_out.campana_ids == [cid]
        assert payload.sell_out.monto_unit == 500.0


class TestMontoTotalEstimate:
    """Owner (2026-12-02, "e. si está vigente se tiene que mostrar el s.o. en cada producto, solo se oculta cuando ya
    se alcanzó el tope"): an active `monto_total` campaign shows a per-unit estimate, each product's part by the
    campaign's own split rule (`reparto`), over its units sold plus the next one. A `monto_total` campaign never has
    a cap (`ck_sell_out_campanas_monto_segun_tipo`), so it shows for as long as it is active. All ARS, without VAT."""

    def test_a_manual_share_spreads_over_the_units_sold_and_the_next_one(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.monto_total(engine, [gid], "1000.00")
        so.reparto(engine, cid, ROUTER, monto="600.00")
        si.venta(engine, "fuera", ROUTER, 2, D(2026, 11, 5))
        _recompute_sell_out(engine, cid)

        sell_out = _payload(engine).sell_out

        assert (sell_out.monto_unit, sell_out.campana_ids) == (200.0, [cid])

    def test_a_product_without_a_share_gets_nothing(self, engine):
        gid = so.grupo(engine, [{"marca": "TP-LINK"}])
        cid = so.monto_total(engine, [gid], "1000.00")
        so.reparto(engine, cid, ROUTER, monto="600.00")

        assert _payload(engine, SWITCH) is None

    def test_split_by_units_is_the_total_over_every_unit_sold_and_the_next_one(self, engine):
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.monto_total(engine, [gid], "1000.00", reparto_criterio="unidades")
        si.venta(engine, "fuera", ROUTER, 4, D(2026, 11, 5))
        _recompute_sell_out(engine, cid)

        assert _payload(engine).sell_out.monto_unit == 200.0

    def test_equal_parts_count_the_product_among_the_ones_that_sold(self, engine):
        gid = so.grupo(engine, [{"marca": "TP-LINK"}])
        cid = so.monto_total(engine, [gid], "900.00", reparto_criterio="iguales")
        si.venta(engine, "fuera", SWITCH, 3, D(2026, 11, 5))
        _recompute_sell_out(engine, cid)

        assert _payload(engine).sell_out.monto_unit == 450.0


PACK = 999999101  # a pack: 5 routers, or 1 router and 2 switches (`_pack`)


def _pack(engine: Engine, partes) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO productos_erp (item_id, codigo, descripcion, marca, categoria, iva, costo, moneda_costo) "
                "VALUES (:i, 'PACK', 'Pack', 'TP-LINK', 'Routers', 21, 250000, 'ARS') ON CONFLICT (item_id) DO NOTHING"
            ),
            {"i": PACK},
        )
        for componente, cantidad in partes:
            conn.execute(
                text("INSERT INTO combo_componentes (combo_item_id, componente_item_id, cantidad) VALUES (:c, :p, :q)"),
                {"c": PACK, "p": componente, "q": cantidad},
            )


class TestPacks:
    """Owner (2026-12-02, "d. deben mostrar el so total."): a pack or combo shows the sell out of its components, each
    unit's credit times its quantity in the pack, as a sale of the pack credits them (`alcance._de_componentes`)."""

    def test_a_pack_of_five_shows_five_times_the_unit_sell_out(self, engine):
        _pack(engine, [(ROUTER, 5)])
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], monto_unit="10.00")

        sell_out = _payload(engine, PACK).sell_out

        assert (sell_out.monto_unit, sell_out.campana_ids) == (50.0, [cid])

    def test_a_combo_adds_up_each_component_by_its_quantity(self, engine):
        _pack(engine, [(ROUTER, 1), (SWITCH, 2)])
        a = so.campana(engine, [so.grupo(engine, [{"item_id": ROUTER}])], monto_unit="10.00")
        b = so.campana(engine, [so.grupo(engine, [{"item_id": SWITCH}])], monto_unit="20.00")

        sell_out = _payload(engine, PACK).sell_out

        assert (sell_out.monto_unit, sell_out.campana_ids) == (50.0, [a, b])

    def test_a_pack_whose_components_have_no_sell_out_has_none(self, engine):
        _pack(engine, [(ROUTER, 5)])

        assert _payload(engine, PACK) is None

    def test_a_unit_cap_with_fewer_units_left_than_the_pack_holds_credits_only_those(self, engine):
        # 2 units left under the cap: a pack of five credits two routers, as `tope.asignar` would.
        _pack(engine, [(ROUTER, 5)])
        gid = so.grupo(engine, [{"item_id": ROUTER}])
        cid = so.campana(engine, [gid], monto_unit="10.00", tope_unidades=3)
        si.venta(engine, "fuera", ROUTER, 1, D(2026, 11, 5))
        _recompute_sell_out(engine, cid)

        assert _payload(engine, PACK).sell_out.monto_unit == 20.0

    def test_components_in_the_same_capped_campaign_share_its_room(self, engine):
        # 2 units left, 1 router and 2 switches in that campaign: the pack credits 2 units, not 3.
        _pack(engine, [(ROUTER, 1), (SWITCH, 2)])
        gid = so.grupo(engine, [{"item_id": ROUTER}, {"item_id": SWITCH}])
        cid = so.campana(engine, [gid], monto_unit="10.00", tope_unidades=3)
        si.venta(engine, "fuera", ROUTER, 1, D(2026, 11, 5))
        _recompute_sell_out(engine, cid)

        assert _payload(engine, PACK).sell_out.monto_unit == 20.0

    def test_components_in_the_same_money_capped_campaign_share_what_is_left(self, engine):
        _pack(engine, [(ROUTER, 1), (SWITCH, 2)])
        gid = so.grupo(engine, [{"item_id": ROUTER}, {"item_id": SWITCH}])
        so.campana(engine, [gid], monto_unit="10.00", tope_monto="25.00")

        assert _payload(engine, PACK).sell_out.monto_unit == 25.0
