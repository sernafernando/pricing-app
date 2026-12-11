"""Backfill of the live ventas por fuera (`app/scripts/cargar_ventas_fuera_gbp.py`, live-GBP slice 3, owner
L0212-gbp-9 e). Dry-run by default: nothing is written. `--aplicar` backs up the PDF operations of the range, loads the
GBP documents and keeps every PDF operation as the control (incident 11/12 A6), with the live load off; `--restaurar`
undoes it from the backup table. Invented data, the world of `test_operaciones_vivo_postgres`."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.venta_fuera_pdf import VentaFueraGbpRespaldo, VentaFueraLineaOverride, VentaFueraOperacion
from app.scripts import cargar_ventas_fuera_gbp as script
from app.services.ventas_fuera_gbp import operaciones as vivo
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_gbp.test_operaciones_vivo_postgres import (
    DESDE,
    HASTA,
    MOUSE,
    NB,
    NB_ARS,
    STUBS,
    TABLAS_VIVO,
    _doc,
    _run,
    sesion,
)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_vivo_backfill", TABLAS_VIVO, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    yield from sesion(engine)


@pytest.fixture
def vivo_apagado(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", False)


def _pdf_tn(engine: Engine) -> None:
    """A PDF operation of VENDEDOR TN in October: the PDF counted it, the por fuera scope does not."""
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (1, 'GRUPO GAUSS SRL', '2026-10-01', '2026-10-31', 1, 0, '[]')",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (500, 1, 'GRUPO GAUSS SRL',"
        " 'VENDEDOR TN', 'Cliente TN', 'Fc', 'B', 3, 9001, '2026-10-07', 1210, 0, 1000, 0)",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (id, operacion_id, renglon, articulo, cantidad, moneda, precio,"
        " precio_costo, precio_costo_pp) VALUES (900, 500, 1, 'Algo', 1, 'ARS', 1000, 400, 0)",
    )


def _origenes(db: Session) -> list[tuple[str, str]]:
    db.expire_all()
    return sorted((op.origen, op.vendedor) for op in db.scalars(select(VentaFueraOperacion)))


def _pdf(
    engine: Engine,
    op_id: int,
    numero: int,
    *,
    empresa: str = "GRUPO GAUSS SRL",
    cantidad: str = "1",
    precio: str = "100000",
    importe: str = "121000",
) -> None:
    """A PDF operation of Fc A 3-`numero` dated 2026-10-05 with one NB line, as the world's GBP `_doc` prints it."""
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (:i, :e, '2026-10-01', '2026-10-31', 1, 0, '[]') ON CONFLICT DO NOTHING",
        i=op_id,
        e=empresa,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (:i, :i, :e, 'Carla Ejempl',"
        " 'Cliente Ejemplo SA', 'Fc', 'A', 3, :n, '2026-10-05', :imp, 0, :p, 0)",
        i=op_id,
        e=empresa,
        n=numero,
        imp=Decimal(importe),
        p=Decimal(precio),
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, articulo, cantidad, moneda, precio,"
        " precio_costo, precio_costo_pp, item_id) VALUES (:i, 1, 'Notebook', :q, 'ARS', :p, 0, 0, :nb)",
        i=op_id,
        q=Decimal(cantidad),
        p=Decimal(precio),
        nb=NB,
    )


