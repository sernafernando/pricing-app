"""Sell in por factura with a discount per invoice item or group (design `handoffs/sell-in-factura-items-diseno.md` §3),
through the real reconcile on Postgres with the live queue triggers.

Owner L1: "poder ponerle el descuento por grupo de items o individualmente, porque ahora hay facturas que aplican
distintos descuentos dentro de la misma factura". L2: groups by ticking items (Q1), % and per-unit mixed in one invoice
(Q2: "Así es."), a group's total split like today's multi-product total (Q3). L3 Q4 "opción 2": an item that first
appears in a later invoice gets nothing until someone loads it ("Ítem nuevo sin cargar").

Every operation here is USD at its own rate 1450, invoiced on 2026-10-10; the invoiced net is in USD. Products:
2964 (TP-Link, cost 41.50 USD), 2270 (TP-Link, 12000 ARS), 950 (Mercusys, 9.90 USD).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from app.services.costo_si import fuentes
from app.models.sell_in import SellInBonoMarca
from app.services.sell_in import bonos, bonos_crud
from tests.services.sell_in import _bono_world as b

D = date
FECHA = D(2026, 10, 10)
# item -> (invoiced units, invoiced net USD)
FACTURA = {2964: (10, "400.00"), 2270: (5, "100.00"), 950: (4, "40.00")}


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with b.world("sell_in_factura_items") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM sell_in_bono_items"))
        conn.execute(text("DELETE FROM sell_in_bono_grupos"))
    b.clean(engine)


def _reconciliar(engine: Engine, **kwargs) -> bonos.ReconcileResult:
    with sessionmaker(bind=engine)() as db:
        result = bonos.reconciliar(db, **kwargs)
        db.commit()
    return result


def _operacion(engine: Engine, lineas: dict = FACTURA) -> int:
    pedido = b.pedido(engine, {i: u for i, (u, _) in lineas.items()}, FECHA)
    for item_id, (_, neto) in lineas.items():
        b.set_importe(engine, pedido, item_id, neto, "USD")
    return pedido


def _bono(engine: Engine, pedido: int, tipo: str = "porcentaje", valor: str = "7", **cambios) -> int:
    bono = b.bono_alcance(
        engine,
        "factura",
        pedido_id=pedido,
        tipo=tipo,
        porcentaje=valor if tipo == "porcentaje" else None,
        monto=valor if tipo == "por_unidad" else None,
        moneda="USD",
        desde=FECHA,
        hasta=FECHA,
    )
    if cambios:
        b.update_bono(engine, bono, **cambios)
    return bono


def _grupo(
    engine: Engine,
    bono: int,
    nombre: str,
    tipo: str,
    valor: str,
    criterio: Optional[str] = None,
) -> int:
    columna = {"porcentaje": "porcentaje", "por_unidad": "monto_unit", "monto_total": "monto_total"}[tipo]
    with engine.begin() as conn:
        return conn.execute(
            text(
                f"INSERT INTO sell_in_bono_grupos (bono_id, nombre, tipo, {columna}, reparto_criterio) "
                "VALUES (:b, :n, :t, :v, :c) RETURNING id"
            ),
            {"b": bono, "n": nombre, "t": tipo, "v": valor, "c": criterio},
        ).scalar_one()


def _item(engine: Engine, bono: int, item_id: int, **valor) -> None:
    """A row of the bonus's item list: `porcentaje`, `monto_unit`, `grupo_id`, `sin_descuento`, or none of them."""
    columnas = ", ".join(["bono_id", "item_id", *valor])
    marcas = ", ".join([":bono_id", ":item_id", *(f":{k}" for k in valor)])
    with engine.begin() as conn:
        conn.execute(
            text(f"INSERT INTO sell_in_bono_items ({columnas}) VALUES ({marcas})"),
            {"bono_id": bono, "item_id": item_id, **valor},
        )


def _fijar(engine: Engine, bono: int, forzar: frozenset[int] = frozenset()) -> None:
    """What saving the list does to an `iguales` / `costo` group total: its fixed shares on the item rows."""
    with sessionmaker(bind=engine)() as db:
        bonos_crud.fijar_cuotas(db, db.get(SellInBonoMarca, bono), forzar)
        db.commit()


