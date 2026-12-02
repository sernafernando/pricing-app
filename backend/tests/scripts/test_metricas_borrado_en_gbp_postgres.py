"""ML metrics queries read the sale order's price list (`tsoh.prli_id`) through a LEFT JOIN on `mlo_id`; a header
flagged as gone from GBP (`soh_borrado_en_gbp_at`) joins as if `sync_archived_orders` had deleted it: the price list
falls back to the publication's, and the sale itself is still produced. One test per query: the incremental and local
crons, the TP-Link aggregation, /ventas-ml/operaciones-con-metricas and its Excel export.

The sale order scripts too: the superseded backfill does not read a flagged order (deleted orders were never
processed), and the legacy header sync clears the flag of an order GBP returned. Invented data."""

from __future__ import annotations

import asyncio
import io
from datetime import datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints import ventas_ml
from app.models.sale_order_detail import SaleOrderDetail
from app.models.sale_order_header import SaleOrderHeader
from app.scripts import backfill_sale_order_superseded as backfill
from app.scripts import agregar_metricas_ml_incremental as incremental
from app.scripts import agregar_metricas_ml_local as local
from app.scripts._tplink_metricas_core import build_aggregation_sql
from app.scripts.sync_sale_order_header import sync_sale_order_header
from tests.services.metricas_ml_legacy import _world as w
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

ITEM = 6301
MLP = 930001
STORE = 2645
LISTA_PEDIDO, LISTA_PUBLICACION = 13, 4
DESDE, HASTA = datetime(2026, 10, 1), datetime(2026, 10, 31, 23, 59, 59)
FLAG = datetime(2026, 11, 30, 3, 0)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with w.world("metricas_borrado_gbp") as engine:
        yield engine


@pytest.fixture(autouse=True)
def _clean(engine: Engine) -> Iterator[None]:
    yield
    w.clean(engine)


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine)() as session:
        yield session


def _venta_con_pedido(engine: Engine, soh_id: int, flagged: bool) -> int:
    """An ML sale of the publication (list 4) whose ERP sale order carries list 13."""
    mlo_id = w.venta_ml(engine, ITEM, datetime(2026, 10, 5, 15))
    w.run(engine, "UPDATE tb_mercadolibre_orders_detail SET mlp_id = :p WHERE mlo_id = :o", p=MLP, o=mlo_id)
    w.run(
        engine,
        "INSERT INTO tb_sale_order_header (comp_id, bra_id, soh_id, mlo_id, prli_id, soh_borrado_en_gbp_at)"
        " VALUES (1, 1, :s, :o, :l, :flag)",
        s=soh_id,
        o=mlo_id,
        l=LISTA_PEDIDO,
        flag=FLAG if flagged else None,
    )
    return mlo_id


@pytest.fixture()
def ventas(engine: Engine) -> dict[str, int]:
    w.producto(engine, ITEM, costo="30")
    w.run(
        engine,
        "INSERT INTO tb_mercadolibre_items_publicados (comp_id, mlp_id, prli_id, mlp_official_store_id)"
        " VALUES (1, :p, :l, :s)",
        p=MLP,
        l=LISTA_PUBLICACION,
        s=STORE,
    )
    return {
        "presente": _venta_con_pedido(engine, 940001, flagged=False),
        "borrado": _venta_con_pedido(engine, 940002, flagged=True),
    }


def _listas(filas, clave: str = "id_operacion") -> dict[int, int]:
    return {f[clave]: f["pricelist_id"] for f in filas}


@pytest.mark.parametrize("modulo", [incremental, local], ids=["incremental", "local"])
def test_cron_query_ignores_the_price_list_of_a_flagged_order(modulo, db: Session, ventas: dict[str, int]) -> None:
    filas = [dict(f._mapping) for f in modulo.calcular_metricas_locales(db, DESDE, HASTA)]

    assert _listas(filas) == {ventas["presente"]: LISTA_PEDIDO, ventas["borrado"]: LISTA_PUBLICACION}


def test_tplink_aggregation_ignores_the_price_list_of_a_flagged_order(db: Session, ventas: dict[str, int]) -> None:
    filas = [
        dict(f._mapping)
        for f in db.execute(
            build_aggregation_sql(),
            {"from_ts": DESDE, "to_ts": HASTA, "coslis_id": 8, "store_ids": [STORE]},
        )
    ]

    assert len(filas) == 2
    assert _listas(filas) == {ventas["presente"]: LISTA_PEDIDO, ventas["borrado"]: LISTA_PUBLICACION}


