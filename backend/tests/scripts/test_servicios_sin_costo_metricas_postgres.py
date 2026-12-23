"""A GBP Servicios line (`tb_item.cat_id = 67`: a Tienda Nube discount or shipping item, prod 2954 "Descuento pago
tienda nube") has no product cost (handoffs/descuento-tn-costo-negativo.md, owner decision 2): the metrics crons store
it with cost and markup NULL ("sin costo", never 0, never negative) and ganancia = monto (Tienda Nube: monto - its
commission), so a discount reduces profit one for one. `reparar_costo_servicios_metricas` repairs the rows stored
before the rule (GBP's 0.50 USD placeholder x qty -1 gave a negative cost). Invented data."""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.scripts import agregar_metricas_tienda_nube as cron_tn
from app.scripts import reparar_costo_servicios_metricas as reparar
from tests.scripts.test_metricas_fuera_tn_costo_si_postgres import (
    DESDE,
    DF_FUERA,
    DF_TN,
    HASTA,
    NB,
    STUBS,
    TABLAS,
    _mundo,
    _producto,
    _run,
    _venta,
)
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

DESCUENTO = 2954  # a Servicios item with GBP's 0.50 USD placeholder list cost (`_producto` writes its list history)
SERVICIOS = 67
FUERA, TN = "ventas_fuera_ml_metricas", "ventas_tienda_nube_metricas"
AHORA = datetime(2026, 12, 3, 10, 15)
SUFIJO = "_backup_servicios_202612031015"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_tn_servicios", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    _mundo(engine)
    _producto(engine, DESCUENTO, "USD", "0.50", cat_id=SERVICIOS)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        for (tabla,) in conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename LIKE '%backup_servicios%'"
            )
        ):
            conn.execute(text(f"DROP TABLE {tabla}"))
        conn.execute(
            text(
                "TRUNCATE tb_item_transactions, tb_commercial_transactions, tb_item, productos_erp, tipo_cambio,"
                " tb_item_cost_list_history, costo_si_pasos, costo_si_backups, combo_componentes,"
                " combo_componentes_historial, ventas_fuera_ml_metricas, ventas_tienda_nube_metricas,"
                " tb_cur_exch_history, pricing_constants"
            )
        )


def _venta_con_descuento(engine: Engine, df_id: int) -> tuple[int, int]:
    """A notebook at 100,000 plus a -1 discount line of 5,000 (it_qty -1, like prod ct 701941): their it_transaction."""
    nb, descuento = _venta(engine, df_id, [{"item": NB}, {"item": DESCUENTO, "qty": "-1", "precio": "5000"}])
    return nb, descuento


def _fila(db: Session, tabla: str, it: int) -> dict:
    db.rollback()
    return dict(db.execute(text(f"SELECT * FROM {tabla} WHERE it_transaction = :i"), {"i": it}).mappings().one())


def _escribir(db: Session, tabla: str) -> None:
    if tabla == FUERA:
        cron_fuera.agregar(db, DESDE, HASTA)
    else:
        cron_tn.process_and_insert(db, cron_tn.obtener_ventas_tienda_nube(db, f"{DESDE} 00:00:00", f"{HASTA} 23:59:59"))


def _ganancia_regla(tabla: str, fila: dict) -> Decimal:
    return fila["monto_total"] - (fila["comision_monto"] if tabla == TN else 0)


@pytest.mark.parametrize("tabla,df_id", [(FUERA, DF_FUERA), (TN, DF_TN)])
def test_the_cron_stores_a_discount_line_without_cost_and_its_monto_as_ganancia(
    engine: Engine, db: Session, tabla: str, df_id: int, caplog: pytest.LogCaptureFixture
) -> None:
    nb, descuento = _venta_con_descuento(engine, df_id)

    with caplog.at_level(logging.WARNING):
        _escribir(db, tabla)

    fila = _fila(db, tabla, descuento)
    assert fila["monto_total"] == Decimal("-5000")
    assert (fila["costo_unitario"], fila["costo_total"], fila["markup_porcentaje"]) == (None, None, None)
    assert fila["ganancia"] == _ganancia_regla(tabla, fila)
    if tabla == TN:
        assert fila["comision_monto"] != 0 and fila["ganancia"] == Decimal("-5000") - fila["comision_monto"]
    # the "unknown cost" warning is for products: a service line has no cost by rule
    assert not [r for r in caplog.records if f"unknown cost for item {DESCUENTO}" in r.getMessage()]
    # a normal line is unchanged: costo SI 10 USD x 1,000 x Costo D
    normal = _fila(db, tabla, nb)
    assert normal["costo_total"] == Decimal("10650.00")
    assert normal["ganancia"] == normal["monto_total"] - normal["costo_total"] - (normal.get("comision_monto") or 0)
    db.rollback()
    servicios_sin_regla = db.execute(
        text(f"SELECT count(*) FROM {tabla} WHERE item_id = :i AND (costo_total <= 0 OR costo_total IS NOT NULL)"),
        {"i": DESCUENTO},
    ).scalar_one()
    assert servicios_sin_regla == 0  # never costo_total <= 0 (nor any cost) for a service line


