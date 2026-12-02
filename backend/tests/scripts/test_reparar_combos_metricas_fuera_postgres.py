"""Live-GBP study §8, slice 1 (S7): `reparar_combos_metricas_fuera` rewrites the stored por fuera metrics of past
documents (e.g. a $0 line stored at the document's price) from the one-row-per-combo rule. The 5-minute aggregator
only upserts what it produces; this one-off script also removes rows the rule no longer produces.

Dry-run by default (prints per document before vs after and totals, writes nothing); `--apply` first backs up every
row it will change or remove into `ventas_fuera_ml_metricas_backup_combos_<YYYYMMDDHHMM>`; `--rollback <table>`
puts those rows back. Invented data.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.scripts import agregar_metricas_fuera_ml as cron_fuera
from app.scripts import reparar_combos_metricas_fuera as reparar
from tests.scripts.test_agregar_metricas_fuera_combos_postgres import (
    DESDE,
    HASTA,
    _combo_gbp,
    _fila_vieja,
    _venta,
)
from tests.scripts.test_metricas_fuera_tn_costo_si_postgres import (
    COMBO,
    MOUSE,
    NB,
    PC_SIN,
    SIN_ERP,
    STUBS,
    TABLAS,
    _mundo,
    _paso,
    _run,
)
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

OCTUBRE = (date(2026, 10, 1), date(2026, 10, 31))
AHORA = datetime(2026, 12, 2, 15, 30)
BACKUP = "ventas_fuera_ml_metricas_backup_combos_202612021530"
TABLA = "SELECT * FROM ventas_fuera_ml_metricas ORDER BY id"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_reparar", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    _mundo(engine)
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        for (tabla,) in conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename LIKE '%backup_combos%'"
            )
        ):
            conn.execute(text(f"DROP TABLE {tabla}"))
        conn.execute(
            text(
                "TRUNCATE tb_item_transactions, tb_commercial_transactions, tb_item, productos_erp, tipo_cambio,"
                " tb_item_cost_list_history, costo_si_pasos, combo_componentes, ventas_fuera_ml_metricas,"
                " tb_cur_exch_history, tb_item_transaction_details, tb_salesman, tb_document_file"
            )
        )


@pytest.fixture
def mundo(engine: Engine, db: Session) -> dict:
    """Three documents stored by the aggregator, then two of them left as the old aggregator would have:
    `inflado` (prod ct 810317: the free mouse stored at the notebook's price) and `combo` (a stale extra row)."""
    _run(engine, "INSERT INTO tb_salesman (comp_id, sm_id, sm_name) VALUES (1, 50, 'Vendedor Uno')")
    _run(engine, "INSERT INTO tb_document_file (comp_id, bra_id, df_id, df_desc) VALUES (1, 1, 1, 'Fc A')")
    inflado, (nb, mouse) = _venta(engine, [{"item": NB, "precio": "3000000"}, {"item": MOUSE, "precio": "0"}])
    combo, (cabecera, *_) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    sano, _ = _venta(engine, [{"item": NB, "precio": "1000"}])
    cron_fuera.agregar(db, DESDE, HASTA)
    _run(engine, "UPDATE ventas_fuera_ml_metricas SET monto_total = 3000000 WHERE it_transaction = :i", i=mouse)
    vieja = _fila_vieja(engine, combo, "0")
    _run(engine, "UPDATE ventas_fuera_ml_metricas SET cliente = 'CLIENTE PRIVADO'")
    return {"inflado": inflado, "combo": combo, "sano": sano, "mouse": mouse, "vieja": vieja, "cabecera": cabecera}


def _tabla(db: Session) -> list[tuple]:
    db.rollback()
    return [tuple(r) for r in db.execute(text(TABLA))]


def _backups(db: Session) -> list[str]:
    return [
        r[0]
        for r in db.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename LIKE '%backup_combos%'"
            )
        )
    ]


