"""Live-GBP study §8, same root cause as slice 1 (`test_agregar_metricas_fuera_combos_postgres`): the Tienda Nube
aggregator (`agregar_metricas_tienda_nube`) and the live listings (`GET /ventas-fuera-ml`, `GET /ventas-tienda-nube`)
turn GBP lines into rows with the shared rule (`ventas_fuera_gbp.lineas`): a combo is ONE row at the combo price,
every other line a row at its own qty x price.

`tb_item_transactions.it_isassociationgroup` is a Boolean in prod: grouping by it put every line of a document on the
same side into one "group", so a $0 line got the whole document's priced total (prod ct 810317: a=False, g=False) and
two combos of one document each got both prices. Invented data; the world (products, costo SI, combos) is the one of
`test_metricas_fuera_tn_costo_si_postgres`.
"""

from __future__ import annotations

import itertools
from datetime import datetime
from decimal import Decimal
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints import ventas_fuera_ml as ep_fuera

# `.__wrapped__`: the Tienda Nube readers without their ventas_tn.ver_ganancia blanking (tested over HTTP in
# tests/services/metricas_ml_legacy/test_endpoints_http_postgres.py).
from app.api.endpoints import ventas_tienda_nube as ep_tn
from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.scripts import agregar_metricas_tienda_nube as cron_tn
from tests.scripts.test_metricas_fuera_tn_costo_si_postgres import (
    COMBO,
    D,
    DF_FUERA,
    DF_TN,
    MOUSE,
    MOUSE_ARS,
    NB,
    NB_ARS,
    STUBS,
    TABLAS,
    _mundo,
    _run,
)
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

DIA = datetime(2026, 10, 5)
DESDE, HASTA = "2026-10-01", "2026-10-31"
CENT = Decimal("0.01")
_ids = itertools.count(7_000_001)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("tn_vivo_combos", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    _mundo(engine)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE tb_item_transactions, tb_commercial_transactions, tb_item, productos_erp, tipo_cambio,"
                " tb_item_cost_list_history, costo_si_pasos, combo_componentes, ventas_fuera_ml_metricas,"
                " ventas_tienda_nube_metricas, tb_cur_exch_history, tb_item_transaction_details"
            )
        )


def _venta(engine: Engine, df_id: int, lineas: list[dict], sd_id: int = 1) -> tuple[int, list[int]]:
    """One GBP document of `DIA` with `lineas` (`item`, `origen`, `qty`, `precio`, `grupo`, `asoc`, `orden`,
    `costo_gbp` = `it_priceofcost`); its ct and it_transactions."""
    ct = next(_ids)
    _run(
        engine,
        "INSERT INTO tb_commercial_transactions (comp_id, bra_id, ct_transaction, ct_date, cust_id, sm_id, df_id, sd_id,"
        " ct_docnumber) VALUES (1, 1, :ct, :d, 500, 50, :df, :sd, 'A-0001')",
        ct=ct,
        d=DIA,
        df=df_id,
        sd=sd_id,
    )
    ids = []
    for n, ln in enumerate(lineas, start=1):
        it = next(_ids)
        _run(
            engine,
            "INSERT INTO tb_item_transactions (comp_id, bra_id, it_transaction, ct_transaction, item_id, it_item_id_origin,"
            " it_qty, it_price, it_isassociationgroup, it_isassociation, it_order, it_priceofcost)"
            " VALUES (1, 1, :it, :ct, :i, :origen, :q, :p, :g, :a, :o, :pc)",
            it=it,
            ct=ct,
            i=ln.get("item"),
            origen=ln.get("origen"),
            q=Decimal(ln.get("qty", "1")),
            p=Decimal(ln.get("precio", "100000")),
            g=ln.get("grupo", False),
            a=ln.get("asoc", False),
            o=ln.get("orden", n),
            pc=None if ln.get("costo_gbp") is None else Decimal(ln["costo_gbp"]),
        )
        ids.append(it)
    return ct, ids


