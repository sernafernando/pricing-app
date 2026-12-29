"""A tactical's invoice line with its item list (sell in factura items S6, design §3): the line takes `grupos` and
`items`, saves them into its bonus, reads them back, refuses them where they do not apply (in Spanish, like every
other refusal), and a change in them is a money change: an approved tactical goes back to pending and the edit's
audit rows carry the list before and after. Invented data, the world of `test_tacticals_postgres.py`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.sell_in import SellInBonoMarca
from app.schemas.sell_in_bonos import SellInBonoIn
from app.schemas.tacticals import TacticalEditarIn, TacticalOut
from app.services import tacticals as service
from app.services.sell_in import bonos, bonos_crud, order_sell_ins
from tests.services.sell._schema import throwaway_schema
from tests.services.sell_in import _bono_world as bw
from tests.services.test_tacticals_postgres import STUBS, TABLES, USUARIO, _install, _sql, _tactical

pytestmark = pytest.mark.postgres

APROBADOR = 8
HOY = date(2026, 11, 2)
GRUPOS = [{"nombre": "Teclados", "tipo": "monto_total", "valor": "90", "reparto_criterio": "unidades"}]
ITEMS = [
    {"item_id": 2964, "grupo": "Teclados"},
    {"item_id": 2270, "porcentaje": "8"},
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("tacticals_factura_items", TABLES, STUBS, after=_install) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        with engine.begin() as conn:
            for table in ("sell_out_consumos", "sell_out_campanas", "offset_grupos", "auditoria"):
                conn.execute(text(f"DELETE FROM {table}"))
            conn.execute(text("DELETE FROM sell_in_bono_items"))
            conn.execute(text("DELETE FROM sell_in_bono_grupos"))
        bw.clean(engine)
        with engine.begin() as conn:
            for table in ("tactical_tiendas", "tactical_marcas", "tactical_cobranzas", "tacticals", "sell_out_dirty"):
                conn.execute(text(f"DELETE FROM {table}"))


def _linea(pedido: int, **cambios) -> dict:
    return {
        "alcance": "factura",
        "pedido_compra_id": pedido,
        "modo_monto": "porcentaje",
        "valor": "5",
        "grupos": GRUPOS,
        "items": ITEMS,
        **cambios,
    }


def _pedido(engine: Engine) -> int:
    return bw.pedido(engine, {2964: 10, 2270: 5}, date(2026, 10, 10))


class TestCargaYLectura:
    def test_an_invoice_line_saves_its_groups_and_items_into_its_bonus_and_reads_them_back(self, db, engine) -> None:
        pedido = _pedido(engine)

        tactical = service.crear(db, _tactical("sell_in", [_linea(pedido)]), USUARIO)

        assert _sql(engine, "SELECT nombre, tipo, monto_total, reparto_criterio FROM sell_in_bono_grupos") == [
            ("Teclados", "monto_total", Decimal("90.00"), "unidades")
        ]
        assert _sql(
            engine,
            "SELECT i.item_id, i.porcentaje, g.nombre, i.sin_descuento FROM sell_in_bono_items i "
            "LEFT JOIN sell_in_bono_grupos g ON g.id = i.grupo_id ORDER BY i.item_id",
        ) == [(2270, Decimal("8.0000"), None, False), (2964, None, "Teclados", False)]
        [linea] = service.serializar(db, [tactical])[0]["lineas"]
        assert [(g["nombre"], g["tipo"], Decimal(g["valor"])) for g in linea["grupos"]] == [
            ("Teclados", "monto_total", Decimal("90"))
        ]
        assert [(i["item_id"], i["grupo"], i["porcentaje"]) for i in linea["items"]] == [
            (2270, None, Decimal("8.0000")),
            (2964, "Teclados", None),
        ]

    def test_a_fixed_share_group_total_saves_its_shares_and_audits_them(self, db, engine) -> None:
        """An `iguales` group total stores each member's share when saved; the audit row stays JSON (PR-B found a 500:
        the stored share is a Decimal)."""
        pedido = _pedido(engine)
        grupos = [{"nombre": "Teclados", "tipo": "monto_total", "valor": "90", "reparto_criterio": "iguales"}]
        items = [{"item_id": 2964, "grupo": "Teclados"}, {"item_id": 2270, "grupo": "Teclados"}]

        service.crear(db, _tactical("sell_in", [_linea(pedido, grupos=grupos, items=items)]), USUARIO)

        assert _sql(engine, "SELECT item_id, cuota FROM sell_in_bono_items ORDER BY item_id") == [
            (2270, Decimal("45.00")),
            (2964, Decimal("45.00")),
        ]
        [(nuevos,)] = _sql(engine, "SELECT valores_nuevos FROM auditoria WHERE tipo_accion = 'SELL_IN_BONO_CREADO'")
        assert sorted(i["cuota"] for i in nuevos["items"]) == ["45.00", "45.00"]

    def test_every_other_line_reads_an_empty_list(self, db, engine) -> None:
        pedido = _pedido(engine)
        sin_lista = {"alcance": "factura", "pedido_compra_id": pedido, "modo_monto": "por_unidad", "valor": "2"}
        marca = {"alcance": "marca", "marca": bw.TPLINK, "modo_monto": "porcentaje", "valor": "3"}

        tactical = service.crear(db, _tactical("sell_in", [sin_lista, marca]), USUARIO)

        assert [(h["grupos"], h["items"]) for h in service.serializar(db, [tactical])[0]["lineas"]] == [
            ([], []),
            ([], []),
        ]
        assert _sql(engine, "SELECT count(*) FROM sell_in_bono_items") == [(0,)]


class TestRechazos:
    @pytest.mark.parametrize(
        "cambios,mensaje",
        [
            (
                {"alcance": "marca", "marca": bw.TPLINK, "pedido_compra_id": None},
                "solo una línea por factura lleva ítems o grupos",
            ),
            (
                {"modo_monto": "monto_total", "valor": "15000", "reparto_criterio": None},
                "un monto total de toda la factura no lleva ítems",
            ),
            ({"items": [{"item_id": 2964, "porcentaje": "8"}]}, "el grupo Teclados no tiene ítems"),
            ({"items": [*ITEMS, {"item_id": 999999}]}, "no existen los items: 999999"),
            ({"items": [{"item_id": 2964, "grupo": "Otro"}]}, "el grupo Otro del ítem 2964 no existe"),
            (
                {"items": [{"item_id": 2964, "grupo": "Teclados", "porcentaje": "3"}]},
                "el ítem 2964 lleva más de un valor",
            ),
            ({"grupos": [*GRUPOS, *GRUPOS]}, "el grupo Teclados está repetido"),
            ({"items": [*ITEMS, {"item_id": 2270}]}, "el ítem 2270 está repetido"),
        ],
    )
    def test_a_list_that_does_not_apply_is_refused_in_spanish(self, db, engine, cambios: dict, mensaje: str) -> None:
        pedido = _pedido(engine)

        with pytest.raises(service.TacticalError, match=f"^Línea 1: .*{mensaje}"):
            service.crear(db, _tactical("sell_in", [_linea(pedido, **cambios)]), USUARIO)

        assert _sql(engine, "SELECT count(*) FROM sell_in_bonos_marca") == [(0,)]


class TestEdicion:
    def _aprobado(self, db, engine, **cambios):
        tactical = service.crear(db, _tactical("sell_in", [_linea(_pedido(engine), **cambios)]), USUARIO)
        return service.aprobar(db, tactical.id, APROBADOR)

    def _reemplazar(self, db, tactical, **cambios):
        pedido = service.serializar(db, [tactical])[0]["lineas"][0]["pedido_compra_id"]
        return service.reemplazar(db, tactical.id, _tactical("sell_in", [_linea(pedido, **cambios)]), USUARIO, hoy=HOY)

    def test_a_new_item_value_sends_it_back_to_pending_and_the_audit_carries_the_list(self, db, engine) -> None:
        tactical = self._aprobado(db, engine)

        self._reemplazar(db, tactical, items=[{"item_id": 2964, "grupo": "Teclados"}, {"item_id": 2270}])

        assert _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical.id}") == [("pendiente",)]
        [(antes, despues)] = _sql(
            engine, "SELECT valores_anteriores, valores_nuevos FROM auditoria WHERE tipo_accion = 'TACTICAL_EDITADO'"
        )
        assert [i["porcentaje"] for i in antes["lineas"][0]["items"]] == ["8.0000", None]
        assert sorted((i["item_id"], i["porcentaje"]) for i in despues["definicion"]["lineas"][0]["items"]) == [
            (2270, None),
            (2964, None),
        ]
        assert despues["definicion"]["lineas"][0]["grupos"][0]["nombre"] == "Teclados"

    def test_the_same_list_keeps_it_approved(self, db, engine) -> None:
        tactical = self._aprobado(db, engine)

        self._reemplazar(db, tactical)

        assert _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical.id}") == [("activo",)]

    def test_an_edit_that_leaves_the_list_out_keeps_it_and_the_tactical_approved(self, db, engine) -> None:
        # Today's UI (before PR-B) sends no `grupos` / `items`: a full edit must not wipe the stored list.
        tactical = self._aprobado(db, engine)
        pedido = service.serializar(db, [tactical])[0]["lineas"][0]["pedido_compra_id"]
        sin_lista = {k: v for k, v in _linea(pedido).items() if k not in ("grupos", "items")}

        service.reemplazar(db, tactical.id, _tactical("sell_in", [sin_lista]), USUARIO, hoy=HOY)

        assert _sql(
            engine,
            "SELECT g.nombre, g.tipo, g.monto_total, g.reparto_criterio FROM sell_in_bono_grupos g "
            "JOIN sell_in_bonos_marca b ON b.id = g.bono_id AND b.estado <> 'anulada'",
        ) == [("Teclados", "monto_total", Decimal("90.00"), "unidades")]
        assert _sql(
            engine,
            "SELECT i.item_id, i.porcentaje, g.nombre, i.sin_descuento FROM sell_in_bono_items i "
            "JOIN sell_in_bonos_marca b ON b.id = i.bono_id AND b.estado <> 'anulada' "
            "LEFT JOIN sell_in_bono_grupos g ON g.id = i.grupo_id ORDER BY i.item_id",
        ) == [(2270, Decimal("8.0000"), None, False), (2964, None, "Teclados", False)]
        assert _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical.id}") == [("activo",)]

    def test_an_explicit_empty_list_clears_it(self, db, engine) -> None:
        tactical = self._aprobado(db, engine)

        self._reemplazar(db, tactical, grupos=[], items=[])

        [linea] = service.serializar(db, [tactical])[0]["lineas"]
        assert (linea["grupos"], linea["items"]) == ([], [])
        assert _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical.id}") == [("pendiente",)]

    def test_editing_the_bonus_audits_its_groups_and_items_before_and_after(self, db, engine) -> None:
        pedido = _pedido(engine)
        bono = bonos_crud.crear_bono(
            db,
            SellInBonoIn(
                alcance="factura",
                pedido_id=pedido,
                tipo="porcentaje",
                porcentaje=Decimal("5"),
                moneda="USD",
                fecha_desde=date(2026, 10, 1),
                fecha_hasta=date(2026, 10, 31),
                grupos=GRUPOS,
                items=ITEMS,
            ),
            USUARIO,
        )
        cuerpo = bonos_crud.entrada_guardada(db, db.get(SellInBonoMarca, bono.id)).model_dump(exclude_unset=False)
        cuerpo.update(grupos=[], items=[{"item_id": 2964, "sin_descuento": True}])

        bonos_crud.editar_bono(db, bono.id, SellInBonoIn(**cuerpo), USUARIO)

        [(antes, despues)] = _sql(
            engine,
            "SELECT valores_anteriores, valores_nuevos FROM auditoria WHERE tipo_accion = 'SELL_IN_BONO_EDITADO'",
        )
        assert ([g["nombre"] for g in antes["grupos"]], [i["item_id"] for i in antes["items"]]) == (
            ["Teclados"],
            [2270, 2964],
        )
        assert (despues["grupos"], [(i["item_id"], i["sin_descuento"]) for i in despues["items"]]) == (
            [],
            [(2964, True)],
        )
        # An edit body without the list keeps it (a header-only edit does not wipe the items).
        cuerpo = bonos_crud.entrada_guardada(db, db.get(SellInBonoMarca, bono.id)).model_dump(exclude_unset=True)
        bonos_crud.editar_bono(db, bono.id, SellInBonoIn(**{**cuerpo, "porcentaje": Decimal("6")}), USUARIO)
        assert _sql(engine, "SELECT item_id, sin_descuento FROM sell_in_bono_items") == [(2964, True)]


class TestItemsSinCargar:
    """S5 (L3 "SI d. opción 2."): each invoice line counts its "Ítem nuevo sin cargar" (invoiced on its operation, or
    its picked invoices, with no row in its list), so the tactical shows how many wait for a value; the read of many
    tacticals stays a fixed number of queries (sell in factura items PR-B: `items_sin_cargar` batched)."""

    A, B = 701, 702

    def _operacion(self, engine: Engine) -> int:
        """Invoice A: 2964 x10 and 2270 x5; invoice B: 950 x4."""
        pedido = bw.pedido(engine, {2964: 10, 2270: 5, 950: 4}, date(2026, 10, 10))
        with engine.begin() as conn:
            for ct, fecha in ((self.A, date(2026, 10, 1)), (self.B, date(2026, 10, 5))):
                conn.execute(
                    text(
                        "INSERT INTO pedido_compra_facturas (pedido_id, ct_transaction_id, fecha_factura, created_at) "
                        "VALUES (:p, :c, :f, now())"
                    ),
                    {"p": pedido, "c": ct, "f": fecha},
                )
            for ct, item_id, cantidad in ((self.A, 2964, 10), (self.A, 2270, 5), (self.B, 950, 4)):
                conn.execute(
                    text(
                        "INSERT INTO pedido_compra_lineas_facturadas_ct (pedido_id, ct_transaction_id, item_id, cantidad) "
                        "VALUES (:p, :c, :i, :q)"
                    ),
                    {"p": pedido, "c": ct, "i": item_id, "q": cantidad},
                )
        return pedido

    def _crear(self, db, engine, **cambios):
        linea = _linea(self._operacion(engine), grupos=[], items=[{"item_id": 2964, "porcentaje": "8"}], **cambios)
        return service.crear(db, _tactical("sell_in", [linea], fecha_desde=None, fecha_hasta=None), USUARIO)

    def test_each_invoice_line_counts_its_items_without_a_row(self, db, engine) -> None:
        todas = self._crear(db, engine)
        solo_a = self._crear(db, engine, facturas_ct=[self.A])
        sin_lista = service.crear(
            db, _tactical("sell_in", [_linea(self._operacion(engine), grupos=[], items=[])]), USUARIO
        )

        [[uno], [dos], [tres]] = [t["lineas"] for t in service.serializar(db, [todas, solo_a, sin_lista])]

        assert (uno["items_sin_cargar"], dos["items_sin_cargar"], tres["items_sin_cargar"]) == (2, 1, 0)

    def test_each_invoice_line_counts_its_items_left_without_a_costo_si_percentage(self, db, engine) -> None:
        """#2424 verify advisory: an amount line of a % purchase with no invoice price gets 0 % for costo SI and is
        counted for review with the items "sin cargar"."""
        pedido = bw.pedido(engine, {2964: 10, 2270: 5}, date(2026, 10, 10))
        bw.set_importe(engine, pedido, 2964, "400.00", "USD")
        bw.set_importe(engine, pedido, 2270, "0.00", "USD")
        linea = _linea(pedido, grupos=[], items=[{"item_id": 2964}, {"item_id": 2270, "monto_unit": "3"}])
        tactical = service.crear(db, _tactical("sell_in", [linea], fecha_desde=None, fecha_hasta=None), USUARIO)
        tactical = service.aprobar(db, tactical.id, APROBADOR)  # a pending bonus applies nothing
        db.commit()
        bonos.reconciliar(db, bono_ids=[b.id for b in db.query(SellInBonoMarca)])
        db.commit()

        [linea] = service.serializar(db, [tactical])[0]["lineas"]

        assert (linea["items_sin_cargar"], linea["items_sin_porcentaje"]) == (0, 1)

    def test_reading_more_tacticals_does_not_read_the_invoices_more_times(self, db, engine) -> None:
        from sqlalchemy import event

        tacticals = [self._crear(db, engine, facturas_ct=[self.A]) for _ in range(3)]

        def _contar(lote) -> int:
            sentencias: list[str] = []
            registrar = lambda *args: sentencias.append(args[2])  # noqa: E731
            event.listen(engine, "before_cursor_execute", registrar)
            try:
                service.serializar(db, lote)
            finally:
                event.remove(engine, "before_cursor_execute", registrar)
            return sum(1 for s in sentencias if "pedido_compra_lineas_facturadas_ct" in s)

        assert _contar(tacticals) == _contar(tacticals[:1])


class TestNoLineAmount:
    """Owner 2026-12-29: "La línea no pide ningún monto. El monto se carga en cada producto de la factura, o en un grupo
    de productos." Only on a per-unit invoice line, and never on one where no product has an amount."""

    ITEMS = [{"item_id": 2964, "monto_unit": "3"}, {"item_id": 2270}]

    def _line(self, pedido: int, **cambios) -> dict:
        return _linea(
            pedido, **{"modo_monto": "por_unidad", "valor": None, "grupos": [], "items": self.ITEMS, **cambios}
        )

    def _create(self, db, engine, **cambios):
        return service.crear(db, _tactical("sell_in", [self._line(_pedido(engine), **cambios)]), USUARIO)

    def _stored(self, engine) -> list[tuple]:
        return _sql(
            engine,
            "SELECT b.monto_unit, i.item_id, i.monto_unit, i.sin_descuento FROM sell_in_bonos_marca b "
            "JOIN sell_in_bono_items i ON i.bono_id = b.id WHERE b.estado <> 'anulada' ORDER BY i.item_id",
        )

    def test_it_is_saved_and_read_back_without_an_amount(self, db, engine) -> None:
        tactical = self._create(db, engine)

        assert self._stored(engine) == [(None, 2270, None, False), (None, 2964, Decimal("3.00"), False)]
        [fila] = service.con_aprobadores(db, service.serializar(db, [tactical]))
        [linea] = TacticalOut.model_validate(fila).lineas
        assert (linea.modo_monto, linea.valor) == ("por_unidad", None)
        assert [(i.item_id, i.monto_unit) for i in linea.items] == [(2270, None), (2964, Decimal("3.00"))]

    def test_a_group_with_an_amount_is_enough(self, db, engine) -> None:
        self._create(
            db,
            engine,
            grupos=[{"nombre": "Teclados", "tipo": "por_unidad", "valor": "2"}],
            items=[{"item_id": 2964, "grupo": "Teclados"}, {"item_id": 2270}],
        )

        assert _sql(engine, "SELECT monto_unit FROM sell_in_bonos_marca") == [(None,)]

    @pytest.mark.parametrize("items", [[], [{"item_id": 2964}, {"item_id": 2270, "sin_descuento": True}]])
    def test_a_line_where_no_product_has_an_amount_is_refused(self, db, engine, items: list) -> None:
        with pytest.raises(
            service.TacticalError, match="^Línea 1: ningún producto de la factura tiene monto: cargá al menos uno$"
        ):
            self._create(db, engine, items=items)

        assert _sql(engine, "SELECT count(*) FROM sell_in_bonos_marca") == [(0,)]

    @pytest.mark.parametrize(
        "cambios",
        [
            {"modo_monto": "porcentaje"},
            {"modo_monto": "monto_total", "items": []},
            {"alcance": "marca", "marca": bw.TPLINK, "pedido_compra_id": None, "items": []},
        ],
    )
    def test_every_other_line_still_needs_its_amount(self, db, engine, cambios: dict) -> None:
        with pytest.raises(service.TacticalError, match="^Línea 1: falta el monto$"):
            self._create(db, engine, **cambios)

    def test_a_cap_or_name_edit_keeps_it_without_an_amount(self, db, engine) -> None:
        tactical = self._create(db, engine)
        antes = self._stored(engine)

        cambios = TacticalEditarIn(nombre="Otro nombre", lineas=[{"linea": 1, "tope_unidades": 8}])
        service.editar(db, tactical.id, cambios, USUARIO, hoy=HOY)

        assert self._stored(engine) == antes
        assert _sql(engine, "SELECT tope_unidades FROM sell_in_bonos_marca") == [(8,)]

    def test_saving_it_again_as_it_is_keeps_it_approved_and_an_amount_takes_it_back_to_pending(
        self, db, engine
    ) -> None:
        tactical = self._create(db, engine)
        service.aprobar(db, tactical.id, APROBADOR)
        pedido = service.serializar(db, [tactical])[0]["lineas"][0]["pedido_compra_id"]

        def save(**cambios) -> list[tuple]:
            data = _tactical("sell_in", [self._line(pedido, **cambios)], fecha_desde=None, fecha_hasta=None)
            service.reemplazar(db, tactical.id, data, USUARIO, hoy=HOY)
            return _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical.id}")

        assert save() == [("activo",)]
        assert save(items=[{"item_id": 2964, "monto_unit": "3"}, {"item_id": 2270, "monto_unit": "1"}]) == [
            ("pendiente",)
        ]

    def test_a_stored_line_with_its_amount_gives_the_same_when_saved_untouched(self, db, engine) -> None:
        tactical = self._create(db, engine, valor="1.25")
        service.aprobar(db, tactical.id, APROBADOR)
        pedido = service.serializar(db, [tactical])[0]["lineas"][0]["pedido_compra_id"]

        def amounts() -> list[tuple]:
            bonos.reconciliar(db, bono_ids=[b.id for b in db.query(SellInBonoMarca)])
            db.commit()
            return _sql(
                engine,
                "SELECT i.item_id, i.monto_asignado FROM sell_in_compra_items i "
                "JOIN sell_in_compras c ON c.id = i.compra_id WHERE c.estado = 'activa' ORDER BY i.item_id",
            )

        antes = amounts()
        assert antes == [(2270, Decimal("6.25")), (2964, Decimal("30.00"))]
        data = _tactical("sell_in", [self._line(pedido, valor="1.25")], fecha_desde=None, fecha_hasta=None)
        service.reemplazar(db, tactical.id, data, USUARIO, hoy=HOY)

        assert amounts() == antes
        assert _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical.id}") == [("activo",)]

    def test_the_order_reads_it_with_no_value(self, db, engine) -> None:
        self._create(db, engine)
        [(pedido,)] = _sql(engine, "SELECT pedido_id FROM sell_in_bonos_marca")

        [fila] = order_sell_ins.of_order(db, pedido)

        assert (fila.mode, fila.value, fila.amount) == ("por_unidad", None, None)

    def test_the_bonus_alone_follows_the_same_rule(self, db, engine) -> None:
        def bonus(**cambios) -> SellInBonoIn:
            return SellInBonoIn(
                **{
                    "alcance": "factura",
                    "pedido_id": pedido,
                    "tipo": "por_unidad",
                    "moneda": "USD",
                    "fecha_desde": date(2026, 10, 1),
                    "fecha_hasta": date(2026, 10, 31),
                    **cambios,
                }
            )

        pedido = _pedido(engine)
        with pytest.raises(bonos_crud.SellInBonoError, match="Ningún producto de la factura tiene monto"):
            bonos_crud.crear_bono(db, bonus(), USUARIO)
        db.rollback()
        with pytest.raises(bonos_crud.SellInBonoError, match="Falta el monto por unidad del bono"):
            bonos_crud.crear_bono(db, bonus(alcance="marca", marca=bw.TPLINK, pedido_id=None), USUARIO)
        db.rollback()

        bono = bonos_crud.crear_bono(db, bonus(items=self.ITEMS), USUARIO)
        # An edit that leaves the list out keeps it, so the bonus still has an amount.
        bonos_crud.editar_bono(db, bono.id, bonus(descripcion="Otra"), USUARIO)

        assert self._stored(engine) == [(None, 2270, None, False), (None, 2964, Decimal("3.00"), False)]
        with pytest.raises(bonos_crud.SellInBonoError, match="Ningún producto de la factura tiene monto"):
            bonos_crud.editar_bono(db, bono.id, bonus(grupos=[], items=[]), USUARIO)