def test_the_defaults_are_a_dry_run_from_2025_to_today() -> None:
    args = reparar.parse_args([])

    assert (args.desde, args.hasta, args.apply, args.rollback) == (date(2025, 1, 1), date.today(), False, None)


def test_the_plan_lists_each_document_that_changes_before_and_after(mundo: dict, db: Session) -> None:
    plan = reparar.planificar(db, *OCTUBRE)

    docs = {d.ct_transaction: d for d in plan.documentos}
    assert set(docs) == {mundo["inflado"], mundo["combo"]}
    inflado = docs[mundo["inflado"]]
    assert (inflado.antes.filas, inflado.antes.monto) == (2, Decimal("6000000.00"))
    assert (inflado.despues.filas, inflado.despues.monto) == (2, Decimal("3000000"))
    assert inflado.antes.costo == inflado.despues.costo
    combo = docs[mundo["combo"]]
    assert (combo.antes.filas, combo.despues.filas) == (2, 1)
    assert (combo.antes.monto, combo.despues.monto) == (Decimal("30000.00"), Decimal("30000"))
    assert combo.antes.costo - combo.despues.costo == Decimal("1")  # the stale row's cost
    assert (combo.doc, combo.vendedor) == ("Fc A A-0001", "Vendedor Uno")
    assert (plan.total_antes.monto - plan.total_despues.monto) == Decimal("3000000")


def test_the_dry_run_prints_the_plan_and_writes_nothing(
    mundo: dict, db: Session, capsys: pytest.CaptureFixture
) -> None:
    antes = _tabla(db)

    reparar.main(["--desde", "2026-10-01", "--hasta", "2026-10-31"], sesion=lambda: db)

    salida = capsys.readouterr().out
    assert _tabla(db) == antes
    assert _backups(db) == []
    assert f"ct {mundo['inflado']}" in salida and f"ct {mundo['combo']}" in salida
    assert f"ct {mundo['sano']}" not in salida
    assert "antes 2 filas $6,000,000.00" in salida and "después 2 filas $3,000,000.00" in salida
    assert "Documentos que cambian: 2" in salida
    assert "Total antes" in salida and "Total después" in salida
    assert "DRY-RUN" in salida
    assert "CLIENTE PRIVADO" not in salida


def test_apply_backs_up_the_rows_it_changes_or_removes_then_rewrites_those_documents(
    mundo: dict, engine: Engine, db: Session
) -> None:
    antes = _tabla(db)
    sano_antes = [r for r in antes if r[2] == mundo["sano"]]
    gbp = "SELECT count(*), sum(it_qty * it_price) FROM tb_item_transactions"
    gbp_antes = db.execute(text(gbp)).one()

    tabla = reparar.aplicar(db, reparar.planificar(db, *OCTUBRE), AHORA)

    assert tabla == BACKUP
    respaldo = db.execute(text(f"SELECT it_transaction, monto_total FROM {BACKUP} ORDER BY it_transaction")).all()
    assert {r.it_transaction for r in respaldo} == {
        r[1] for r in antes if r[2] in (mundo["inflado"], mundo["combo"])
    }  # every row of the documents it rewrites, before the change
    filas = {
        r.it_transaction: r.monto_total
        for r in db.execute(
            text("SELECT it_transaction, monto_total FROM ventas_fuera_ml_metricas WHERE ct_transaction = ANY(:c)"),
            {"c": [mundo["inflado"], mundo["combo"]]},
        )
    }
    assert filas[mundo["mouse"]] == Decimal("0.00")
    assert mundo["vieja"] not in filas and filas[mundo["cabecera"]] == Decimal("30000.00")
    assert [r for r in _tabla(db) if r[2] == mundo["sano"]] == sano_antes  # untouched
    assert db.execute(text(gbp)).one() == gbp_antes  # GBP copies never written or deleted


def test_apply_then_rollback_puts_every_row_back(mundo: dict, db: Session) -> None:
    antes = _tabla(db)
    tabla = reparar.aplicar(db, reparar.planificar(db, *OCTUBRE), AHORA)
    assert _tabla(db) != antes

    restaurados = reparar.revertir(db, tabla)

    assert restaurados == 2
    assert _tabla(db) == antes