def test_the_dry_run_compares_before_and_after_and_writes_nothing(engine: Engine, db: Session, capsys) -> None:
    """Premise changed by incident 11/12 (S10): "before" is every stored operation of the range (all empresas, both
    origins: the old dry-run filtered one empresa and hid a doubled month), "after" the GBP operations the load leaves;
    the report is in Spanish plain-text tables. Nothing is written."""
    _pdf_tn(engine)
    _doc(engine, [{"item": NB, "qty": "2", "precio": "30000"}, {"item": None, "precio": "500", "desc": "Servicio"}])

    plan = vivo.planificar(db, DESDE, HASTA)
    comparacion = script.comparar(db, plan, DESDE, HASTA)
    script.imprimir(db, plan, DESDE, HASTA)

    por_vendedor = comparacion.por(lambda f: (f.mes, f.vendedor))
    antes, _ = por_vendedor[("2026-10", "VENDEDOR TN")]
    _, despues = por_vendedor[("2026-10", "Carla Ejemplo Vendedora")]
    assert (antes.documentos, antes.venta_sin_iva, antes.costo_d) == (1, Decimal("1000"), Decimal("426.000"))
    assert (despues.documentos, despues.unidades, despues.venta_sin_iva) == (1, Decimal("3"), Decimal("60500"))
    assert despues.costo_d == 2 * NB_ARS * Decimal("1.065")
    assert (antes.total_gauss, despues.total_gauss) == (Decimal("574.000"), Decimal("60000") - despues.costo_d)
    salida = capsys.readouterr().out
    assert "DOCUMENTOS DEL PDF QUE GBP NO CUENTA: 1" in salida
    assert _origenes(db) == [("pdf", "VENDEDOR TN")]


def test_the_dry_run_report_has_every_section(engine: Engine, db: Session, capsys) -> None:
    """A7 / S10 / S11: per month, per seller and per empresa before / after; manual fixes carried and not; PDF documents
    GBP does not count with the reason; the ML series; the document-by-document verification and its counts."""
    _doc(engine, [{"item": NB}], numero=7100)
    _pdf(engine, 70, 7100, empresa="PASTORIZA EJEMPLO")

    script.imprimir(db, vivo.planificar(db, DESDE, HASTA), DESDE, HASTA)

    salida = capsys.readouterr().out
    for seccion in (
        "POR MES\n",
        "POR MES Y VENDEDOR",
        "POR MES Y EMPRESA",
        "AJUSTES MANUALES QUE PASAN A LA LÍNEA GBP",
        "AJUSTES MANUALES QUE NO SE PUEDEN PASAR",
        "DOCUMENTOS DEL PDF QUE GBP NO CUENTA",
        "SERIES DE MERCADOLIBRE (df 129-132) POR MES",
        "VERIFICACIÓN GBP vs PDF: DIFERENCIAS POR DOCUMENTO",
        "VERIFICACIÓN GBP vs PDF: CONTEOS POR MES",
    ):
        assert seccion in salida, seccion
    assert "PASTORIZA EJEMPLO" in salida and "GRUPO GAUSS SRL" in salida


def test_owner_case_the_same_invoices_under_two_empresas_count_once_after(engine: Engine, db: Session) -> None:
    """Owner, verbatim: "same invoice numbers, order by order, under 2 different empresas -> everything doubled. So the
    document identity (tipo + pto vta + número) is THE key; empresa label must never split a document." Before: the PDF
    under another label and the GBP operation of the same invoice are two documents; after the load: one."""
    _doc(engine, [{"item": NB}], numero=7200)
    _pdf(engine, 71, 7200, empresa="PASTORIZA EJEMPLO")
    vivo.aplicar(db, vivo.planificar(db, DESDE, HASTA), DESDE, HASTA)
    db.commit()

    comparacion = script.comparar(db, vivo.planificar(db, DESDE, HASTA), DESDE, HASTA)

    antes, despues = comparacion.por(lambda f: (f.mes,))[("2026-10",)]
    assert (antes.documentos, despues.documentos) == (2, 1)
    verificacion = script.verificar(db, vivo.planificar(db, DESDE, HASTA), DESDE, HASTA)
    assert [(d.documento, d.estado) for d in verificacion.documentos] == [("Fc A 0003-00007200", "coincide")]