def test_operaciones_con_metricas_ignores_the_price_list_of_a_flagged_order(
    db: Session, ventas: dict[str, int]
) -> None:
    filas = ventas_ml.fetch_operaciones_con_metricas(db, from_date="2026-10-01", to_date="2026-10-31")

    assert _listas(filas) == {ventas["presente"]: LISTA_PEDIDO, ventas["borrado"]: LISTA_PUBLICACION}


async def _leer(respuesta) -> bytes:
    return b"".join([chunk async for chunk in respuesta.body_iterator])


def test_export_ignores_the_price_list_of_a_flagged_order(
    db: Session, ventas: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    from openpyxl import load_workbook

    monkeypatch.setattr(ventas_ml, "get_pares_marca_cat_usuario_ventas", lambda *_: None)

    respuesta = ventas_ml.exportar_operaciones(
        from_date="2026-10-01",
        to_date="2026-10-31",
        marcas=None,
        categorias=None,
        tiendas_oficiales=None,
        pm_ids=None,
        db=db,
        current_user=None,
    )

    hoja = load_workbook(io.BytesIO(asyncio.run(_leer(respuesta)))).active
    assert hoja.cell(row=1, column=11).value is not None
    listas = {hoja.cell(row=r, column=1).value: hoja.cell(row=r, column=11).value for r in range(2, hoja.max_row + 1)}
    assert listas == {ventas["presente"]: LISTA_PEDIDO, ventas["borrado"]: LISTA_PUBLICACION}


# ── Sale order scripts: the superseded backfill and the legacy header sync ─────────────────────────────────────────

BRA = 7
PRESENTE, BORRADO = 950001, 950002


@pytest.fixture()
def pedidos_engine() -> Iterator[Engine]:
    with throwaway_schema("soh_borrado_scripts", [SaleOrderHeader.__table__, SaleOrderDetail.__table__]) as eng:
        yield eng


def _pedido(db: Session, soh_id: int, flagged: bool) -> None:
    db.add(
        SaleOrderHeader(
            comp_id=1,
            bra_id=BRA,
            soh_id=soh_id,
            soh_total=Decimal("221"),
            ssos_id=20,
            soh_borrado_en_gbp_at=FLAG if flagged else None,
        )
    )
    db.add(SaleOrderDetail(comp_id=1, bra_id=BRA, soh_id=soh_id, sod_id=1, item_id=11, sod_qty=1, sod_price=100))


def test_superseded_backfill_does_not_read_a_flagged_order(
    pedidos_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backfill walks the open orders of the mirror: a flagged order is not one, as when it was deleted."""
    Session_ = sessionmaker(bind=pedidos_engine)
    with Session_() as session:
        _pedido(session, PRESENTE, flagged=False)
        _pedido(session, BORRADO, flagged=True)
        session.commit()
    leidos: list[tuple[int, int]] = []

    async def fake_read(bra_id: int, soh_id: int) -> list[dict]:
        leidos.append((bra_id, soh_id))
        return []

    monkeypatch.setattr(backfill, "SessionLocal", Session_)
    monkeypatch.setattr(backfill, "fetch_order_detail", fake_read)

    assert backfill.main(["--sleep", "0"]) == 0

    assert leidos == [(BRA, PRESENTE)]


def test_legacy_header_sync_clears_the_flag_of_an_order_gbp_returns(pedidos_engine: Engine) -> None:
    """GBP returned the order again: it is present, like the scheduled sync does; a header it did not return keeps
    its flag."""
    with sessionmaker(bind=pedidos_engine)() as session:
        _pedido(session, PRESENTE, flagged=True)
        _pedido(session, BORRADO, flagged=True)
        session.commit()

        assert sync_sale_order_header(session, [{"comp_id": 1, "bra_id": BRA, "soh_id": PRESENTE}]) == (0, 1, 0)

    with sessionmaker(bind=pedidos_engine)() as session:
        flags = dict(session.query(SaleOrderHeader.soh_id, SaleOrderHeader.soh_borrado_en_gbp_at).all())
    assert flags == {PRESENTE: None, BORRADO: FLAG}
