"""Live-GBP study §8, slice 1: the Ventas por fuera aggregator (`agregar_metricas_fuera_ml`) writes a combo as ONE row
at the combo price, shown as the combo item, and every other line as a row at its own qty x price.

Owner (L0212-gbp-9 f): "una sola línea. ya hablamos que los combos son entidades a la hora de la venta." The bug it
fixes (prod ct 810317): a $0 line outside any combo got the sum of the document's priced lines, so the document
showed extra items and a multiple of its amount. Invented data; the world (products, costo SI, combos) is the one of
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
from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.services.ventas_fuera_gbp.guardia import Descuadre
from tests.scripts.test_metricas_fuera_tn_costo_si_postgres import (
    COMBO,
    D,
    DF_FUERA,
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
DESDE, HASTA = "2026-10-01 00:00:00", "2026-10-31 23:59:59"
CENT = Decimal("0.01")
_ids = itertools.count(8_000_001)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_combos", TABLAS, STUBS) as engine:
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
                " tb_cur_exch_history, tb_item_transaction_details"
            )
        )


def _venta(engine: Engine, lineas: list[dict], sd_id: int = 1) -> tuple[int, list[int]]:
    """One por fuera GBP document of `DIA` with `lineas` (`item`, `origen`, `qty`, `precio`, `grupo`, `asoc`,
    `orden`, `costo_gbp` = `it_priceofcost`, `desc` = the line's free-text description); its ct and it_transactions."""
    ct = next(_ids)
    _run(
        engine,
        "INSERT INTO tb_commercial_transactions (comp_id, bra_id, ct_transaction, ct_date, cust_id, sm_id, df_id, sd_id,"
        " ct_docnumber) VALUES (1, 1, :ct, :d, 500, 50, :df, :sd, 'A-0001')",
        ct=ct,
        d=DIA,
        df=DF_FUERA,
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
        if ln.get("desc"):
            _run(
                engine,
                "INSERT INTO tb_item_transaction_details (comp_id, bra_id, it_transaction, itm_desc)"
                " VALUES (1, 1, :it, :d)",
                it=it,
                d=ln["desc"],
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


def _filas(db: Session, ct: int) -> list:
    return db.execute(
        text(
            "SELECT it_transaction, item_id, cantidad, monto_unitario, monto_total, costo_unitario, costo_total,"
            " ganancia, signo, es_combo, combo_group_id FROM ventas_fuera_ml_metricas WHERE ct_transaction = :ct"
            " ORDER BY it_transaction"
        ),
        {"ct": ct},
    ).all()


def test_a_combo_is_written_as_one_row_at_the_combo_price_with_the_combo_item_and_its_cost(
    engine: Engine, db: Session
) -> None:
    ct, (cab, nb, mouse) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))

    cron_fuera.agregar(db, DESDE, HASTA)

    ((it, item, qty, unit, monto, costo_u, costo, ganancia, signo, es_combo, grupo),) = _filas(db, ct)
    assert (it, item, qty) == (cab, COMBO, Decimal("1"))
    assert (unit, monto) == (Decimal("30000"), Decimal("30000"))
    costo_combo = ((NB_ARS + 2 * MOUSE_ARS) * D).quantize(CENT)  # the components' costo SI, Costo D on top
    assert (costo, costo_u.quantize(CENT)) == (costo_combo, costo_combo)
    assert ganancia == Decimal("30000") - costo_combo
    assert (signo, es_combo, grupo) == (1, True, cab)


def test_two_combos_of_one_document_are_two_rows_each_at_its_own_price(engine: Engine, db: Session) -> None:
    ct, ids = _venta(
        engine,
        _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]) + _combo_gbp(None, [(NB, "1", "12000")]),
    )

    cron_fuera.agregar(db, DESDE, HASTA)

    assert [(f.it_transaction, f.monto_total) for f in _filas(db, ct)] == [
        (ids[0], Decimal("30000")),
        (ids[3], Decimal("12000")),
    ]


def test_a_zero_price_line_outside_any_combo_stays_zero_and_is_not_inflated(engine: Engine, db: Session) -> None:
    """Prod ct 810317: a notebook plus a free mouse; the old aggregator stored the mouse at the notebook's price."""
    ct, (nb, mouse) = _venta(engine, [{"item": NB, "precio": "3000000"}, {"item": MOUSE, "precio": "0"}])

    cron_fuera.agregar(db, DESDE, HASTA)

    filas = {f.it_transaction: f for f in _filas(db, ct)}
    assert (filas[nb].monto_total, filas[mouse].monto_total) == (Decimal("3000000"), Decimal("0"))
    assert filas[mouse].costo_total == (MOUSE_ARS * D).quantize(CENT)  # its own cost: the gift costs
    assert (filas[mouse].es_combo, filas[mouse].combo_group_id) == (False, None)
    assert sum(f.monto_total for f in filas.values()) == Decimal("3000000")