def test_the_verification_classifies_matched_mismatched_only_pdf_and_only_gbp(engine: Engine, db: Session) -> None:
    """S11 / A7: same docs set by identity; per doc date, client, seller (12 characters), lines, units, net and total
    within the documented tolerances; a mismatch says why; counts per month."""
    _doc(engine, [{"item": NB}], numero=7300)  # matched
    _pdf(engine, 72, 7300, precio="100000.40", importe="121000.50")  # rounding only
    _doc(engine, [{"item": NB}], numero=7301)  # mismatched units
    _pdf(engine, 73, 7301, cantidad="2")
    _doc(engine, [{"item": NB}], numero=7302)  # only GBP
    _pdf(engine, 74, 7303)  # only PDF: not in the GBP mirror

    verificacion = script.verificar(db, vivo.planificar(db, DESDE, HASTA), DESDE, HASTA)

    estados = {d.clave[3]: d.estado for d in verificacion.documentos}
    assert estados == {7300: "coincide", 7301: "difiere", 7302: "solo_gbp", 7303: "solo_pdf"}
    (difiere,) = verificacion.de("difiere")
    assert [(x.campo, x.pdf, x.gbp, x.motivo) for x in difiere.diferencias] == [
        ("unidades", "2", "1", "unidades distintas")
    ]
    assert verificacion.de("solo_pdf")[0].motivo == "no está en GBP"
    assert dict(verificacion.conteos_por_mes()["2026-10"]) == {
        "coincide": 1,
        "difiere": 1,
        "solo_gbp": 1,
        "solo_pdf": 1,
    }


def test_apply_keeps_the_pdf_operations_and_restore_undoes_it(engine: Engine, db: Session, vivo_apagado: None) -> None:
    """A6 (owner: "PDFs are a CONTROL source: don't delete them"), premise changed from "loads and retires": the backup
    is a row of `ventas_fuera_gbp_respaldos` written in the apply's own transaction; the apply loads GBP and deletes NO
    PDF operation (VENDEDOR TN's stays, out of scope, as a control); `--restaurar` removes every GBP operation from the
    backup's start (also the ones the worker loaded after it) and marks the backup restored."""
    _pdf_tn(engine)
    _doc(engine, [{"item": NB}])

    respaldo_id = script.aplicar(db, DESDE, HASTA)

    assert _origenes(db) == [("gbp", "Carla Ejemplo Vendedora"), ("pdf", "VENDEDOR TN")]
    respaldo = db.get(VentaFueraGbpRespaldo, respaldo_id)
    assert respaldo.aplicado_at is not None and respaldo.restaurado_at is None
    assert respaldo.datos["conserva_pdf"] is True
    assert [op["vendedor"] for op in respaldo.datos["operaciones"]] == ["VENDEDOR TN"]
    _doc(engine, [{"item": NB}], dia=datetime(2026, 11, 3, 9))
    vivo.aplicar(db, vivo.planificar(db, HASTA, HASTA.replace(month=11, day=5)), HASTA, HASTA.replace(month=11, day=5))
    db.commit()

    script.restaurar(db)

    assert _origenes(db) == [("pdf", "VENDEDOR TN")]
    db.expire_all()
    (op,) = db.scalars(select(VentaFueraOperacion)).all()
    assert (op.id, [ln.id for ln in op.lineas], op.lineas[0].precio_costo) == (500, [900], Decimal("400.00"))
    assert db.get(VentaFueraGbpRespaldo, respaldo_id).restaurado_at is not None
    with pytest.raises(SystemExit, match="no applied backup"):
        script.restaurar(db)