def _porcentajes(engine: Engine, bono: int, pedido: int) -> dict:
    """`{item_id: sell_in_compra_items.porcentaje}` of the generated purchase."""
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT i.item_id, i.porcentaje FROM sell_in_compra_items i JOIN sell_in_compras c "
                    "ON c.id = i.compra_id WHERE c.bono_id = :b AND c.bono_pedido_id = :p"
                ),
                {"b": bono, "p": pedido},
            ).all()
        )


def _costo_si(engine: Engine, item_id: int) -> list[Decimal]:
    """The % costo SI takes off the product's invoices per active purchase (`fuentes.sell_ins_compras`)."""
    with sessionmaker(bind=engine)() as db:
        return [c.porcentaje for c in fuentes.sell_ins_compras(db, item_id)]


def _cabecera(engine: Engine, bono: int) -> tuple:
    with engine.connect() as conn:
        return tuple(
            conn.execute(
                text("SELECT moneda, monto_total, tipo, porcentaje, formula FROM sell_in_compras WHERE bono_id = :b"),
                {"b": bono},
            ).one()
        )


@pytest.mark.postgres
class TestPorItem:
    def test_percentage_and_per_unit_mix_in_one_invoice_and_costo_si_reads_each_item(self, engine: Engine) -> None:
        """S3 (L2 Q2 "Así es."): 2964 takes the line's 7 %, 2270 its own 3.00 USD per unit, 950 its own 8 %."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")
        _item(engine, bono, 2964)
        _item(engine, bono, 2270, monto_unit="3.00")
        _item(engine, bono, 950, porcentaje="8")

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [
            (950, 4, Decimal("3.20")),  # 8 % of 40.00
            (2270, 5, Decimal("15.00")),  # 3.00 x 5
            (2964, 10, Decimal("28.00")),  # 7 % of 400.00
        ]
        # A per-unit line is in the bonus's currency: the purchase keeps it; each line's amount is given.
        assert _cabecera(engine, bono) == ("USD", Decimal("46.20"), "porcentaje", Decimal("7.0000"), "manual")
        # 2270's % derives from its amount over its invoice price (100.00 / 5 = 20.00): 15 / 100 = 15 %.
        assert _porcentajes(engine, bono, pedido) == {
            950: Decimal("8.0000"),
            2270: Decimal("15.0000"),
            2964: Decimal("7.0000"),
        }
        assert (_costo_si(engine, 950), _costo_si(engine, 2270), _costo_si(engine, 2964)) == (
            [Decimal("8.0000")],
            [Decimal("15.0000")],
            [Decimal("7.0000")],
        )

    @pytest.mark.parametrize(
        "monto_unit,neto",
        [("300.00", "100.00"), ("3.00", "0.00")],  # 300 / 20 = 1500 % (does not fit); an invoice price of 0
        ids=["1000_or_more", "no_cost"],
    )
    def test_an_amount_line_of_a_percentage_purchase_with_no_derivable_percentage_never_takes_the_header_one(
        self, engine: Engine, monto_unit: str, neto: str
    ) -> None:
        """#2424 verify advisory: it keeps its amount, stores 0 % (costo SI takes nothing off its cost instead of the
        header's 7 %) and is reported by `items_sin_porcentaje`."""
        pedido = _operacion(engine)
        b.set_importe(engine, pedido, 2270, neto, "USD")
        bono = _bono(engine, pedido, "porcentaje", "7")
        _item(engine, bono, 2964)
        _item(engine, bono, 2270, monto_unit=monto_unit)

        _reconciliar(engine, bono_ids=[bono])

        assert dict((i, m) for i, _, m in b.items_de(engine, bono, pedido))[2270] == Decimal(monto_unit) * 5
        assert _porcentajes(engine, bono, pedido) == {2270: Decimal("0.0000"), 2964: Decimal("7.0000")}
        assert _costo_si(engine, 2270) == [Decimal("0.0000")]
        with sessionmaker(bind=engine)() as db:
            assert bonos.items_sin_porcentaje(db, [bono]) == {bono: [2270]}

    def test_an_amount_purchase_keeps_deriving_its_percentage_as_before(self, engine: Engine) -> None:
        """A per-unit bonus's purchase (header `monto`): an underivable line stays NULL and costo SI derives it as
        today (it skips a line with no cost)."""
        pedido = _operacion(engine)
        b.set_importe(engine, pedido, 2270, "0.00", "USD")
        bono = _bono(engine, pedido, "por_unidad", "3.00")

        _reconciliar(engine, bono_ids=[bono])

        assert _porcentajes(engine, bono, pedido)[2270] is None
        with sessionmaker(bind=engine)() as db:
            assert bonos.items_sin_porcentaje(db, [bono]) == {}

    def test_a_group_percentage_applies_to_its_ticked_items_and_the_rest_takes_the_line(self, engine: Engine) -> None:
        """S2 (L2 Q1 "tildando productos de la factura"): group "Teclados" at 5 % over 2964 and 950; 2270 keeps the
        line's 2.00 USD per unit."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "por_unidad", "2.00")
        grupo = _grupo(engine, bono, "Teclados", "porcentaje", "5")
        _item(engine, bono, 2964, grupo_id=grupo)
        _item(engine, bono, 950, grupo_id=grupo)
        _item(engine, bono, 2270)

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [
            (950, 4, Decimal("2.00")),
            (2270, 5, Decimal("10.00")),
            (2964, 10, Decimal("20.00")),
        ]
        assert _cabecera(engine, bono) == ("USD", Decimal("32.00"), "monto", None, "manual")
        assert _porcentajes(engine, bono, pedido) == {
            950: Decimal("5.0000"),
            2270: Decimal("10.0000"),  # 10.00 / (5 x 20.00)
            2964: Decimal("5.0000"),
        }

    def test_a_group_per_unit_amount_pays_each_invoiced_unit(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")
        grupo = _grupo(engine, bono, "Audio", "por_unidad", "1.50")
        _item(engine, bono, 950, grupo_id=grupo)
        _item(engine, bono, 2964)

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("6.00")), (2964, 10, Decimal("28.00"))]

    @pytest.mark.parametrize(
        "criterio,esperado",
        [
            ("iguales", {950: "45.00", 2964: "45.00"}),
            ("unidades", {950: "25.71", 2964: "64.29"}),  # 90 x 4/14 and 90 x 10/14
            ("costo", {950: "17.33", 2964: "72.67"}),  # 90 x 9.90/51.40 and 90 x 41.50/51.40
        ],
    )
    def test_a_group_total_is_split_by_its_criterion_and_adds_up_to_it(
        self, engine: Engine, criterio: str, esperado: dict
    ) -> None:
        """S4 (L2 Q3 "Igual que ahora cuando se elijen varios productos."): 90.00 USD over 2964 and 950; 2270 is
        "Sin descuento"."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")
        grupo = _grupo(engine, bono, "Fijo", "monto_total", "90.00", criterio)
        _item(engine, bono, 2964, grupo_id=grupo)
        _item(engine, bono, 950, grupo_id=grupo)
        _item(engine, bono, 2270, sin_descuento=True)
        _fijar(engine, bono)

        _reconciliar(engine, bono_ids=[bono])

        lineas = b.items_de(engine, bono, pedido)
        assert lineas == [(i, FACTURA[i][0], Decimal(m)) for i, m in sorted(esperado.items())]
        assert sum(m for _, _, m in lineas) == Decimal("90.00")

    def test_a_costo_group_total_keeps_its_shares_when_the_operation_is_reconciled_again(self, engine: Engine) -> None:
        """Today's rule (`bonos_crud._asignar`): `iguales` / `costo` shares are fixed when saved, never with today's
        costs on a later reconcile (verifier B1)."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")
        grupo = _grupo(engine, bono, "Fijo", "monto_total", "90.00", "costo")
        _item(engine, bono, 2964, grupo_id=grupo)
        _item(engine, bono, 950, grupo_id=grupo)
        _fijar(engine, bono)
        _reconciliar(engine, bono_ids=[bono])
        antes = b.items_de(engine, bono, pedido)
        try:
            with engine.begin() as conn:
                conn.execute(text("UPDATE productos_erp SET costo = 30.00 WHERE item_id = 950"))
            _fijar(engine, bono)  # a save that does not touch the group keeps its shares
            _reconciliar(engine, pedido_ids=[pedido])

            assert (
                b.items_de(engine, bono, pedido)
                == antes
                == [
                    (950, 4, Decimal("17.33")),
                    (2964, 10, Decimal("72.67")),
                ]
            )
        finally:
            with engine.begin() as conn:
                conn.execute(text("UPDATE productos_erp SET costo = 9.90 WHERE item_id = 950"))

    def test_a_changed_group_takes_new_shares_when_saved(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")
        grupo = _grupo(engine, bono, "Fijo", "monto_total", "90.00", "costo")
        _item(engine, bono, 2964, grupo_id=grupo)
        _item(engine, bono, 950, grupo_id=grupo)
        _fijar(engine, bono)
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE sell_in_bono_grupos SET reparto_criterio = 'iguales' WHERE id = :g"), {"g": grupo}
            )

        _fijar(engine, bono, frozenset({grupo}))
        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("45.00")), (2964, 10, Decimal("45.00"))]

    def test_a_fixed_share_group_without_its_shares_fails_the_pair_instead_of_guessing(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")
        grupo = _grupo(engine, bono, "Fijo", "monto_total", "90.00", "iguales")
        _item(engine, bono, 2964, grupo_id=grupo)

        result = _reconciliar(engine, bono_ids=[bono])

        assert "partes" in next(iter(result.fallidas.values()))
        assert b.items_de(engine, bono, pedido) == []

    def test_a_later_invoice_with_a_listed_group_item_splits_the_same_total_again(self, engine: Engine) -> None:
        """Design §3: more units of the group's items re-split its shares and the total stays."""
        pedido = _operacion(engine, {2964: (10, "400.00")})
        bono = _bono(engine, pedido, "porcentaje", "7")
        grupo = _grupo(engine, bono, "Fijo", "monto_total", "90.00", "unidades")
        _item(engine, bono, 2964, grupo_id=grupo)
        _item(engine, bono, 950, grupo_id=grupo)
        _reconciliar(engine, bono_ids=[bono])
        assert b.items_de(engine, bono, pedido) == [(2964, 10, Decimal("90.00"))]

        b.set_lineas(engine, pedido, {2964: 10, 950: 4})  # Compras links the second invoice
        b.set_importe(engine, pedido, 950, "40.00", "USD")
        _reconciliar(engine, pedido_ids=[pedido])

        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("25.71")), (2964, 10, Decimal("64.29"))]
        assert b.generadas(engine)[0][4] == Decimal("90.00")

    def test_an_item_first_invoiced_later_and_not_listed_gets_nothing_and_is_reported(self, engine: Engine) -> None:
        """S5 (L3 "SI d. opción 2."): no amount, no costo SI, flagged "Ítem nuevo sin cargar" until loaded."""
        pedido = _operacion(engine, {2964: (10, "400.00")})
        bono = _bono(engine, pedido, "porcentaje", "7")
        _item(engine, bono, 2964, porcentaje="5")
        legado = _bono(engine, pedido, "porcentaje", "1")  # no list: its whole invoice, as before
        _reconciliar(engine, bono_ids=[bono, legado])

        b.set_lineas(engine, pedido, {2964: 10, 950: 4})
        b.set_importe(engine, pedido, 950, "40.00", "USD")
        _reconciliar(engine, pedido_ids=[pedido])

        assert b.items_de(engine, bono, pedido) == [(2964, 10, Decimal("20.00"))]
        assert b.items_de(engine, legado, pedido) == [(950, 4, Decimal("0.40")), (2964, 10, Decimal("4.00"))]
        assert _costo_si(engine, 950) == [Decimal("1.0000")]  # only the legacy bonus's purchase
        with sessionmaker(bind=engine)() as db:
            assert bonos.items_sin_cargar(db, [bono, legado]) == {bono: [950]}

        _item(engine, bono, 950)  # someone loads it: "Usar el de la línea"
        _reconciliar(engine, bono_ids=[bono])
        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("2.80")), (2964, 10, Decimal("20.00"))]
        with sessionmaker(bind=engine)() as db:
            assert bonos.items_sin_cargar(db, [bono]) == {bono: []}

    def test_a_group_change_queues_its_bonus(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")
        grupo = _grupo(engine, bono, "Fijo", "porcentaje", "5")
        b.clear_queue(engine)

        with engine.begin() as conn:
            conn.execute(text("UPDATE sell_in_bono_grupos SET porcentaje = 6 WHERE id = :g"), {"g": grupo})

        assert ("bono", bono) in b.queued(engine)


@pytest.mark.postgres
class TestTopes:
    def test_a_sin_descuento_item_takes_no_part_of_the_cap(self, engine: Engine) -> None:
        """Design §3: "Sin descuento" items are dropped before amounts and caps. Cap 12 units in item order: 950
        (sin descuento) would have taken 4; 2270 takes 5 and 2964 the 7 left."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "10", tope_unidades=12)
        _item(engine, bono, 950, sin_descuento=True)
        _item(engine, bono, 2270)
        _item(engine, bono, 2964)

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(2270, 5, Decimal("10.00")), (2964, 7, Decimal("28.00"))]

    def test_a_group_total_neither_uses_nor_is_cut_by_the_cap(self, engine: Engine) -> None:
        """Design §3 (today's rule, "the total is its cap"): a cap of 5 units goes to 2270 and leaves 2964 out; the
        group's 50.00 on 950 stays whole."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "10", tope_unidades=5)
        grupo = _grupo(engine, bono, "Fijo", "monto_total", "50.00", "iguales")
        _item(engine, bono, 950, grupo_id=grupo)
        _item(engine, bono, 2270)
        _item(engine, bono, 2964)
        _fijar(engine, bono)

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("50.00")), (2270, 5, Decimal("10.00"))]
        assert b.generadas(engine)[0][4] == Decimal("60.00")

    def test_a_capped_bonus_without_a_list_still_cuts_in_invoice_order(self, engine: Engine) -> None:
        """Existing behaviour (T24) on a legacy invoice bonus: the cap walks items in order, 950 then 2270."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "10", tope_unidades=6)

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("4.00")), (2270, 2, Decimal("4.00"))]


@pytest.mark.postgres
class TestSinLista:
    def test_a_percentage_invoice_bonus_without_rows_reads_as_before(self, engine: Engine) -> None:
        """No rows: the whole invoice at the line's %, header as today; each line's % is the header's."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "porcentaje", "7")

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [
            (950, 4, Decimal("2.80")),
            (2270, 5, Decimal("7.00")),
            (2964, 10, Decimal("28.00")),
        ]
        assert _cabecera(engine, bono) == ("USD", Decimal("37.80"), "porcentaje", Decimal("7.0000"), "manual")
        assert set(_porcentajes(engine, bono, pedido).values()) == {Decimal("7.0000")}
        assert _costo_si(engine, 2270) == [Decimal("7.0000")]

    def test_a_per_unit_invoice_bonus_without_rows_reads_as_before(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "por_unidad", "2.00")

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [
            (950, 4, Decimal("8.00")),
            (2270, 5, Decimal("10.00")),
            (2964, 10, Decimal("20.00")),
        ]
        assert _cabecera(engine, bono) == ("USD", Decimal("38.00"), "monto", None, "por_unidad")
        # The derived % is costo SI's own formula: 8.00 / (4 x 10.00) = 20 %, 20.00 / (10 x 40.00) = 5 %.
        assert _porcentajes(engine, bono, pedido) == {
            950: Decimal("20.0000"),
            2270: Decimal("10.0000"),
            2964: Decimal("5.0000"),
        }

    def test_a_purchase_written_before_gets_its_line_percentages_once_and_costo_si_reads_the_same(
        self, engine: Engine
    ) -> None:
        """A line stored with no % (before this change) reads as before; the next reconcile writes the same %."""
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "por_unidad", "2.00")
        _reconciliar(engine, bono_ids=[bono])
        with engine.begin() as conn:
            conn.execute(text("UPDATE sell_in_compra_items SET porcentaje = NULL"))
        antes = _costo_si(engine, 2964)

        result = _reconciliar(engine, bono_ids=[bono])

        assert result.actualizadas == 1
        assert _porcentajes(engine, bono, pedido)[2964] == Decimal("5.0000")
        assert _costo_si(engine, 2964) == antes == [Decimal("5.0000")]
        assert _reconciliar(engine, bono_ids=[bono]).actualizadas == 0  # converged: a re-run writes nothing