def _combo_gbp(combo: Optional[int], partes: list[tuple[int, str, str]], qty: str = "1") -> list[dict]:
    """A combo as GBP stores it in prod: its own line (group, `item_id` NULL, the combo in `it_item_id_origin`, price 0,
    GBP cost 0) followed by its components (`(item, qty, price)`), each with a GBP cost."""
    cabecera = {"origen": combo, "qty": qty, "precio": "0", "grupo": True, "asoc": True, "costo_gbp": "0"}
    return [cabecera] + [
        {"origen": i, "qty": q, "precio": p, "grupo": True, "asoc": True, "costo_gbp": "100"} for i, q, p in partes
    ]


# The combo priced on one line (the notebook), the mouse at $0 inside the combo.
COMBO_UNA_LINEA = [(NB, "1", "30000"), (MOUSE, "2", "0")]
# Prod ct 810317: a notebook plus a free mouse, both outside any group (a=False, g=False).
REGALO = [{"item": NB, "precio": "3000000"}, {"item": MOUSE, "precio": "0"}]


def _guardar_tn(db: Session) -> None:
    cron_tn.process_and_insert(db, cron_tn.obtener_ventas_tienda_nube(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59"))


def _filas_tn(db: Session, ct: int) -> list:
    return db.execute(
        text(
            "SELECT it_transaction, item_id, cantidad, monto_unitario, monto_total, costo_unitario, costo_total,"
            " comision_monto, ganancia, markup_porcentaje, signo, es_combo, combo_group_id"
            " FROM ventas_tienda_nube_metricas WHERE ct_transaction = :ct ORDER BY it_transaction"
        ),
        {"ct": ct},
    ).all()


# --- Tienda Nube aggregator ---


def test_tn_a_combo_priced_on_one_line_is_one_row_at_the_combo_price_with_the_combo_item(
    engine: Engine, db: Session
) -> None:
    ct, (cab, *_) = _venta(engine, DF_TN, _combo_gbp(COMBO, COMBO_UNA_LINEA))

    _guardar_tn(db)

    ((fila),) = _filas_tn(db, ct)
    assert (fila.it_transaction, fila.item_id, fila.cantidad) == (cab, COMBO, Decimal("1"))
    assert (fila.monto_unitario, fila.monto_total) == (Decimal("30000"), Decimal("30000"))
    assert fila.costo_total == ((NB_ARS + 2 * MOUSE_ARS) * D).quantize(CENT)
    assert (fila.es_combo, fila.combo_group_id) == (True, cab)


def test_tn_a_zero_price_line_outside_any_combo_stays_zero_and_is_not_inflated(engine: Engine, db: Session) -> None:
    """Prod ct 810317 shape: the old aggregator stored the mouse at the notebook's price (Σ of the `false` side)."""
    ct, (nb, mouse) = _venta(engine, DF_TN, REGALO)

    _guardar_tn(db)

    filas = {f.it_transaction: f for f in _filas_tn(db, ct)}
    assert (filas[nb].monto_total, filas[mouse].monto_total) == (Decimal("3000000"), Decimal("0"))
    assert filas[mouse].costo_total == (MOUSE_ARS * D).quantize(CENT)  # its own cost: the gift costs
    assert (filas[mouse].es_combo, filas[mouse].combo_group_id) == (False, None)
    assert sum(f.monto_total for f in filas.values()) == Decimal("3000000")


def test_tn_a_line_with_no_product_has_an_unknown_cost_never_zero(engine: Engine, db: Session) -> None:
    """Owner: never a cost of 0 for an unknown cost. An item-less line (a note, or a product typed by hand) has no
    costo SI: stored NULL, with no ganancia or markup."""
    ct, (nb, a_mano) = _venta(engine, DF_TN, [{"item": NB, "precio": "1000"}, {"item": None, "precio": "5000"}])

    _guardar_tn(db)

    filas = {f.it_transaction: f for f in _filas_tn(db, ct)}
    assert filas[nb].costo_total == (NB_ARS * D).quantize(CENT)
    fila = filas[a_mano]
    assert (fila.costo_unitario, fila.costo_total, fila.ganancia, fila.markup_porcentaje) == (None, None, None, None)


def test_tn_two_combos_of_one_document_are_two_rows_each_at_its_own_price(engine: Engine, db: Session) -> None:
    ct, ids = _venta(engine, DF_TN, _combo_gbp(COMBO, COMBO_UNA_LINEA) + _combo_gbp(None, [(NB, "1", "12000")]))

    _guardar_tn(db)

    assert [(f.it_transaction, f.monto_total) for f in _filas_tn(db, ct)] == [
        (ids[0], Decimal("30000")),
        (ids[3], Decimal("12000")),
    ]


def test_tn_a_plain_document_is_written_exactly_as_before(engine: Engine, db: Session) -> None:
    """No combo, no $0 line: every line is its own row with the amounts, costo SI and commission it always had."""
    ct, (nb, mouse) = _venta(
        engine, DF_TN, [{"item": NB, "qty": "2", "precio": "15000.5"}, {"item": MOUSE, "precio": "8000"}]
    )

    _guardar_tn(db)

    nb_u, mouse_u = NB_ARS * D, MOUSE_ARS * D
    com_nb, com_mouse = Decimal("300.01"), Decimal("80.00")  # 1% default commission (no pricing constants)
    assert [tuple(f) for f in _filas_tn(db, ct)] == [
        (
            nb,
            NB,
            Decimal("2"),
            Decimal("15000.50"),
            Decimal("30001.00"),
            nb_u,
            (nb_u * 2).quantize(CENT),
            com_nb,
            (Decimal("30001") - nb_u * 2 - Decimal("300.01")).quantize(CENT),
            ((Decimal("30001") / (nb_u * 2 + Decimal("300.01")) - 1) * 100).quantize(CENT),
            1,
            False,
            None,
        ),
        (
            mouse,
            MOUSE,
            Decimal("1"),
            Decimal("8000.00"),
            Decimal("8000.00"),
            mouse_u,
            mouse_u.quantize(CENT),
            com_mouse,
            (Decimal("8000") - mouse_u - Decimal("80")).quantize(CENT),
            ((Decimal("8000") / (mouse_u + Decimal("80")) - 1) * 100).quantize(CENT),
            1,
            False,
            None,
        ),
    ]


# --- Live listings: the same rows and amounts as the stored metrics ---


def _listado(db: Session, endpoint, **kw) -> list[dict]:
    args = dict(
        from_date=DESDE,
        to_date=HASTA,
        sucursal=None,
        vendedor=None,
        marca=None,
        cliente=None,
        limit=1000,
        offset=0,
        db=db,
        current_user={},
    )
    args.update(kw)
    if endpoint is ep_fuera:
        # every seller and every figure (metricas-vendedor-scope S2 and S3 have their own tests)
        args.update(sm_alcance=None, ocultas=frozenset())
    filas = (ep_fuera.get_ventas_fuera_ml if endpoint is ep_fuera else ep_tn.get_ventas_tienda_nube.__wrapped__)(**args)
    return [f if isinstance(f, dict) else f.model_dump() for f in filas]


def _guardado(db: Session, endpoint) -> dict[int, Decimal]:
    """The stored metrics of the endpoint's channel, written by its aggregator: {it_transaction: signed amount}."""
    if endpoint is ep_fuera:
        cron_fuera.agregar(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59")
        tabla = "ventas_fuera_ml_metricas"
    else:
        _guardar_tn(db)
        tabla = "ventas_tienda_nube_metricas"
    return {
        it: monto for it, monto in db.execute(text(f"SELECT it_transaction, monto_total * signo FROM {tabla}")).all()
    }


LISTADOS = [pytest.param(ep_fuera, DF_FUERA, id="fuera"), pytest.param(ep_tn, DF_TN, id="tienda_nube")]


@pytest.mark.parametrize("endpoint,df_id", LISTADOS)
def test_live_listing_shows_the_same_rows_and_amounts_as_the_stored_metrics(
    engine: Engine, db: Session, endpoint, df_id
) -> None:
    _, (cab, *_) = _venta(engine, df_id, _combo_gbp(COMBO, COMBO_UNA_LINEA))
    _, (nb, mouse) = _venta(engine, df_id, REGALO)
    _, dos = _venta(engine, df_id, _combo_gbp(COMBO, COMBO_UNA_LINEA) + _combo_gbp(None, [(NB, "1", "12000")]))
    _, (nc, *_) = _venta(engine, df_id, _combo_gbp(COMBO, COMBO_UNA_LINEA), sd_id=3)

    vivo = {f["id_operacion"]: Decimal(str(f["precio_final_sin_iva"])) for f in _listado(db, endpoint)}

    assert vivo == {
        cab: Decimal("30000"),
        nb: Decimal("3000000"),
        mouse: Decimal("0"),
        dos[0]: Decimal("30000"),
        dos[3]: Decimal("12000"),
        nc: Decimal("-30000"),
    }
    assert {i: m.quantize(CENT) for i, m in vivo.items()} == _guardado(db, endpoint)


@pytest.mark.parametrize("endpoint,df_id", LISTADOS)
def test_live_listing_a_combo_row_carries_its_item_unit_price_and_components_cost(
    engine: Engine, db: Session, endpoint, df_id
) -> None:
    _, (cab, *_) = _venta(engine, df_id, _combo_gbp(COMBO, [(NB, "2", "30000"), (MOUSE, "4", "0")], qty="2"))

    ((fila),) = _listado(db, endpoint)

    costo = (2 * NB_ARS + 4 * MOUSE_ARS) * D
    assert (fila["id_operacion"], fila["codigo_item"], Decimal(str(fila["cantidad"]))) == (cab, f"C{COMBO}", 2)
    assert Decimal(str(fila["precio_unitario_sin_iva"])) == Decimal("30000")
    assert Decimal(str(fila["costo_pesos_sin_iva"])) == costo
    assert Decimal(str(fila["markup"])) == pytest.approx(Decimal("60000") / costo - 1)


@pytest.mark.parametrize("endpoint,df_id", LISTADOS)
def test_live_listing_pages_by_rows_not_by_lines(engine: Engine, db: Session, endpoint, df_id) -> None:
    """A combo's components are not rows: a page of one row is the whole combo, the next one the next document."""
    _, (cab, *_) = _venta(engine, df_id, _combo_gbp(COMBO, COMBO_UNA_LINEA))
    _, (nb,) = _venta(engine, df_id, [{"item": NB, "precio": "1000"}])

    primera = _listado(db, endpoint, limit=1, offset=0)
    segunda = _listado(db, endpoint, limit=1, offset=1)

    assert [(f["id_operacion"], Decimal(str(f["precio_final_sin_iva"]))) for f in primera + segunda] == [
        (cab, Decimal("30000")),
        (nb, Decimal("1000")),
    ]


@pytest.mark.parametrize("endpoint,df_id", LISTADOS)
def test_live_listing_a_plain_document_is_shown_exactly_as_before(engine: Engine, db: Session, endpoint, df_id) -> None:
    _, (nb, mouse) = _venta(
        engine, df_id, [{"item": NB, "qty": "2", "precio": "15000.5"}, {"item": MOUSE, "precio": "8000"}]
    )

    filas = {f["id_operacion"]: f for f in _listado(db, endpoint)}

    def vista(f: dict) -> tuple:
        return tuple(
            None if f[k] is None else Decimal(str(f[k]))
            for k in (
                "cantidad",
                "precio_unitario_sin_iva",
                "iva_porcentaje",
                "precio_final_sin_iva",
                "monto_iva",
                "precio_final_con_iva",
                "costo_pesos_sin_iva",
                "markup",
            )
        )

    nb_c, mouse_c = NB_ARS * D * 2, MOUSE_ARS * D
    assert vista(filas[nb]) == (
        Decimal("2"),
        Decimal("15000.5"),
        Decimal("21"),
        Decimal("30001"),
        Decimal("6300.21"),
        Decimal("36301.21"),
        nb_c,
        pytest.approx(Decimal("30001") / nb_c - 1),
    )
    assert vista(filas[mouse]) == (
        Decimal("1"),
        Decimal("8000"),
        Decimal("21"),
        Decimal("8000"),
        Decimal("1680"),
        Decimal("9680"),
        mouse_c,
        pytest.approx(Decimal("8000") / mouse_c - 1),
    )
    assert (filas[nb]["codigo_item"], filas[mouse]["codigo_item"]) == (f"C{NB}", f"C{MOUSE}")