def test_apply_refuses_while_the_live_load_is_on(engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify FAIL-1: the worker and the apply must not write the same documents at once; turn the flag off first."""
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", True)
    _pdf_tn(engine)
    _doc(engine, [{"item": NB}])

    with pytest.raises(SystemExit, match="VENTAS_FUERA_GBP_VIVO_ENABLED"):
        script.aplicar(db, DESDE, HASTA)

    assert _origenes(db) == [("pdf", "VENDEDOR TN")]
    assert db.scalars(select(VentaFueraGbpRespaldo)).all() == []


def test_restore_refuses_while_the_live_load_is_on(
    engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GGA 2: the worker would load the GBP operations again within 5 minutes and undo the rollback."""
    _pdf_tn(engine)
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", False)
    script.aplicar(db, DESDE, HASTA)
    monkeypatch.setattr(settings, "VENTAS_FUERA_GBP_VIVO_ENABLED", True)

    with pytest.raises(SystemExit, match="VENTAS_FUERA_GBP_VIVO_ENABLED"):
        script.restaurar(db)

    assert _origenes(db) == [("pdf", "VENDEDOR TN")]  # the apply keeps PDF operations (A6)


def test_restore_puts_back_the_manual_fixes_the_load_moved(engine: Engine, db: Session, vivo_apagado: None) -> None:
    """GGA 3: the load moves a PDF operation's manual fix onto its GBP line (A5: re-keyed 'gbp'); the backup keeps the
    fix as it was and the rollback puts it back on the PDF line."""
    _doc(engine, [{"item": MOUSE, "precio": "9000"}, {"item": NB}], numero=4500)
    _run(
        engine,
        "INSERT INTO ventas_fuera_pdf_cargas (id, empresa, desde, hasta, documentos, reemplazados, avisos)"
        " VALUES (1, 'GRUPO GAUSS SRL', '2026-10-01', '2026-10-31', 1, 0, '[]')",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, punto_venta,"
        " numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES (1, 1, 'GRUPO GAUSS SRL',"
        " 'Carla Ejempl', 'Cliente Ejemplo SA', 'Fc', 'A', 3, 4500, '2026-10-05', 1, 0, 1, 0)",
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, codigo, articulo, cantidad, moneda,"
        " precio, precio_costo, precio_costo_pp, item_id) VALUES (1, 7, NULL, 'Notebook', 1, 'ARS', 100000, 0, 0, :nb)",
        nb=NB,
    )
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (id, empresa, tipo, letra, punto_venta, numero, renglon,"
        " costo_unitario, articulo, cantidad, precio, estado) VALUES (40, 'GRUPO GAUSS SRL', 'Fc', 'A', 3, 4500, 7,"
        " 1000, 'Notebook', 1, 100000, 'aplicado')",
    )

    script.aplicar(db, DESDE, HASTA)
    db.expire_all()
    assert (db.get(VentaFueraLineaOverride, 40).renglon, db.get(VentaFueraLineaOverride, 40).origen) == (2, "gbp")

    script.restaurar(db)

    db.expire_all()
    override = db.get(VentaFueraLineaOverride, 40)
    assert (override.origen, override.renglon, override.articulo, override.precio) == (
        "pdf",
        7,
        "Notebook",
        Decimal("100000.00"),
    )


def test_apply_never_deletes_a_pdf_operation_of_any_empresa_label(
    engine: Engine, db: Session, vivo_apagado: None
) -> None:
    """Replaces `test_a_pdf_operation_of_a_document_left_out_by_a_check_is_not_retired` and
    `test_a_pdf_operation_of_another_company_is_never_retired`: the premise "retire what GBP does not hold" is gone
    (A6, owner: PDFs are a control). No PDF operation is deleted: not one a check left out (NO_CUADRA), not one of
    another empresa label; they stop counting from VIVO_DESDE on by `vigencia.cuenta_en_metricas` instead."""
    _doc(engine, [{"item": NB}], numero=9001, subtotal="1")
    _run(engine, "UPDATE tb_commercial_transactions SET ct_kindof = 'B'")
    _pdf_tn(engine)
    _pdf(engine, 75, 7400, empresa="OTRA EMPRESA SA")

    plan = vivo.planificar(db, DESDE, HASTA)
    script.aplicar(db, DESDE, HASTA)

    assert [d.estado for d in plan.documentos] == [vivo.NO_CUADRA]
    assert _origenes(db) == [("pdf", "Carla Ejempl"), ("pdf", "VENDEDOR TN")]


def test_apply_refuses_while_a_document_has_no_key(engine: Engine, db: Session, vivo_apagado: None) -> None:
    """GGA (fail closed): a document with no key cannot be matched with its PDF operation, which would be retired as
    out of scope; nothing is written until it is fixed in GBP."""
    _doc(engine, [{"item": NB}])
    _run(engine, "UPDATE tb_commercial_transactions SET ct_kindof = NULL")
    _pdf_tn(engine)

    with pytest.raises(SystemExit, match="SIN_CLAVE"):
        script.aplicar(db, DESDE, HASTA)

    assert _origenes(db) == [("pdf", "VENDEDOR TN")]


def _contadas(db: Session) -> list[tuple[str, int]]:
    """What the operations readers count in October (`carga.listar_operaciones`, `vigencia.cuenta_en_metricas`)."""
    from app.services.ventas_fuera_pdf import carga

    db.expire_all()
    return sorted((op.origen, op.numero) for op in carga.listar_operaciones(db, None, DESDE, HASTA))


def test_metrics_switch_to_gbp_at_aplicar_and_back_at_restaurar(
    engine: Engine, db: Session, vivo_apagado: None
) -> None:
    """Owner (incident 11/12), verbatim: "Not acceptable that oct-dic goes empty between deploy and --aplicar. Make the
    switch atomic with --aplicar ... Test: before aplicar the board equals today; after aplicar it's GBP; after
    restaurar it's PDF again." The marker is the backup row the apply writes with the load and the restore clears."""
    _doc(engine, [{"item": NB}], numero=7600)
    _pdf(engine, 76, 7600, empresa="PASTORIZA EJEMPLO")
    _pdf(engine, 77, 7601)  # a PDF document GBP does not hold

    assert _contadas(db) == [("pdf", 7600), ("pdf", 7601)]  # deploy alone: as today

    script.aplicar(db, DESDE, HASTA)
    assert _contadas(db) == [("gbp", 7600)]

    script.restaurar(db)
    assert _contadas(db) == [("pdf", 7600), ("pdf", 7601)]


def test_restore_refuses_while_gbp_lines_have_fixes_not_in_the_backup(
    engine: Engine, db: Session, vivo_apagado: None, capsys
) -> None:
    """GGA: a manual fix typed on a GBP line after the apply is not in the backup; the restore would delete it. It lists
    them and refuses; with `--descartar-ajustes-gbp` it saves them in the backup row first, then deletes them."""
    _doc(engine, [{"item": NB}], numero=7700)
    respaldo_id = script.aplicar(db, DESDE, HASTA)
    _run(
        engine,
        "INSERT INTO ventas_fuera_linea_overrides (origen, empresa, tipo, letra, punto_venta, numero, renglon,"
        " costo_unitario, articulo, cantidad, precio, estado) VALUES ('gbp', 'GRUPO GAUSS SRL', 'Fc', 'A', 3, 7700, 1,"
        " 777, 'Notebook', 1, 100000, 'aplicado')",
    )

    with pytest.raises(SystemExit, match="--descartar-ajustes-gbp"):
        script.restaurar(db)
    db.rollback()
    assert "Fc A 0003-00007700 renglón 1" in capsys.readouterr().out
    assert _origenes(db) == [("gbp", "Carla Ejemplo Vendedora")]  # nothing restored

    script.restaurar(db, descartar_ajustes_gbp=True)

    db.expire_all()
    assert db.scalars(select(VentaFueraLineaOverride)).all() == []
    guardados = db.get(VentaFueraGbpRespaldo, respaldo_id).datos["ajustes_gbp_descartados"]
    assert [(o["numero"], o["renglon"], Decimal(o["costo_unitario"])) for o in guardados] == [(7700, 1, Decimal("777"))]
