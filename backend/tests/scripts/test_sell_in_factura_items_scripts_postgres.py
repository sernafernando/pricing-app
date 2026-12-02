"""The two sell in factura items repair scripts (design §6, owner L3 "crea un script ... pero no lo ejecutemos"), on the
tactical world of `test_tacticals_postgres.py` with invented ids: a dry run writes nothing, `--apply` needs
`--confirmado`, writes through the services (audit, back to pending) after a JSON backup, and `--rollback` restores the
backed-up state."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.scripts import sell_in_factura_items_corcisa as corcisa
from app.scripts import sell_in_factura_items_l3350 as l3350
from app.scripts._sell_in_factura_items import RepairRechazado
from app.services import tacticals as service
from tests.services.sell._schema import throwaway_schema
from tests.services.sell_in import _bono_world as bw
from tests.services.test_tacticals_postgres import STUBS, TABLES, USUARIO, _install, _sql, _tactical

pytestmark = pytest.mark.postgres

APROBADOR = 8
L3350 = 7001


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("si_factura_items_scripts", TABLES, STUBS, after=_install) as engine:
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


def _foto(engine: Engine) -> dict:
    """Everything a run could write."""
    return {
        t: _sql(engine, f"SELECT count(*) FROM {t}")[0][0]
        for t in ("sell_in_bono_items", "sell_in_bono_grupos", "sell_in_bonos_marca", "sell_in_compras", "auditoria")
    } | {"estados": _sql(engine, "SELECT id, estado FROM tacticals ORDER BY id")}


class TestL3350:
    def _bono(self, db, engine, pedido: int) -> tuple[int, int]:
        linea = {"alcance": "factura", "pedido_compra_id": pedido, "modo_monto": "porcentaje", "valor": "7"}
        tactical = service.crear(db, _tactical("sell_in", [linea], moneda="USD"), USUARIO)
        service.aprobar(db, tactical.id, APROBADOR)
        [(bono,)] = _sql(engine, f"SELECT id FROM sell_in_bonos_marca WHERE tactical_id = {tactical.id}")
        return tactical.id, bono

    def _l3350(self, engine: Engine) -> int:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO productos_erp (item_id, codigo, descripcion, marca) "
                    "VALUES (:i, 'C11CJ67301', 'IMPRESORA EPSON L3350 MULTIFUNCION', 'EPSON')"
                ),
                {"i": L3350},
            )
        pedido = bw.pedido(engine, {2964: 10, L3350: 40}, date(2026, 11, 11))
        bw.set_importe(engine, pedido, 2964, "400.00", "USD")
        bw.set_importe(engine, pedido, L3350, "6000.00", "USD")
        return pedido

    def test_the_dry_run_plans_the_list_and_writes_nothing(self, db, engine) -> None:
        tactical, bono = self._bono(db, engine, self._l3350(engine))
        antes = _foto(engine)

        salida = l3350.run(engine, usuario_id=USUARIO, apply=False, bono_ids=(bono,))

        assert _foto(engine) == antes
        [plan] = salida["bonos"]
        assert plan["despues"]["items"] == [{"item_id": 2964}, {"item_id": L3350, "porcentaje": Decimal("8")}]
        assert [(f["item_id"], f["monto_antes"], f["monto_despues"]) for f in plan["items"]] == [
            (2964, Decimal("28.00"), Decimal("28.00")),
            (L3350, Decimal("420.00"), Decimal("480.00")),
        ]
        assert salida["resultado_simulado"] == [{"bono_id": bono, "estado": "pendiente"}]  # played, rolled back

    def test_apply_then_rollback_round_trips_through_the_bonus_edit(self, db, engine, tmp_path: Path) -> None:
        tactical, bono = self._bono(db, engine, self._l3350(engine))
        sin_factura = bw.pedido(engine, {}, None)  # Compras has not linked its invoice
        _, otro = self._bono(db, engine, sin_factura)

        salida = l3350.run(engine, usuario_id=USUARIO, apply=True, backup_dir=tmp_path, bono_ids=(bono, otro))

        assert salida["bonos"][1]["saltado"].startswith(f"La operación {sin_factura} todavía no tiene factura")
        assert _sql(engine, f"SELECT item_id, porcentaje FROM sell_in_bono_items WHERE bono_id = {bono}") == [
            (2964, None),
            (L3350, Decimal("8.0000")),
        ]
        assert _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical}") == [("pendiente",)]
        assert _sql(engine, "SELECT count(*) FROM auditoria WHERE tipo_accion = 'SELL_IN_BONO_EDITADO'") == [(1,)]
        backup = Path(salida["backup"])
        assert json.loads(backup.read_text())["bonos"][0]["antes"] == {"grupos": [], "items": []}

        l3350.rollback(engine, backup, usuario_id=USUARIO)

        assert _sql(engine, f"SELECT count(*) FROM sell_in_bono_items WHERE bono_id = {bono}") == [(0,)]
        assert _sql(engine, "SELECT count(*) FROM auditoria WHERE tipo_accion = 'SELL_IN_BONO_EDITADO'") == [(2,)]

    def test_an_invoice_without_the_l3350_is_refused_writing_nothing(self, db, engine) -> None:
        pedido = bw.pedido(engine, {2964: 10}, date(2026, 11, 11))
        _, bono = self._bono(db, engine, pedido)
        antes = _foto(engine)

        with pytest.raises(RepairRechazado, match="tiene 0 ítems L3350"):
            l3350.run(engine, usuario_id=USUARIO, apply=True, bono_ids=(bono,))

        assert _foto(engine) == antes

    def test_apply_or_rollback_without_the_confirmation_flag_is_refused(self) -> None:
        for argv in (["--usuario-id", "1", "--apply"], ["--usuario-id", "1", "--rollback", "x.json"]):
            with pytest.raises(SystemExit) as salida:
                l3350.main(argv)
            assert salida.value.code == 2


class TestCorcisa:
    def _tactical(self, db, engine) -> tuple[int, int]:
        pedido = bw.pedido(engine, {2964: 10, 2270: 5, 950: 4}, date(2026, 11, 11), moneda="ARS")
        for item_id, neto in ((2964, "400000.00"), (2270, "100000.00"), (950, "40000.00")):
            bw.set_importe(engine, pedido, item_id, neto, "ARS")
        lineas = [
            {"alcance": "productos", "item_ids": [i], "modo_monto": "porcentaje", "valor": v}
            for i, v in ((2964, "5"), (2270, "7.3"), (950, "5"))
        ]
        tactical = service.crear(db, _tactical("sell_in", lineas), USUARIO)
        service.aprobar(db, tactical.id, APROBADOR)
        return tactical.id, pedido

    def _vivos(self, engine: Engine, tactical: int) -> list[tuple]:
        return _sql(
            engine,
            f"SELECT alcance, base, porcentaje FROM sell_in_bonos_marca WHERE tactical_id = {tactical} "
            "AND estado <> 'anulada' ORDER BY alcance, porcentaje",
        )

    def test_the_dry_run_plans_one_invoice_line_and_writes_nothing(self, db, engine) -> None:
        tactical, pedido = self._tactical(db, engine)
        antes = _foto(engine)

        salida = corcisa.run(engine, usuario_id=USUARIO, apply=False, tactical_id=tactical, pedido_id=pedido)

        assert _foto(engine) == antes
        assert salida["valor_linea"] == Decimal("5")
        [linea] = salida["despues"]["lineas"]
        assert (linea["alcance"], linea["pedido_compra_id"], linea["items"]) == (
            "factura",
            pedido,
            [
                {"item_id": 950, "porcentaje": None, "monto_unit": None, "grupo": None, "sin_descuento": False},
                {"item_id": 2270, "porcentaje": "7.3000", "monto_unit": None, "grupo": None, "sin_descuento": False},
                {"item_id": 2964, "porcentaje": None, "monto_unit": None, "grupo": None, "sin_descuento": False},
            ],
        )
        assert [(f["item_id"], f["monto_esperado"]) for f in salida["items"]] == [
            (950, Decimal("2000.00")),
            (2270, Decimal("7300.00")),
            (2964, Decimal("20000.00")),
        ]
        assert len(salida["bonos_a_anular"]) == 3
        assert salida["resultado_simulado"]["estado"] == "pendiente"

    def test_the_plan_reports_invoiced_items_the_list_would_leave_without_discount(self, db, engine) -> None:
        """#2424 verify advisory: an invoiced item with no cost bonus is off the list, so it would get nothing (Q4)."""
        pedido = bw.pedido(engine, {2964: 10, 950: 4}, date(2026, 11, 11), moneda="ARS")
        for item_id, neto in ((2964, "400000.00"), (950, "40000.00")):
            bw.set_importe(engine, pedido, item_id, neto, "ARS")
        lineas = [{"alcance": "productos", "item_ids": [2964], "modo_monto": "porcentaje", "valor": "5"}]
        tactical = service.crear(db, _tactical("sell_in", lineas), USUARIO)

        salida = corcisa.run(engine, usuario_id=USUARIO, apply=False, tactical_id=tactical.id, pedido_id=pedido)

        assert salida["sin_cargar"] == [950]

    def test_apply_then_rollback_round_trips_through_the_tactical_full_edit(self, db, engine, tmp_path: Path) -> None:
        tactical, pedido = self._tactical(db, engine)

        salida = corcisa.run(
            engine, usuario_id=USUARIO, apply=True, backup_dir=tmp_path, tactical_id=tactical, pedido_id=pedido
        )

        assert self._vivos(engine, tactical) == [("factura", "factura", Decimal("5.00"))]
        assert _sql(
            engine,
            "SELECT i.item_id, i.porcentaje FROM sell_in_bono_items i JOIN sell_in_bonos_marca b ON b.id = i.bono_id "
            "WHERE b.alcance = 'factura' ORDER BY i.item_id",
        ) == [
            (950, None),
            (2270, Decimal("7.3000")),
            (2964, None),
        ]
        assert _sql(engine, f"SELECT estado FROM tacticals WHERE id = {tactical}") == [("pendiente",)]

        corcisa.rollback(engine, Path(salida["backup"]), usuario_id=USUARIO)

        assert self._vivos(engine, tactical) == [
            ("modelos", "costo_venta", Decimal("5.00")),
            ("modelos", "costo_venta", Decimal("5.00")),
            ("modelos", "costo_venta", Decimal("7.30")),
        ]

    def test_a_tactical_with_another_kind_of_line_is_refused(self, db, engine) -> None:
        tactical, pedido = self._tactical(db, engine)
        marca = {"alcance": "marca", "marca": bw.TPLINK, "modo_monto": "porcentaje", "valor": "3"}
        service.reemplazar(db, tactical, _tactical("sell_in", [marca]), USUARIO)
        antes = _foto(engine)

        with pytest.raises(RepairRechazado, match="no es solo de bonos por % de un modelo"):
            corcisa.run(engine, usuario_id=USUARIO, apply=True, tactical_id=tactical, pedido_id=pedido)

        assert _foto(engine) == antes