@pytest.mark.postgres
class TestModelos:
    def test_g1_a_models_invoice_bonus_with_its_own_percentage_per_model_reaches_costo_si(self, engine: Engine) -> None:
        """G1 (design §1): a 'modelos' bonus on base factura at 5 % with 2964 at its own 8 % wrote the right amount
        but costo SI read the header's 5 %. Now the line carries 8 %."""
        pedido = _operacion(engine)
        bono = b.bono_alcance(
            engine, "modelos", modelos=(2964, 950), tipo="porcentaje", porcentaje="5", desde=FECHA, hasta=FECHA
        )
        b.valor_de_modelo(engine, bono, 2964, porcentaje="8")

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("2.00")), (2964, 10, Decimal("32.00"))]
        assert _costo_si(engine, 2964) == [Decimal("8.0000")]
        assert _costo_si(engine, 950) == [Decimal("5.0000")]

    def test_a_models_bonus_with_its_own_amount_per_model_keeps_its_amounts(self, engine: Engine) -> None:
        """Existing behaviour (T23a): a per-unit models bonus with one model at its own amount."""
        pedido = _operacion(engine)
        bono = b.bono_alcance(engine, "modelos", modelos=(2964, 950), monto="2.00", desde=FECHA, hasta=FECHA)
        b.valor_de_modelo(engine, bono, 950, monto="3.50")

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("14.00")), (2964, 10, Decimal("20.00"))]