def test_rollback_refuses_a_table_that_is_not_a_backup_of_this_script(mundo: dict, db: Session) -> None:
    antes = _tabla(db)

    with pytest.raises(ValueError, match="not a backup"):
        reparar.revertir(db, "ventas_fuera_ml_metricas")

    assert _tabla(db) == antes


def test_a_plan_with_nothing_to_change_applies_nothing(engine: Engine, db: Session) -> None:
    _venta(engine, [{"item": NB, "precio": "1000"}])
    cron_fuera.agregar(db, DESDE, HASTA)
    antes = _tabla(db)

    plan = reparar.planificar(db, *OCTUBRE)

    assert plan.documentos == []
    assert reparar.aplicar(db, plan, AHORA) is None
    assert (_tabla(db), _backups(db)) == (antes, [])


def test_a_document_whose_only_difference_is_the_cost_is_not_touched(engine: Engine, db: Session) -> None:
    """A manual cost (`PUT /ventas-fuera-ml/metricas/{id}/costo`, prod ct 913697) or costo SI drift is not what this
    repair is about: same rows and amounts, so the document is left as it is."""
    ct, (nb,) = _venta(engine, [{"item": NB, "precio": "1000"}])
    cron_fuera.agregar(db, DESDE, HASTA)
    _run(engine, "UPDATE ventas_fuera_ml_metricas SET costo_total = 174736 WHERE it_transaction = :i", i=nb)
    antes = _tabla(db)

    plan = reparar.planificar(db, *OCTUBRE)

    assert plan.documentos == []
    assert reparar.aplicar(db, plan, AHORA) is None
    assert _tabla(db) == antes


def test_a_row_whose_amount_does_not_change_keeps_its_stored_cost(mundo: dict, engine: Engine, db: Session) -> None:
    """In a document the repair rewrites, only the rows it adds or whose amount changes are written; the others keep
    every stored value, a manual cost included."""
    nb = db.execute(
        text(
            "SELECT it_transaction FROM ventas_fuera_ml_metricas WHERE ct_transaction = :c AND monto_total = 3000000"
            " AND it_transaction <> :m"
        ),
        {"c": mundo["inflado"], "m": mundo["mouse"]},
    ).scalar()
    _run(engine, "UPDATE ventas_fuera_ml_metricas SET costo_total = 7 WHERE it_transaction = :i", i=nb)
    fila_nb = [r for r in _tabla(db) if r[1] == nb]

    plan = reparar.planificar(db, *OCTUBRE)
    (inflado,) = [d for d in plan.documentos if d.ct_transaction == mundo["inflado"]]
    reparar.aplicar(db, plan, AHORA)

    assert [f.it_transaction for f in inflado.filas] == [mundo["mouse"]]
    assert inflado.despues.costo - inflado.antes.costo == 0  # the mouse's cost was already its own
    assert [r for r in _tabla(db) if r[1] == nb] == fila_nb


def test_a_plain_row_stored_with_another_item_is_not_this_repairs_business(engine: Engine, db: Session) -> None:
    """Prod: ~950 documents hold plain rows written with `tit.item_id` only (NULL) before the item was coalesced; same
    amount, so this combo repair leaves them (and their cost) alone."""
    ct, (nb,) = _venta(engine, [{"item": NB, "precio": "1000"}])
    cron_fuera.agregar(db, DESDE, HASTA)
    _run(engine, "UPDATE ventas_fuera_ml_metricas SET item_id = NULL WHERE it_transaction = :i", i=nb)
    antes = _tabla(db)

    assert reparar.planificar(db, *OCTUBRE).documentos == []
    assert _tabla(db) == antes