@pytest.mark.parametrize("tabla,df_id", [(FUERA, DF_FUERA), (TN, DF_TN)])
def test_the_cron_rewrites_a_service_row_stored_with_the_old_negative_cost(
    engine: Engine, db: Session, tabla: str, df_id: int
) -> None:
    _, descuento = _venta_con_descuento(engine, df_id)
    _escribir(db, tabla)
    _run(engine, f"UPDATE {tabla} SET costo_unitario = 532.5, costo_total = -532.5, ganancia = -4467.5")

    _escribir(db, tabla)

    fila = _fila(db, tabla, descuento)
    assert (fila["costo_total"], fila["markup_porcentaje"]) == (None, None)
    assert fila["ganancia"] == _ganancia_regla(tabla, fila)


# ---------------------------------------------------------------------------------------------------------------- S3


def _estado_viejo(engine: Engine, db: Session) -> dict:
    """Both tables with a discount line stored as the old aggregator did (0.50 USD x 1,000 x 1.065 x -1 = -532.50,
    ganancia monto - cost), one with a +1 quantity (prod it 416043: a positive cost) and one with cost 0 (prod 4708):
    every one differs from the rule."""
    ids = {}
    for tabla, df_id in ((FUERA, DF_FUERA), (TN, DF_TN)):
        nb, descuento = _venta_con_descuento(engine, df_id)
        (positivo,) = _venta(engine, df_id, [{"item": DESCUENTO, "qty": "1", "precio": "2000"}])
        (cero,) = _venta(engine, df_id, [{"item": DESCUENTO, "qty": "-1", "precio": "700"}])
        _escribir(db, tabla)
        comision = "comision_monto" if tabla == TN else "0"
        _run(
            engine,
            f"UPDATE {tabla} SET costo_unitario = 532.5, costo_total = 532.5 * cantidad,"
            f" ganancia = monto_total - 532.5 * cantidad - {comision}, markup_porcentaje = 3.5"
            " WHERE it_transaction = ANY(:its)",
            its=[descuento, positivo],
        )
        _run(
            engine,
            f"UPDATE {tabla} SET costo_unitario = 0, costo_total = 0, ganancia = monto_total - {comision}"
            " WHERE it_transaction = :i",
            i=cero,
        )
        ids[tabla] = {"nb": nb, "descuento": descuento, "positivo": positivo, "cero": cero}
    return ids


def _tabla(db: Session, tabla: str) -> list[tuple]:
    db.rollback()
    return [tuple(r) for r in db.execute(text(f"SELECT * FROM {tabla} ORDER BY id"))]


def _backups(db: Session) -> list[str]:
    db.rollback()
    return sorted(
        r[0]
        for r in db.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename LIKE '%backup_servicios%'"
            )
        )
    )


def test_the_defaults_are_a_dry_run_over_all_history() -> None:
    args = reparar.parse_args([])

    assert (args.desde, args.hasta, args.apply, args.rollback) == (None, None, False, None)