@pytest.mark.postgres
class TestNoLineAmount:
    """Owner 2026-12-29: a per-unit invoice line asks for no amount; each product has its own and "el producto que quede
    vacío no recibe descuento"."""

    def _bonus(self, engine: Engine, pedido: int, **cambios) -> int:
        bono = _bono(engine, pedido, "por_unidad", "1", **cambios)
        _item(engine, bono, 2964, monto_unit="3.00")
        b.update_bono(engine, bono, monto_unit=None)
        return bono

    def _reached(self, engine: Engine, item_id: int) -> list[int]:
        with sessionmaker(bind=engine)() as db:
            return [bono.id for bono in bonos.bonos_que_alcanzan(db, item_id)]

    def test_only_the_items_with_an_amount_or_in_a_group_are_paid(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = self._bonus(engine, pedido)
        _item(engine, bono, 950, grupo_id=_grupo(engine, bono, "Fijo", "por_unidad", "0.50"))
        _item(engine, bono, 2270)  # left empty

        result = _reconciliar(engine, bono_ids=[bono])

        assert not result.fallidas
        assert b.items_de(engine, bono, pedido) == [(950, 4, Decimal("2.00")), (2964, 10, Decimal("30.00"))]
        assert _cabecera(engine, bono)[:2] == ("USD", Decimal("32.00"))
        assert _costo_si(engine, 2270) == []
        assert (self._reached(engine, 2964), self._reached(engine, 950), self._reached(engine, 2270)) == (
            [bono],
            [bono],
            [],
        )

    def test_an_empty_item_uses_none_of_the_cap(self, engine: Engine) -> None:
        """Cap 9 units in item order: 950, left empty, would have taken 4 and left 5 for 2964."""
        pedido = _operacion(engine)
        bono = self._bonus(engine, pedido, tope_unidades=9)
        _item(engine, bono, 950)

        _reconciliar(engine, bono_ids=[bono])

        assert b.items_de(engine, bono, pedido) == [(2964, 9, Decimal("27.00"))]

    def test_an_empty_item_is_loaded_and_one_of_a_later_invoice_is_not(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = self._bonus(engine, pedido)
        _item(engine, bono, 2270)

        with sessionmaker(bind=engine)() as db:
            assert bonos.items_sin_cargar(db, [bono]) == {bono: [950]}

    def test_a_bonus_without_amount_nor_items_gives_nothing(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "por_unidad", "1", monto_unit=None)

        result = _reconciliar(engine, bono_ids=[bono])

        assert not result.fallidas
        assert b.generadas(engine) == []
        assert self._reached(engine, 2964) == []

    def test_removing_the_line_amount_takes_the_discount_off_the_items_that_used_it(self, engine: Engine) -> None:
        pedido = _operacion(engine)
        bono = _bono(engine, pedido, "por_unidad", "1")
        _item(engine, bono, 2964, monto_unit="3.00")
        _item(engine, bono, 2270)
        _reconciliar(engine, bono_ids=[bono])
        assert b.items_de(engine, bono, pedido) == [(2270, 5, Decimal("5.00")), (2964, 10, Decimal("30.00"))]
        b.clear_queue(engine)

        b.update_bono(engine, bono, monto_unit=None)

        assert ("bono", bono) in b.queued(engine)
        _reconciliar(engine, bono_ids=[bono])
        assert b.items_de(engine, bono, pedido) == [(2964, 10, Decimal("30.00"))]