def test_a_combo_row_stored_without_its_item_is_rewritten_as_the_combo_item(engine: Engine, db: Session) -> None:
    """Prod: 62 combo rows written before `it_item_id_origin` was read hold `item_id` NULL at the right amount; the
    combo is the entity sold, so the row is rewritten with the combo item."""
    ct, (cabecera, *_) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    cron_fuera.agregar(db, DESDE, HASTA)
    _run(engine, "UPDATE ventas_fuera_ml_metricas SET item_id = NULL WHERE it_transaction = :i", i=cabecera)

    plan = reparar.planificar(db, *OCTUBRE)
    reparar.aplicar(db, plan, AHORA)

    assert [(d.ct_transaction, d.antes.monto, d.despues.monto) for d in plan.documentos] == [
        (ct, Decimal("30000.00"), Decimal("30000.00"))
    ]
    assert db.execute(
        text("SELECT item_id, monto_total FROM ventas_fuera_ml_metricas WHERE ct_transaction = :c"), {"c": ct}
    ).all() == [(COMBO, Decimal("30000.00"))]


def test_a_combo_row_rewritten_whose_costo_si_is_unknown_keeps_its_stored_cost(engine: Engine, db: Session) -> None:
    """Prod ct 335828: a combo row stored with item NULL and a cost, whose components' costo SI is unknown today; the
    item is fixed, the known cost is not replaced by "sin costo"."""
    ct, (cabecera, *_) = _venta(engine, _combo_gbp(PC_SIN, [(NB, "1", "30000"), (SIN_ERP, "1", "0")]))
    cron_fuera.agregar(db, DESDE, HASTA)
    _run(
        engine,
        "UPDATE ventas_fuera_ml_metricas SET item_id = NULL, costo_total = 777, costo_unitario = 777, ganancia = 29223"
        " WHERE it_transaction = :i",
        i=cabecera,
    )

    plan = reparar.planificar(db, *OCTUBRE)
    reparar.aplicar(db, plan, AHORA)

    assert [(d.antes.costo, d.despues.costo) for d in plan.documentos] == [(Decimal("777.00"), Decimal("777.00"))]
    assert db.execute(
        text(
            "SELECT item_id, monto_total, costo_total, costo_unitario, ganancia FROM ventas_fuera_ml_metricas"
            " WHERE ct_transaction = :c"
        ),
        {"c": ct},
    ).all() == [(PC_SIN, Decimal("30000.00"), Decimal("777.00"), Decimal("777.00"), Decimal("29223.00"))]


def _nota(engine: Engine) -> tuple[int, int, int]:
    """Prod ct 659109 / 653090 shape: 8 units of a product plus an item-less $0 note line."""
    ct, (nb, nota) = _venta(
        engine,
        [{"item": NB, "qty": "8", "precio": "1000"}, {"item": None, "precio": "0", "desc": "ORDEN DE COMPRA N 1234"}],
    )
    return ct, nb, nota


def _inflar(engine: Engine, nota: int, costo_nota: str) -> None:
    """The note's row as the old aggregator stored it: the document's amount, as a combo, with `costo_nota`."""
    _run(
        engine,
        "UPDATE ventas_fuera_ml_metricas SET monto_total = 8000, es_combo = true, costo_total = :c, costo_unitario = :c,"
        " ganancia = 8000 - :c WHERE it_transaction = :i",
        c=Decimal(costo_nota),
        i=nota,
    )


def _nota_inflada(engine: Engine, db: Session, costo_nota: str) -> tuple[int, int, int]:
    ct, nb, nota = _nota(engine)
    cron_fuera.agregar(db, DESDE, HASTA)
    _inflar(engine, nota, costo_nota)
    return ct, nb, nota


def _costos(db: Session, ct: int) -> dict[int, tuple]:
    db.rollback()
    return {
        r.it_transaction: (r.monto_total, r.costo_total, r.costo_unitario, r.ganancia, r.markup_porcentaje)
        for r in db.execute(
            text(
                "SELECT it_transaction, monto_total, costo_total, costo_unitario, ganancia, markup_porcentaje"
                " FROM ventas_fuera_ml_metricas WHERE ct_transaction = :c"
            ),
            {"c": ct},
        )
    }