def test_a_plain_line_between_a_combo_and_its_components_is_its_own_row(engine: Engine, db: Session) -> None:
    """Prod ct 588953: an item-less line (not in the group) sits inside the combo block; the old filter dropped it."""
    lineas = _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")])
    lineas.insert(1, {"item": None, "precio": "5000", "asoc": True, "desc": "Producto armado a mano"})
    ct, (cab, suelta, *_) = _venta(engine, lineas)

    cron_fuera.agregar(db, DESDE, HASTA)

    assert [(f.it_transaction, f.item_id, f.monto_total) for f in _filas(db, ct)] == [
        (cab, COMBO, Decimal("30000")),
        (suelta, None, Decimal("5000")),
    ]


def test_a_line_with_no_product_has_an_unknown_cost_never_zero(engine: Engine, db: Session) -> None:
    """Owner: never a cost of 0 for an unknown cost. Prod ct 659109 shape: 8 units of a product plus an item-less $0
    note line ("ORDEN DE COMPRA ..."); prod ct 653090: an item-less line with a price (a product typed by hand). No
    product, no costo SI: the cost is unknown (NULL, "sin costo"), so there is no ganancia or markup either."""
    ct, (nb, nota, a_mano) = _venta(
        engine,
        [
            {"item": NB, "qty": "8", "precio": "1000"},
            {"item": None, "precio": "0", "desc": "ORDEN DE COMPRA N 1234"},
            {"item": None, "precio": "5000", "desc": "Monitor armado a mano"},
        ],
    )

    cron_fuera.agregar(db, DESDE, HASTA)

    filas = {f.it_transaction: f for f in _filas(db, ct)}
    assert filas[nb].costo_total == (NB_ARS * D * 8).quantize(CENT)
    for it in (nota, a_mano):
        assert (filas[it].costo_unitario, filas[it].costo_total, filas[it].ganancia) == (None, None, None)
    assert (
        db.execute(
            text(
                "SELECT count(*) FROM ventas_fuera_ml_metricas WHERE ct_transaction = :c AND markup_porcentaje IS NULL"
            ),
            {"c": ct},
        ).scalar()
        == 2
    )


def test_a_credit_note_combo_is_one_row_with_a_negative_sign(engine: Engine, db: Session) -> None:
    ct, (cab, *_) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]), sd_id=3)

    cron_fuera.agregar(db, DESDE, HASTA)

    ((fila),) = _filas(db, ct)
    assert (fila.it_transaction, fila.signo, fila.monto_total * fila.signo) == (cab, -1, Decimal("-30000"))


def test_a_plain_document_is_written_exactly_as_before(engine: Engine, db: Session) -> None:
    """No combo, no $0 line: every line is its own row with the amounts and costo SI it always had."""
    ct, (nb, mouse) = _venta(engine, [{"item": NB, "qty": "2", "precio": "15000.5"}, {"item": MOUSE, "precio": "8000"}])

    cron_fuera.agregar(db, DESDE, HASTA)

    nb_u, mouse_u = NB_ARS * D, MOUSE_ARS * D
    assert [tuple(f) for f in _filas(db, ct)] == [
        (
            nb,
            NB,
            Decimal("2"),
            Decimal("15000.50"),
            Decimal("30001.00"),
            nb_u,
            (nb_u * 2).quantize(CENT),
            (Decimal("30001") - nb_u * 2).quantize(CENT),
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
            (Decimal("8000") - mouse_u).quantize(CENT),
            1,
            False,
            None,
        ),
    ]


def test_the_gbp_copies_are_never_written_or_deleted(engine: Engine, db: Session) -> None:
    _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    _venta(engine, [{"item": NB, "precio": "3000000"}, {"item": MOUSE, "precio": "0"}])
    gbp = "SELECT count(*), sum(it_qty * it_price) FROM tb_item_transactions"
    antes = db.execute(text(gbp)).one()

    cron_fuera.agregar(db, DESDE, HASTA)

    assert db.execute(text(gbp)).one() == antes


def _fila_vieja(engine: Engine, ct: int, monto: str) -> int:
    """A row left in the table by the old aggregator (e.g. a $0 line stored at the document's price)."""
    it = next(_ids)
    _run(
        engine,
        "INSERT INTO ventas_fuera_ml_metricas (it_transaction, ct_transaction, item_id, marca, sucursal, vendedor,"
        " fecha_venta, cantidad, monto_total, costo_total, signo) VALUES (:it, :ct, :i, 'MARCA', 'CASA', 'VEND', :d, 1,"
        " :m, 1, 1)",
        it=it,
        ct=ct,
        i=MOUSE,
        d=DIA,
        m=Decimal(monto),
    )
    return it


def _marcadas(db: Session, ct: int) -> list[bool]:
    return [
        r[0]
        for r in db.execute(
            text(
                "SELECT agregado_no_cuadra_at IS NOT NULL FROM ventas_fuera_ml_metricas WHERE ct_transaction = :ct"
                " ORDER BY it_transaction"
            ),
            {"ct": ct},
        )
    ]