def test_the_dry_run_reports_every_service_row_off_the_rule_and_writes_nothing(
    engine: Engine, db: Session, capsys: pytest.CaptureFixture
) -> None:
    ids = _estado_viejo(engine, db)
    antes = {t: _tabla(db, t) for t in (FUERA, TN)}

    reparar.main([], sesion=lambda: db)

    salida = capsys.readouterr().out
    assert {t: _tabla(db, t) for t in (FUERA, TN)} == antes
    assert _backups(db) == []
    plan = reparar.planificar(db)
    for tabla in (FUERA, TN):
        p = plan[tabla]
        assert {f.it_transaction for f in p.filas} == {ids[tabla][k] for k in ("descuento", "positivo", "cero")}
        # Σ cost before: -532.50 + 532.50 + 0; after: none
        assert (p.costo_antes, p.costo_despues) == (Decimal("0.00"), Decimal("0"))
        assert p.ganancia_despues == sum(f.ganancia_despues for f in p.filas)
        assert p.ganancia_despues - p.ganancia_antes == Decimal("0.00")  # -532.50 + 532.50 + 0 cost removed
        assert (p.costo_cero_o_menos_antes, p.costo_cero_o_menos_despues) == (2, 0)
        assert f"{tabla}: 3 filas" in salida
    assert "DRY-RUN" in salida and f"item {DESCUENTO}" in salida


def test_apply_backs_up_fixes_the_rows_and_passes_the_guard_then_a_rerun_finds_nothing(
    engine: Engine, db: Session, capsys: pytest.CaptureFixture
) -> None:
    ids = _estado_viejo(engine, db)
    nb_antes = {t: _fila(db, t, ids[t]["nb"]) for t in (FUERA, TN)}

    tablas = reparar.aplicar(db, reparar.planificar(db), AHORA)

    assert tablas == {FUERA: FUERA + SUFIJO, TN: TN + SUFIJO}
    assert _backups(db) == sorted(tablas.values())
    for tabla in (FUERA, TN):
        respaldadas = {r[0] for r in db.execute(text(f"SELECT it_transaction FROM {tablas[tabla]}"))}
        assert respaldadas == {ids[tabla][k] for k in ("descuento", "positivo", "cero")}
        for clave in ("descuento", "positivo", "cero"):
            fila = _fila(db, tabla, ids[tabla][clave])
            assert (fila["costo_unitario"], fila["costo_total"], fila["markup_porcentaje"]) == (None, None, None)
            assert fila["ganancia"] == _ganancia_regla(tabla, fila)
        assert _fila(db, tabla, ids[tabla]["nb"]) == nb_antes[tabla]  # a product row is untouched
        db.rollback()
        assert (
            db.execute(
                text(
                    f"SELECT count(*) FROM {tabla} m WHERE m.costo_total <= 0"
                    f" OR (m.costo_total IS NOT NULL AND EXISTS (SELECT 1 FROM tb_item ti WHERE ti.item_id = m.item_id"
                    f" AND ti.cat_id = {SERVICIOS}))"
                )
            ).scalar_one()
            == 0
        )  # no service row has a cost, and no row has costo_total <= 0
    capsys.readouterr()

    reparar.main([], sesion=lambda: db)

    salida = capsys.readouterr().out
    assert all(not p.filas for p in reparar.planificar(db).values())
    assert f"{FUERA}: 0 filas" in salida and f"{TN}: 0 filas" in salida


def test_the_guard_rolls_back_when_a_service_row_still_breaks_the_rule(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An update that leaves a service row off the rule (here: one that writes nothing) fails the post-write guard:
    that table's transaction is rolled back and the script raises."""
    _estado_viejo(engine, db)
    antes = {t: _tabla(db, t) for t in (FUERA, TN)}
    monkeypatch.setattr(reparar, "_corregir", lambda db, tabla, ids: None)

    with pytest.raises(RuntimeError, match="guard"):
        reparar.aplicar(db, reparar.planificar(db), AHORA)

    assert {t: _tabla(db, t) for t in (FUERA, TN)} == antes


def test_rollback_restores_the_exact_backed_up_rows(engine: Engine, db: Session) -> None:
    _estado_viejo(engine, db)
    antes = {t: _tabla(db, t) for t in (FUERA, TN)}
    tablas = reparar.aplicar(db, reparar.planificar(db), AHORA)

    for tabla in (FUERA, TN):
        reparar.main(["--rollback", tablas[tabla]], sesion=lambda: db)

    assert {t: _tabla(db, t) for t in (FUERA, TN)} == antes


@pytest.mark.parametrize(
    "nombre", ["ventas_fuera_ml_metricas", "otra_backup_servicios_202612031015", "x; DROP TABLE y"]
)
def test_rollback_refuses_a_table_that_is_not_one_of_its_backups(db: Session, nombre: str) -> None:
    with pytest.raises(ValueError):
        reparar.revertir(db, nombre)