def test_a_rewritten_row_whose_cost_is_unknown_and_stored_zero_becomes_sin_costo_never_zero(
    engine: Engine, db: Session
) -> None:
    """Owner: never a cost of 0 for an unknown cost. Prod ct 653090: the note line's row was stored at the document's
    amount with cost 0; rewritten at its own $0, its cost is unknown (no product), so NULL, not 0."""
    ct, nb, nota = _nota_inflada(engine, db, "0")
    nb_antes = _costos(db, ct)[nb]

    reparar.aplicar(db, reparar.planificar(db, *OCTUBRE), AHORA)

    filas = _costos(db, ct)
    assert filas[nota] == (Decimal("0.00"), None, None, None, None)
    assert filas[nb] == nb_antes


def test_a_rewritten_row_never_replaces_a_non_zero_stored_cost_even_when_costo_si_differs(
    engine: Engine, db: Session
) -> None:
    """Owner L0212-gbp-13/14: a sale's cost is a snapshot written once. The repair only fills a stored NULL or 0 with
    costo SI on the sale date; a stored non-zero cost is never rewritten (prod: the 9 'costo SI distinto' rows)."""
    ct, (cabecera, *_) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    cron_fuera.agregar(db, DESDE, HASTA)
    _run(
        engine,
        "UPDATE ventas_fuera_ml_metricas SET item_id = NULL, costo_total = 777, costo_unitario = 777, ganancia = 29223"
        " WHERE it_transaction = :i",
        i=cabecera,
    )

    plan = reparar.planificar(db, *OCTUBRE)
    reparar.aplicar(db, plan, AHORA)

    ((doc),) = plan.documentos
    assert (doc.antes.costo, doc.despues.costo, doc.costos) == (Decimal("777.00"), Decimal("777.00"), [])
    assert db.execute(
        text("SELECT item_id, costo_total, costo_unitario FROM ventas_fuera_ml_metricas WHERE ct_transaction = :c"),
        {"c": ct},
    ).all() == [(COMBO, Decimal("777.00"), Decimal("777.00"))]


def test_a_note_row_keeps_its_copied_cost_and_the_document_is_listed_as_a_possible_double_count(
    engine: Engine, db: Session
) -> None:
    """Prod ct 659109 / 679379: the old aggregator stored the note line (no product) with a copy of the priced line's
    cost. Dropping it would be a rewrite too, so it is kept as stored (L0212-gbp-14), and the document is listed apart
    as a possible double count for the owner, unchanged."""
    ct, nb, nota = _nota_inflada(engine, db, "6000")

    plan = reparar.planificar(db, *OCTUBRE)
    reparar.aplicar(db, plan, AHORA)

    ((doc),) = plan.documentos
    assert doc.despues.costo == doc.antes.costo
    assert doc.dobles == [reparar.PosibleDoble(nota, Decimal("6000.00"), reparar.MOTIVO_NOTA)]
    assert _costos(db, ct)[nota][1] == Decimal("6000.00")


def test_the_six_documents_the_owner_approved_are_known_by_their_transaction() -> None:
    """Owner L0212-gbp-19: only these 6 documents get their double-counted cost fixed."""
    assert reparar.DOBLES_APROBADOS == frozenset({659109, 679379, 931324, 937815, 938097, 958501})


def test_an_approved_note_row_drops_its_copied_cost_so_the_document_counts_it_once(engine: Engine, db: Session) -> None:
    """Owner L0212-gbp-19 (prod ct 659109 / 679379): the copied note-row cost becomes NULL ("sin costo", never 0), so
    the document's cost is the priced line's cost once."""
    ct, nb, nota = _nota_inflada(engine, db, "6000")

    plan = reparar.planificar(db, *OCTUBRE, dobles_aprobados=frozenset({ct}))
    reparar.aplicar(db, plan, AHORA)

    ((doc),) = plan.documentos
    assert doc.despues.costo == doc.antes.costo - Decimal("6000")
    assert doc.dobles == []
    assert [(c.it_transaction, c.antes, c.despues, c.motivo) for c in doc.costos] == [
        (nota, Decimal("6000.00"), None, reparar.MOTIVO_DOBLE)
    ]
    assert _costos(db, ct)[nota] == (Decimal("0.00"), None, None, None, None)