def test_a_document_whose_written_rows_do_not_add_up_is_flagged_and_reported(
    engine: Engine, db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    ct, _ = _venta(engine, [{"item": NB, "precio": "3000000"}])
    _fila_vieja(engine, ct, "3000000")
    ok, _ = _venta(engine, [{"item": NB, "precio": "1000"}])

    resultado = cron_fuera.agregar(db, DESDE, HASTA)

    assert resultado.descuadres == [Descuadre(ct, Decimal("3000000"), Decimal("6000000.00"))]
    assert _marcadas(db, ct) == [True, True]
    assert _marcadas(db, ok) == [False]
    avisos = [r.getMessage() for r in caplog.records if "do not add up" in r.getMessage()]
    assert len(avisos) == 1 and str(ct) in avisos[0] and "3000000" in avisos[0] and "6000000.00" in avisos[0]
    # nothing is deleted: the stale row stays, flagged, and so do the GBP lines
    assert len(_filas(db, ct)) == 2
    assert (
        db.execute(text("SELECT count(*) FROM tb_item_transactions WHERE ct_transaction = :c"), {"c": ct}).scalar() == 1
    )


def test_a_document_that_adds_up_is_not_flagged_and_a_fixed_one_is_unflagged(engine: Engine, db: Session) -> None:
    ct, _ = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    vieja = _fila_vieja(engine, ct, "30000")
    cron_fuera.agregar(db, DESDE, HASTA)
    assert _marcadas(db, ct) == [True, True]

    _run(engine, "DELETE FROM ventas_fuera_ml_metricas WHERE it_transaction = :i", i=vieja)  # repaired (S7)
    resultado = cron_fuera.agregar(db, DESDE, HASTA)

    assert resultado.descuadres == []
    assert _marcadas(db, ct) == [False]


def test_the_run_summary_reports_each_document_that_does_not_add_up(
    engine: Engine, db: Session, capsys: pytest.CaptureFixture
) -> None:
    ct, _ = _venta(engine, [{"item": NB, "precio": "1000"}])
    _fila_vieja(engine, ct, "500")

    cron_fuera.imprimir_resumen(cron_fuera.agregar(db, DESDE, HASTA))

    salida = capsys.readouterr().out
    assert "Documentos que no cuadran: 1" in salida
    assert f"ct {ct}: esperado 1000.00, escrito 1500.00" in salida


def _todos_los_listados(db: Session) -> dict:
    """What each old Ventas por fuera endpoint shows for October."""
    desde, hasta = "2026-10-01", "2026-10-31"
    comunes = {"sucursal": None, "vendedor": None, "db": db, "current_user": {}}
    operaciones = ep_fuera.get_operaciones_desde_metricas(
        sm_alcance=None,
        ocultas=frozenset(),
        from_date=desde,
        to_date=hasta,
        marca=None,
        solo_sin_costo=False,
        search=None,
        limit=1000,
        offset=0,
        **comunes,
    )
    count = ep_fuera.get_operaciones_count(
        sm_alcance=None, from_date=desde, to_date=hasta, marca=None, solo_sin_costo=False, search=None, **comunes
    )
    stats = ep_fuera.get_ventas_fuera_ml_stats(
        sm_alcance=None, ocultas=frozenset(), from_date=desde, to_date=hasta, **comunes
    )
    marcas = ep_fuera.get_ventas_fuera_ml_por_marca(
        sm_alcance=None, ocultas=frozenset(), from_date=desde, to_date=hasta, limit=50, **comunes
    )
    top = ep_fuera.get_top_productos_fuera_ml(
        sm_alcance=None, from_date=desde, to_date=hasta, limit=20, orden="facturacion", **comunes
    )
    return {
        "operaciones": sorted(int(_get(o, "id_operacion")) for o in operaciones),
        "count": _get(count, "total"),
        "stats": (stats["total_ventas"], stats["total_unidades"]),
        "marcas": sorted(((_get(m, "marca"), int(_get(m, "total_ventas"))) for m in marcas), key=str),
        "top": sorted(((_get(t, "item_id"), float(_get(t, "monto_total"))) for t in top), key=str),
    }


def _get(obj, campo: str):
    return obj[campo] if isinstance(obj, dict) else getattr(obj, campo)


def test_the_old_ventas_por_fuera_endpoints_leave_out_flagged_rows(engine: Engine, db: Session) -> None:
    ct, _ = _venta(engine, [{"item": NB, "precio": "3000000"}])
    _fila_vieja(engine, ct, "3000000")
    ok, (bien,) = _venta(engine, [{"item": MOUSE, "qty": "2", "precio": "1000"}])
    cron_fuera.agregar(db, DESDE, HASTA)

    vistos = _todos_los_listados(db)

    assert vistos["operaciones"] == [bien]
    assert vistos["count"] == 1
    assert vistos["stats"] == (1, 2)
    assert [n for _, n in vistos["marcas"]] == [1]
    assert vistos["top"] == [(MOUSE, 2000.0)]