def test_an_approved_rewritten_row_takes_costo_si_on_the_sale_date_instead_of_its_stored_cost(
    engine: Engine, db: Session
) -> None:
    """Owner L0212-gbp-19 (prod ct 931324, 937815, 938097, 958501): the rewritten row's stored cost may also cover lines
    that now have their own row, so it takes costo SI on the sale date; documents not approved keep it."""
    ct, (cabecera, *_) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    cron_fuera.agregar(db, DESDE, HASTA)
    (costo_si,) = db.execute(
        text("SELECT costo_total FROM ventas_fuera_ml_metricas WHERE it_transaction = :i"), {"i": cabecera}
    ).one()
    _run(
        engine,
        "UPDATE ventas_fuera_ml_metricas SET item_id = NULL, costo_total = 777, costo_unitario = 777, ganancia = 29223"
        " WHERE it_transaction = :i",
        i=cabecera,
    )

    plan = reparar.planificar(db, *OCTUBRE, dobles_aprobados=frozenset({ct}))
    reparar.aplicar(db, plan, AHORA)

    assert costo_si not in (None, Decimal(0), Decimal(777))
    assert [(d.antes.costo, d.despues.costo) for d in plan.documentos] == [(Decimal("777.00"), costo_si)]
    assert (
        db.execute(
            text("SELECT costo_total FROM ventas_fuera_ml_metricas WHERE it_transaction = :i"), {"i": cabecera}
        ).scalar_one()
        == costo_si
    )


def test_the_dry_run_lists_the_rows_it_adds_and_removes_so_the_totals_reconcile(
    mundo: dict, engine: Engine, db: Session, capsys: pytest.CaptureFixture
) -> None:
    """Verifier (vpfdiseno): besides the rows whose cost changes, the dry-run lists every row the rule adds or removes,
    with its amount and cost, and totals per kind that add up to the before/after difference."""
    (sano,) = db.execute(
        text("SELECT it_transaction FROM ventas_fuera_ml_metricas WHERE ct_transaction = :c"), {"c": mundo["sano"]}
    ).one()
    _run(engine, "DELETE FROM ventas_fuera_ml_metricas WHERE it_transaction = :i", i=sano)

    plan = reparar.planificar(db, *OCTUBRE)
    reparar.imprimir_plan(plan, "DRY-RUN")

    salida = capsys.readouterr().out
    assert f"fila + it {sano}: $1,000.00 (costo " in salida
    assert f"fila - it {mundo['vieja']}: $0.00 (costo $1.00)" in salida
    agregadas = sum((d.agregadas for d in plan.documentos), reparar.Resumen())
    quitadas = sum((d.quitadas for d in plan.documentos), reparar.Resumen())
    reescritas = sum((d.reescritas for d in plan.documentos), reparar.Resumen())
    assert (agregadas.filas, quitadas.filas) == (1, 1)
    assert plan.total_despues.monto - plan.total_antes.monto == agregadas.monto - quitadas.monto + reescritas.monto
    assert plan.total_despues.costo - plan.total_antes.costo == agregadas.costo - quitadas.costo + reescritas.costo
    assert f"Filas agregadas: 1 (monto ${agregadas.monto:,.2f}, costo ${agregadas.costo:,.2f})" in salida
    assert "Filas quitadas: 1 (monto $0.00, costo $1.00)" in salida
    assert f"Filas reescritas: monto ${reescritas.monto:,.2f}, costo ${reescritas.costo:,.2f}" in salida


def test_a_stored_zero_is_filled_with_costo_si_on_the_sale_date_not_a_later_one(engine: Engine, db: Session) -> None:
    """Owner L0212-gbp-13 (a sale's cost is a snapshot): a later costo SI change does not reach the repaired row."""
    ct, (cabecera, *_) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    cron_fuera.agregar(db, DESDE, HASTA)
    (en_la_venta,) = db.execute(
        text("SELECT costo_total FROM ventas_fuera_ml_metricas WHERE it_transaction = :i"), {"i": cabecera}
    ).one()
    _paso(engine, NB, "99", "USD", fecha="2026-11-20", orden=1)  # NB's costo SI changes after the sale
    _run(
        engine,
        "UPDATE ventas_fuera_ml_metricas SET item_id = NULL, costo_total = 0, costo_unitario = 0 WHERE it_transaction = :i",
        i=cabecera,
    )

    reparar.aplicar(db, reparar.planificar(db, *OCTUBRE), AHORA)
    db.rollback()

    assert en_la_venta
    assert (
        db.execute(
            text("SELECT costo_total FROM ventas_fuera_ml_metricas WHERE it_transaction = :i"), {"i": cabecera}
        ).scalar_one()
        == en_la_venta
    )


def test_the_dry_run_lists_each_row_whose_cost_the_repair_writes_with_old_new_and_reason(
    engine: Engine, db: Session, capsys: pytest.CaptureFixture
) -> None:
    """Every rewritten row whose stored cost differs from what costo SI gives today: old cost, the cost written, why."""
    _, _, nota0 = _nota(engine)
    _, _, nota1 = _nota(engine)
    _, (cabecera, *_) = _venta(engine, _combo_gbp(COMBO, [(NB, "1", "30000"), (MOUSE, "2", "0")]))
    cron_fuera.agregar(db, DESDE, HASTA)
    _inflar(engine, nota0, "0")
    _inflar(engine, nota1, "6000")
    _run(
        engine,
        "UPDATE ventas_fuera_ml_metricas SET item_id = NULL, costo_total = 0, costo_unitario = 0 WHERE it_transaction = :i",
        i=cabecera,
    )
    db.commit()

    reparar.main(["--desde", "2026-10-01", "--hasta", "2026-10-31"], sesion=lambda: db)

    salida = capsys.readouterr().out
    assert f"costo it {nota0}: $0.00 -> sin costo (0 es desconocido: sin costo)" in salida
    assert f"costo it {nota1}:" not in salida
    assert f"doble? it {nota1}: $6,000.00 ({reparar.MOTIVO_NOTA})" in salida
    (combo,) = [ln for ln in salida.splitlines() if f"costo it {cabecera}:" in ln]
    assert combo.startswith(f"    costo it {cabecera}: $0.00 -> $") and combo.endswith("(sin costo -> costo SI)")
    assert "Filas con costo revisado: 2" in salida
    assert "Documentos con posible doble conteo (no se cambian): 1" in salida


def test_a_rewritten_row_that_keeps_its_stored_cost_gets_ganancia_and_markup_from_its_new_amount(
    engine: Engine, db: Session
) -> None:
    """Verifier B1: the row keeps its known stored cost, but ganancia and markup follow the new amount (the Ventas
    por Fuera stats sum the stored ganancia)."""
    _, (cabecera, *_) = _venta(engine, _combo_gbp(PC_SIN, [(NB, "1", "30000"), (SIN_ERP, "1", "0")]))
    cron_fuera.agregar(db, DESDE, HASTA)
    _run(
        engine,
        "UPDATE ventas_fuera_ml_metricas SET monto_total = 60000, costo_total = 777, costo_unitario = 777,"
        " ganancia = 59223, markup_porcentaje = 7622.01 WHERE it_transaction = :i",
        i=cabecera,
    )

    reparar.aplicar(db, reparar.planificar(db, *OCTUBRE), AHORA)
    db.rollback()

    assert db.execute(
        text(
            "SELECT monto_total, costo_total, ganancia, markup_porcentaje FROM ventas_fuera_ml_metricas"
            " WHERE it_transaction = :i"
        ),
        {"i": cabecera},
    ).one() == (Decimal("30000.00"), Decimal("777.00"), Decimal("29223.00"), Decimal("3761.00"))
