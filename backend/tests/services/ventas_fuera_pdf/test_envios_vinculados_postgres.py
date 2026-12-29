"""The manual shipment of a venta por fuera that charges none, and its real cost (`envios_vinculados`).

Owner 28/12 (handoffs/ventas-fuera-costo-envio-tarea.md): tied by order number alone; a same-customer label with a near
date only if somebody confirms it; real costs only; a row of its own; never twice; a credit note keeps the cost; one
shipment of several sales is split by amount.

Real Postgres; every code, name and amount is INVENTED."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Iterator, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Enum, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateTable

from app.api.deps import get_current_user
from app.core.database import get_async_db, get_db
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.commercial_transaction import CommercialTransaction
from app.models.configuracion import Configuracion
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.rma_caso_item import RmaCasoItem
from app.models.transporte import Transporte
from app.models.venta_fuera_envio import VentaFueraEnvio
from app.models.venta_fuera_pdf import VentaFueraOperacionLinea
from app.routers import ventas_fuera_pdf
from app.scripts import vincular_envios_ventas_fuera as script
from app.services.ventas_fuera_pdf import envios_vinculados as ev
from app.services.ventas_fuera_pdf import listado, overrides
from app.workers.handlers import ventas_fuera_envios as handler
from tests.conftest import _patch_pg_types_for_sqlite, _restore_pristine_pg_types
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_pdf._mundo import STUBS, TABLAS

pytestmark = pytest.mark.postgres

ENVIOS = [
    CommercialTransaction.__table__,
    EtiquetaEnvio.__table__,
    Logistica.__table__,
    Transporte.__table__,
    LogisticaCostoCordon.__table__,
    CodigoPostalCordon.__table__,
    Configuracion.__table__,
    RmaCasoItem.__table__,
    VentaFueraEnvio.__table__,
]
HOY = date(2026, 12, 20)
FECHA = date(2026, 12, 18)
VIEJA = date(2026, 10, 10)
CP, TARIFA = "1824", Decimal("5000.00")
MONITOR = 501
DF_FC, DF_NC = 1, 2


def _crear(engine: Engine) -> None:
    """Without foreign keys, except the one that takes a tie away with its label."""
    _restore_pristine_pg_types(ENVIOS)
    try:
        with engine.begin() as conn:
            for table in ENVIOS:
                for column in table.columns:
                    if isinstance(column.type, Enum):
                        column.type.create(bind=conn, checkfirst=True)
                conn.execute(CreateTable(table, include_foreign_key_constraints=[]))
            conn.execute(
                text(
                    "ALTER TABLE ventas_fuera_envios ADD FOREIGN KEY (etiqueta_id) REFERENCES etiquetas_envio (id) "
                    "ON DELETE CASCADE;"
                    "INSERT INTO logisticas (id, nombre, activa) VALUES (1, 'MOTO UNO', true);"
                    f"INSERT INTO cp_cordones (codigo_postal, localidad, cordon) VALUES ('{CP}', 'Lanus', 'Cordón 1');"
                    "INSERT INTO logistica_costo_cordon (logistica_id, cordon, costo, vigente_desde) "
                    f"VALUES (1, 'Cordon 1', {TARIFA}, '2026-01-01');"
                    "CREATE TABLE tb_document_file (comp_id INT, bra_id INT, df_id INT, df_desc TEXT);"
                    f"INSERT INTO tb_document_file VALUES (1, 1, {DF_FC}, 'Fc A 0009'), (1, 1, {DF_NC}, 'Nc A 0009');"
                    "INSERT INTO productos_erp (item_id, codigo, descripcion, iva) "
                    f"VALUES ({MONITOR}, 'DEMO-1', 'Monitor Ejemplo', 21)"
                )
            )
    finally:
        _patch_pg_types_for_sqlite()


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_envios_vinc", TABLAS, STUBS, after=_crear) as engine:
        yield engine


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE ventas_fuera_envios, etiquetas_envio, tb_commercial_transactions, rma_caso_items, "
                "ventas_fuera_operacion_lineas, ventas_fuera_operaciones, ventas_fuera_gbp_respaldos, "
                "ventas_fuera_linea_overrides, auditoria CASCADE"
            )
        )


def _costo(costo: str = "0", moneda: str = "ARS") -> tuple[Decimal, str]:
    return Decimal(costo), moneda


def _venta(
    db: Session,
    ct: int,
    *,
    pedido: Optional[int] = None,
    cliente: int = 900,
    fecha: date = FECHA,
    precio: str = "100000",
    tipo: str = "Fc",
    lineas: tuple[tuple, ...] = (),
) -> int:
    """A GBP document of one monitor (Precio Costo 60% of its price), plus `lineas` (item, name and, if any, cost and
    currency) at $1000 each."""
    db.execute(
        text(
            "INSERT INTO tb_commercial_transactions (ct_transaction, comp_id, bra_id, df_id, cust_id, ct_soh_id, "
            "ct_soh_bra_id, ct_date, ct_total) VALUES (:ct, 1, 1, :df, :cust, :soh, :bra, :fecha, :total)"
        ),
        {
            "ct": ct,
            "df": DF_NC if tipo == "Nc" else DF_FC,
            "cust": cliente,
            "soh": pedido,
            "bra": 1 if pedido else None,
            "fecha": fecha,
            "total": abs(Decimal(precio)) * Decimal("1.21"),
        },
    )
    op = db.execute(
        text(
            "INSERT INTO ventas_fuera_operaciones (origen, ct_transaction, empresa, vendedor, cliente, tipo, letra, "
            "punto_venta, numero, fecha, importe, saldo, total_lineas, recargo_financiero) VALUES ('gbp', :ct, 'DEMO', "
            "'Vendedor Uno', 'CLIENTE EJEMPLO', :tipo, 'A', 9, :ct, :fecha, :p, 0, :p, 0) RETURNING id"
        ),
        {"ct": ct, "tipo": tipo, "fecha": fecha, "p": Decimal(precio)},
    ).scalar_one()
    todas = [(MONITOR, "MONITOR EJEMPLO", Decimal(precio), Decimal(precio) * Decimal("0.6"), "ARS")]
    todas += [(item, nombre, Decimal("1000"), *_costo(*resto)) for item, nombre, *resto in lineas]
    for renglon, (item, articulo, monto, costo, moneda) in enumerate(todas, start=1):
        db.execute(
            text(
                "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, item_id, articulo, cantidad, moneda, "
                "precio, precio_costo, precio_costo_pp) VALUES (:op, :r, :i, :a, 1, :m, :p, :c, :c)"
            ),
            {"op": op, "r": renglon, "i": item, "a": articulo, "m": moneda, "p": monto, "c": costo},
        )
    db.commit()
    return op


def _envio(db: Session, etiqueta_id: int, *, fecha: date = FECHA, **campos) -> int:
    valores = {
        "id": etiqueta_id,
        "shipping_id": f"MAN_{etiqueta_id}",
        "fecha_envio": fecha,
        "es_manual": True,
        "logistica_id": 1,
        "manual_zip_code": CP,
        "tipo_envio": "cliente",
        **campos,
    }
    db.execute(EtiquetaEnvio.__table__.insert().values(**valores))
    db.commit()
    return etiqueta_id


def _sync(db: Session, todo: bool = False, hoy: date = HOY) -> ev.Plan:
    plan = ev.sincronizar(db, hoy, todo=todo)
    db.commit()
    return plan


def _guardados(db: Session) -> dict:
    return {
        (ct, etiqueta): (estado, costo)
        for ct, etiqueta, estado, costo in db.execute(
            text("SELECT ct_transaction, etiqueta_id, estado, costo FROM ventas_fuera_envios")
        )
    }


def _cuentan(db: Session) -> dict:
    """What each shipment adds to each invoice."""
    return {par: costo for par, (estado, costo) in _guardados(db).items() if estado in ev.CUENTAN and costo}


def _listar(db: Session, **filtros) -> listado.Listado:
    return listado.listar(db, listado.Filtros(desde=date(2026, 10, 1), hasta=date(2026, 12, 31), **filtros), True)


class TestAtar:
    def test_the_same_order_number_ties_alone_at_the_label_cost(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, manual_cust_id=900)
        _sync(db)
        assert _guardados(db) == {(1, 11): ("seguro", TARIFA)}

    @pytest.mark.parametrize(
        "campos",
        [
            {"manual_bra_id": 2},
            {"manual_cust_id": 901},
            {"flag_envio": "cancelado"},
            {"tipo_envio": "retiro_proveedor", "proveedor_id": 1, "proveedor_direccion_id": 1, "pedido_compra_id": 1},
            {"shipping_id": "RMA_11"},
            {"shipping_id": "RMACLI_11"},
        ],
    )
    def test_not_a_shipment_of_the_sale(self, db, campos):
        _venta(db, 1, pedido=70)
        _envio(db, 11, **{"manual_soh_id": 70, "manual_bra_id": 1, "manual_cust_id": 900, **campos})
        _sync(db)
        assert _guardados(db) == {}

    def test_an_rma_shipment_without_its_prefix_is_not_a_sale(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        db.execute(text("INSERT INTO rma_caso_items (id, caso_id, shipping_cliente_id) VALUES (1, 1, 'MAN_11')"))
        db.commit()
        _sync(db)
        assert _guardados(db) == {}

    def test_a_shipment_without_a_real_cost_adds_nothing(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, manual_zip_code="9999")
        _sync(db)
        assert _guardados(db) == {(1, 11): ("seguro", None)}
        assert [ln["articulo"] for ln in _listar(db).operaciones[0]["lineas"]] == ["MONITOR EJEMPLO"]

    def test_a_credit_note_keeps_the_cost_on_the_invoice(self, db):
        _venta(db, 1, pedido=70)
        _venta(db, 2, pedido=70, tipo="Nc", precio="-100000")
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert _guardados(db) == {(1, 11): ("seguro", TARIFA)}

    def test_one_shipment_of_three_sales_is_split_by_amount_to_the_cent(self, db):
        for ct, precio in ((1, "100000"), (2, "100000"), (3, "50000")):
            _venta(db, ct, pedido=70, precio=precio)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, costo_override=Decimal("1000.01"))
        _sync(db)
        partes = [_guardados(db)[ct, 11][1] for ct in (1, 2, 3)]
        assert partes == [Decimal("400.00"), Decimal("400.00"), Decimal("200.01")]

    @pytest.mark.parametrize("linea", [(460, "Gastos de Envio", "900"), (None, "Envio a mano", "900")])
    def test_an_invoice_that_charges_the_shipping_leaves_no_part_to_the_others_of_its_order(self, db, linea):
        _venta(db, 1, pedido=70, lineas=(linea,))
        for ct in (2, 3):
            _venta(db, ct, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert db.execute(select(ev.filas())).all() == []
        # Cancelled by its credit note, it charges it no more: the ones in force share it.
        _venta(db, 4, pedido=70, tipo="Nc", precio="-100000")
        _sync(db)
        assert _cuentan(db) == {(2, 11): TARIFA / 2, (3, 11): TARIFA / 2}

    def test_a_part_already_given_is_taken_back_when_another_invoice_charges_it(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert _cuentan(db) == {(1, 11): TARIFA}
        _venta(db, 2, pedido=70, lineas=((460, "Gastos de Envio", "900"),))
        _sync(db)
        assert db.execute(select(ev.filas())).all() == []

    def test_two_shipments_of_one_sale_add_up(self, db):
        op = _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _envio(db, 12, manual_soh_id=70, manual_bra_id=1, costo_override=Decimal("1500"))
        _sync(db)
        fila = _listar(db).operaciones[0]
        assert fila["id"] == op
        assert [ln["costo"] for ln in fila["lineas"]][1:] == [5000.0, 1500.0]

    def test_a_cancelled_or_deleted_shipment_takes_its_cost_away(self, db):
        for ct, etiqueta in ((1, 11), (2, 12)):
            _venta(db, ct, pedido=70 + ct)
            _envio(db, etiqueta, manual_soh_id=70 + ct, manual_bra_id=1)
        _sync(db)
        db.execute(text("UPDATE etiquetas_envio SET flag_envio = 'cancelado' WHERE id = 11"))
        db.execute(text("DELETE FROM etiquetas_envio WHERE id = 12"))
        db.commit()
        _sync(db)
        assert _cuentan(db) == {}
        assert _listar(db).totales["costo"] == 2 * 63900

    @pytest.mark.parametrize(
        "rompe, repone",
        [
            ("flag_envio = 'cancelado'", "flag_envio = NULL"),
            ("manual_soh_id = 99", "manual_soh_id = 70"),
        ],
    )
    def test_an_old_shipment_cancelled_or_changed_by_mistake_comes_back(self, db, rompe, repone):
        _venta(db, 1, pedido=70, fecha=VIEJA)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, fecha=VIEJA)
        _sync(db, todo=True)
        for cambio, cuenta in ((rompe, {}), (repone, {(1, 11): TARIFA})):
            db.execute(text(f"UPDATE etiquetas_envio SET {cambio}"))
            db.commit()
            _sync(db)
            assert _cuentan(db) == cuenta

    def test_a_second_run_changes_nothing(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert _sync(db).cambios == []


class TestProbable:
    def test_same_customer_and_near_date_only_asks(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_cust_id=900, fecha=FECHA + timedelta(days=2))
        _sync(db)
        assert _guardados(db) == {(1, 11): ("probable", TARIFA)}
        op = _listar(db).operaciones[0]
        assert op["envio_por_confirmar"] == {
            "id": op["envio_por_confirmar"]["id"],
            "shipping_id": "MAN_11",
            "fecha_envio": FECHA + timedelta(days=2),
            "costo": 5000.0,
        }
        assert len(op["lineas"]) == 1

    @pytest.mark.parametrize("dias, cabe", [(-6, False), (-5, True), (15, True), (16, False)])
    def test_the_window(self, db, dias, cabe):
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900, fecha=FECHA + timedelta(days=dias))
        _sync(db)
        assert bool(_guardados(db)) is cabe

    def test_two_candidates_are_no_candidate(self, db):
        _venta(db, 1)
        _venta(db, 2)
        _envio(db, 11, manual_cust_id=900)
        _venta(db, 3, cliente=901)
        _envio(db, 12, manual_cust_id=901)
        _envio(db, 13, manual_cust_id=901)
        _sync(db)
        assert _guardados(db) == {}

    def test_a_label_with_another_order_number_or_a_sale_that_charges_shipping_asks_nothing(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_cust_id=900, manual_soh_id=71, manual_bra_id=1)
        _venta(db, 2, cliente=901, lineas=((460, "Gastos de Envio", "900"),))
        _envio(db, 12, manual_cust_id=901)
        _sync(db)
        assert _guardados(db) == {}

    def _probable(self, db) -> int:
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900)
        _sync(db)
        return db.execute(text("SELECT id FROM ventas_fuera_envios")).scalar_one()

    def test_a_yes_counts_and_stays_and_is_audited(self, db):
        envio = self._probable(db)
        assert ev.responder(db, envio, es_de_esta_venta=True, usuario_id=7, alcance=None) == "confirmado"
        _sync(db)
        assert _guardados(db) == {(1, 11): ("confirmado", TARIFA)}
        assert _listar(db).operaciones[0]["costo"] == 63900 + 5000
        nuevos, usuario = db.execute(text("SELECT valores_nuevos, usuario_id FROM auditoria")).one()
        assert (nuevos["envio"], nuevos["costo_envio"], usuario) == ("confirmado", "5000", 7)

    def test_a_yes_before_its_cost_is_known_counts_once_it_is(self, db):
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900, manual_zip_code="9999")
        _sync(db)
        envio = db.execute(text("SELECT id FROM ventas_fuera_envios")).scalar_one()
        assert _listar(db).operaciones[0]["envio_por_confirmar"]["costo"] is None
        ev.responder(db, envio, es_de_esta_venta=True, usuario_id=7, alcance=None)
        assert _cuentan(db) == {}
        db.execute(text("UPDATE etiquetas_envio SET costo_override = 800"))
        db.commit()
        _sync(db)
        assert _cuentan(db) == {(1, 11): 800}

    def test_a_confirmed_shipment_that_is_cancelled_costs_nothing_and_keeps_the_answer(self, db):
        ev.responder(db, self._probable(db), es_de_esta_venta=True, usuario_id=7, alcance=None)
        db.execute(text("UPDATE etiquetas_envio SET flag_envio = 'cancelado'"))
        db.commit()
        _sync(db)
        assert _guardados(db) == {(1, 11): ("confirmado", None)}

    def test_a_no_is_remembered_but_the_order_number_wins(self, db):
        envio = self._probable(db)
        assert ev.responder(db, envio, es_de_esta_venta=False, usuario_id=7, alcance=None) == "rechazado"
        assert _sync(db).cambios == []
        assert _listar(db).operaciones[0]["envio_por_confirmar"] is None
        db.execute(text("UPDATE tb_commercial_transactions SET ct_soh_id = 70, ct_soh_bra_id = 1"))
        db.execute(text("UPDATE etiquetas_envio SET manual_soh_id = 70, manual_bra_id = 1"))
        db.commit()
        _sync(db)
        assert _guardados(db) == {(1, 11): ("seguro", TARIFA)}

    def test_an_answer_given_during_a_run_is_not_overwritten(self, db, engine):
        envio = self._probable(db)
        db.execute(text("UPDATE etiquetas_envio SET costo_override = 7000"))
        db.commit()
        plan = ev.planificar(db, HOY)
        assert len(plan.cambios) == 1
        with sessionmaker(bind=engine)() as otra:
            ev.responder(otra, envio, es_de_esta_venta=False, usuario_id=7, alcance=None)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(ev, "planificar", lambda *a, **k: plan)
            _sync(db)
        assert _guardados(db)[1, 11][0] == "rechazado"

    def test_answered_once_and_only_by_who_sees_the_seller(self, db):
        envio = self._probable(db)
        with pytest.raises(ev.EnvioNoEncontrado):
            ev.responder(db, envio, es_de_esta_venta=True, usuario_id=7, alcance=("Otro Vendedor",))
        with pytest.raises(ev.EnvioNoEncontrado):
            ev.responder(db, envio + 1, es_de_esta_venta=True, usuario_id=7, alcance=None)
        ev.responder(db, envio, es_de_esta_venta=True, usuario_id=7, alcance=("Vendedor Uno",))
        with pytest.raises(ev.EnvioYaRespondido):
            ev.responder(db, envio, es_de_esta_venta=False, usuario_id=7, alcance=None)


class TestRefacturada:
    """A credit note and a new invoice of the same order: the shipment moves to the new invoice (28/12)."""

    def _nota(self, db, ct: int, precio: str = "-100000", **campos) -> None:
        _venta(db, ct, tipo="Nc", precio=precio, **campos)

    def test_it_moves_to_the_new_invoice(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        self._nota(db, 2)
        _sync(db)
        assert _cuentan(db) == {(1, 11): TARIFA}
        _venta(db, 3, pedido=70, precio="120000")
        _sync(db)
        assert _cuentan(db) == {(3, 11): TARIFA}
        costos = {op["numero"]: op["costo"] for op in _listar(db).operaciones}
        # 60% of each price with its Costo D; the shipping only on the new one
        assert costos == {1: 63900.0, 2: -63900.0, 3: 76680.0 + 5000.0}

    def test_the_new_invoice_made_before_the_credit_note(self, db):
        _venta(db, 1, pedido=70)
        _venta(db, 2, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert {ct: costo for (ct, _), (_, costo) in _guardados(db).items()} == {1: 2500, 2: 2500}
        self._nota(db, 3)
        _sync(db)
        assert _cuentan(db) == {(2, 11): TARIFA}

    def test_invoiced_three_times_it_ends_on_the_last(self, db):
        _venta(db, 1, pedido=70)
        self._nota(db, 2)
        _venta(db, 3, pedido=70)
        self._nota(db, 4)
        _venta(db, 5, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert _cuentan(db) == {(5, 11): TARIFA}
        # The last one is cancelled too: the shipping was paid all the same, it stays there.
        self._nota(db, 6)
        _sync(db)
        assert _cuentan(db) == {(5, 11): TARIFA}

    @pytest.mark.parametrize(
        "nota",
        [
            {"precio": "-40000"},  # part of the sale was returned
            {"cliente": 901},
            {"pedido": 71},
        ],
    )
    def test_a_credit_note_that_does_not_cancel_it_leaves_the_split(self, db, nota):
        _venta(db, 1, pedido=70)
        self._nota(db, 2, **nota)
        _venta(db, 3, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert {ct: costo for (ct, _), (_, costo) in _guardados(db).items()} == {1: 2500, 3: 2500}

    def test_a_confirmed_shipment_moves_too_and_a_late_credit_note_does_not_lose_it(self, db):
        _venta(db, 1, pedido=70, fecha=VIEJA)
        _envio(db, 11, manual_cust_id=900, fecha=VIEJA)
        _sync(db, todo=True)
        envio = db.execute(text("SELECT id FROM ventas_fuera_envios")).scalar_one()
        ev.responder(db, envio, es_de_esta_venta=True, usuario_id=7, alcance=None)
        _venta(db, 2, pedido=70, fecha=VIEJA)
        self._nota(db, 3)
        _sync(db)
        assert _cuentan(db) == {(2, 11): TARIFA}

    def test_a_probable_one_asks_on_the_new_invoice(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_cust_id=900)
        _sync(db)
        self._nota(db, 2)
        _venta(db, 3, pedido=70)
        _sync(db)
        assert _guardados(db) == {(3, 11): ("probable", TARIFA)}

    def test_one_credit_note_without_order_never_cancels_in_two_orders(self, db):
        for ct, pedido in ((1, 70), (2, 71), (4, 70), (5, 71)):
            _venta(db, ct, pedido=pedido)
        self._nota(db, 6)
        for etiqueta, pedido in ((11, 70), (12, 71)):
            _envio(db, etiqueta, manual_soh_id=pedido, manual_bra_id=1)
        _sync(db)
        # Nobody can tell which order it is of: both stay split.
        assert _cuentan(db) == {(1, 11): 2500, (4, 11): 2500, (2, 12): 2500, (5, 12): 2500}
        self._nota(db, 7, pedido=70)
        _sync(db)
        # The one that names its order takes that one; the other can only be of the second order.
        assert _cuentan(db) == {(4, 11): TARIFA, (5, 12): TARIFA}


class TestPedidoDePricing:
    """A shipment loaded from a sale of Pricing (`sale_order_id`): its own sale counts it, a GBP invoice only by its
    order number."""

    def test_it_is_never_offered_to_another_invoice_of_the_customer(self, db):
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900, sale_order_id=40)
        _sync(db)
        assert _guardados(db) == {}
        # Nor does it stand in the way of the shipment that may be that invoice's.
        _envio(db, 12, manual_cust_id=900)
        _sync(db)
        assert _guardados(db) == {(1, 12): ("probable", TARIFA)}

    def test_with_its_order_number_it_counts_once_on_the_invoice_also_invoiced_again(self, db):
        _venta(db, 1, pedido=70)
        _venta(db, 2)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, manual_cust_id=900, sale_order_id=40)
        _sync(db)
        assert _cuentan(db) == {(1, 11): TARIFA}
        assert _listar(db).totales["costo"] == 2 * 63900 + TARIFA
        _venta(db, 3, pedido=70, tipo="Nc", precio="-100000")
        _venta(db, 4, pedido=70)
        _sync(db)
        assert _cuentan(db) == {(4, 11): TARIFA}

    def test_one_already_offered_is_withdrawn(self, db):
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900)
        _sync(db)
        db.execute(text("UPDATE etiquetas_envio SET sale_order_id = 40"))
        db.commit()
        _sync(db)
        assert _guardados(db) == {}


class TestAlcance:
    def test_the_worker_leaves_the_past_to_the_script(self, db):
        _venta(db, 1, pedido=70, fecha=VIEJA)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, fecha=VIEJA)
        assert _sync(db).cambios == []
        plan = ev.planificar(db, HOY, todo=True)
        assert [(c.ct, c.suma) for c in plan.cambios] == [(1, TARIFA)]
        assert _guardados(db) == {}
        _sync(db, todo=True)
        assert _guardados(db) == {(1, 11): ("seguro", TARIFA)}

    def test_an_old_sale_shipped_now_and_an_old_tie_that_changes_are_the_workers(self, db):
        _venta(db, 1, pedido=70, fecha=VIEJA)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, fecha=HOY)
        _sync(db)
        assert _guardados(db) == {(1, 11): ("seguro", TARIFA)}
        db.execute(text("UPDATE etiquetas_envio SET costo_override = 800"))
        db.commit()
        _sync(db, hoy=HOY + timedelta(days=60))
        assert _guardados(db) == {(1, 11): ("seguro", Decimal("800.00"))}

    def test_nothing_before_october(self, db):
        _venta(db, 1, pedido=70, fecha=date(2026, 9, 30))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, fecha=date(2026, 9, 30))
        assert _sync(db, todo=True).cambios == []


class TestListado:
    def test_its_own_row_no_units_no_costo_d_and_the_products_unchanged(self, db):
        _venta(db, 1, pedido=70)
        antes = _listar(db)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        ahora = _listar(db)
        producto, envio = ahora.operaciones[0]["lineas"]
        assert producto == antes.operaciones[0]["lineas"][0]
        assert (envio["id"] < 0, envio["renglon"], envio["articulo"]) == (True, None, "Gastos de envío")
        assert (envio["precio"], envio["cantidad"], envio["costo"], envio["total_gauss"]) == (0.0, 0.0, 5000.0, -5000.0)
        assert (envio["markup"], envio["fuente_costo_envio"]) == (None, "real_manual")
        assert envio["envio_vinculado"] == {"shipping_id": "MAN_11", "fecha_envio": FECHA, "via": "pedido"}
        # 100,000 - 63,900 (Costo D) - 5,000
        for figuras in (ahora.operaciones[0], ahora.totales):
            assert (figuras["costo"], figuras["total_gauss"], figuras["markup"]) == (68900.0, 31100.0, 45.14)
        for igual in ("lineas", "unidades", "venta", "documentos"):
            assert ahora.totales[igual] == antes.totales[igual]

    @pytest.mark.parametrize(
        "linea, costo",
        [
            ((460, "Gastos de Envio", 900), 64800.0),
            ((2953, "Envio tienda nube", 900), 64800.0),
            ((None, "ENVÍO a Lanús", 900), 64800.0),
        ],
    )
    def test_a_document_that_charges_shipping_is_never_counted_twice(self, db, linea, costo):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert _listar(db).totales["costo"] == 68900.0
        db.execute(
            text(
                "INSERT INTO ventas_fuera_operacion_lineas (operacion_id, renglon, item_id, articulo, cantidad, moneda,"
                " precio, precio_costo, precio_costo_pp) SELECT id, 2, :i, :a, 1, 'ARS', 1000, :c, :c "
                "FROM ventas_fuera_operaciones"
            ),
            {"i": linea[0], "a": linea[1], "c": linea[2]},
        )
        db.commit()
        op = _listar(db).operaciones[0]
        assert (op["costo"], len(op["lineas"])) == (costo, 2)

    def test_the_filter_lists_only_the_ones_to_confirm(self, db):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        por_confirmar = _venta(db, 2, cliente=901)
        _envio(db, 12, manual_cust_id=901)
        _sync(db)
        resultado = _listar(db, envio_por_confirmar=True)
        assert ([op["id"] for op in resultado.operaciones], resultado.total) == ([por_confirmar], 1)


SUBIR, VER, EDITAR = "ventas_fuera.subir_pdf", "ventas_fuera.ver_metricas_pdf", "ventas.editar_costo"
COSTO, GANANCIA = "ventas_fuera.ver_costo", "ventas_fuera.ver_ganancia"
TODOS = {SUBIR, VER, EDITAR, COSTO, GANANCIA, "ventas_fuera.ver_todos_vendedores"}
BASE = "/api/ventas-fuera-pdf"


A_MANO = [(None, "Envio a domicilio", "0"), (None, "ENVÍO MOTO", "1")]


class TestEnvioEscritoAMano:
    """Owner 28/12: whenever we paid for the shipment its real cost counts, once. A shipping line typed by hand at $ 0
    or $ 1 takes it, in place of that symbolic cost; what the customer was charged stays as it is."""

    def _fila(self, db, **filtros) -> dict:
        (fila,) = _listar(db, **filtros).operaciones
        return fila

    @pytest.mark.parametrize("costo", ["costo_d", "costo"])
    @pytest.mark.parametrize("linea", A_MANO)
    def test_the_real_cost_replaces_the_symbolic_one(self, db, linea, costo):
        _venta(db, 1, pedido=70, lineas=(linea,))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        fila = self._fila(db, costo=costo)
        monitor, envio = fila["lineas"]  # no row of its own
        base = 63900.0 if costo == "costo_d" else 60000.0
        assert (monitor["costo"], monitor["total_gauss"]) == (base, 100000 - base)
        assert (envio["articulo"], envio["cantidad"], envio["precio"]) == (linea[1], 1, 1000.0)
        assert (envio["costo"], envio["total_gauss"], envio["fuente_costo_envio"]) == (5000.0, -4000.0, "real_manual")
        assert [e["shipping_id"] for e in envio["envios_reales"]] == ["MAN_11"]
        # The charge and the cost, both once: 101,000 - base - 5,000
        assert (fila["costo"], fila["total_gauss"]) == (base + 5000, 96000 - base)
        totales = _listar(db, costo=costo).totales
        assert (totales["costo"], totales["total_gauss"]) == (base + 5000, 96000 - base)

    @pytest.mark.parametrize(
        "linea, costo, total_gauss", [(A_MANO[0], 63900.0, 36100.0), (A_MANO[1], 63901.0, 37099.0)]
    )
    @pytest.mark.parametrize("envio", [None, {"manual_zip_code": "9999"}, {"flag_envio": "cancelado"}])
    def test_without_a_real_cost_nothing_changes(self, db, linea, costo, total_gauss, envio):
        _venta(db, 1, pedido=70, lineas=(linea,))
        if envio is not None:
            _envio(db, 11, manual_soh_id=70, manual_bra_id=1, **envio)
        _sync(db)
        fila = self._fila(db)
        assert (len(fila["lineas"]), fila["costo"], fila["total_gauss"]) == (2, costo, total_gauss)

    @pytest.mark.parametrize(
        "linea", [(None, "Envio moto", "900"), (None, "Envio moto", "1.01"), (None, "Envio", "1", "USD")]
    )
    def test_a_line_with_a_cost_of_its_own_is_left_out(self, db, linea):
        _venta(db, 1, pedido=70, lineas=(linea,))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        antes = self._fila(db)
        _sync(db)
        assert self._fila(db) == antes

    @pytest.mark.parametrize("base", ["costo_d", "costo"])
    @pytest.mark.parametrize("atado", [False, True])
    def test_a_real_cost_typed_on_it_counts_as_typed_with_no_costo_d(self, db, base, atado):
        """Owner 28/12, on a 2,800 that counted 2,982: a shipping cost is not merchandise."""
        op = _venta(db, 1, pedido=70, lineas=(A_MANO[1],))
        if atado:
            _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        ln = db.scalars(
            select(VentaFueraOperacionLinea).where(
                VentaFueraOperacionLinea.operacion_id == op, VentaFueraOperacionLinea.renglon == 2
            )
        ).one()
        overrides.guardar(db, ln.id, {"costo_unitario": 2800}, recordar_mapeo=False, usuario_id=7)
        fila = self._fila(db, costo=base)
        monitor, envio = fila["lineas"]
        mercaderia = 63900.0 if base == "costo_d" else 60000.0
        assert (monitor["costo"], monitor["sin_costo_d"]) == (mercaderia, False)
        assert (envio["costo"], envio["total_gauss"], envio["sin_costo_d"]) == (2800.0, -1800.0, True)
        assert (fila["costo"], fila["total_gauss"]) == (mercaderia + 2800, 98200 - mercaderia)
        assert _listar(db, costo=base).totales["costo"] == mercaderia + 2800
        db.expire_all()
        assert listado.linea_listado(db, ln, True, base)["costo"] == 2800.0  # the answer of the cost window

    @pytest.mark.parametrize("articulo, sin_costo_d", [("envio a domicilio", True), ("Servicio Tecnico", False)])
    def test_only_a_shipping_line_goes_without_costo_d(self, db, articulo, sin_costo_d):
        _venta(db, 1, lineas=((None, articulo, "1000"),))
        fila = self._fila(db)
        assert fila["lineas"][1]["sin_costo_d"] is sin_costo_d
        assert fila["costo"] == 63900.0 + (1000 if sin_costo_d else 1065)

    def test_a_catalogue_shipping_item_with_its_cost_on_the_same_document_keeps_it(self, db):
        _venta(db, 1, pedido=70, lineas=(A_MANO[1], (460, "Gastos de Envio", "900")))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        antes = self._fila(db)
        _sync(db)
        assert self._fila(db) == antes

    def test_a_product_named_like_a_shipping_does_not_stop_the_cost(self, db):
        _venta(db, 1, pedido=70, lineas=((MONITOR, "Bolsa para envíos", "500"),))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert [(ln["articulo"], ln["costo"]) for ln in self._fila(db)["lineas"]][1:] == [
            ("Bolsa para envíos", 532.5),
            ("Gastos de envío", 5000.0),
        ]

    def test_two_shipments_and_two_lines_of_one_sale(self, db):
        _venta(db, 1, pedido=70, lineas=(A_MANO[1], A_MANO[1]))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _envio(db, 12, manual_soh_id=70, manual_bra_id=1, costo_override=Decimal("1500"))
        _sync(db)
        fila = self._fila(db)
        assert [ln["costo"] for ln in fila["lineas"]] == [63900.0, 6500.0, 1.0]
        assert len(fila["lineas"][1]["envios_reales"]) == 2

    def test_a_shipment_of_two_invoices_is_split_and_a_credit_note_keeps_or_moves_it(self, db):
        _venta(db, 1, pedido=70, lineas=(A_MANO[0],))
        _venta(db, 2, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        filas = {f["numero"]: [ln["costo"] for ln in f["lineas"]] for f in _listar(db).operaciones}
        assert filas == {1: [63900.0, 2500.0], 2: [63900.0, 2500.0]}
        _venta(db, 3, pedido=70, tipo="Nc", precio="-100000")
        _sync(db)
        assert _cuentan(db) == {(2, 11): TARIFA}

    def test_a_same_customer_shipment_asks_here_too(self, db):
        _venta(db, 1, lineas=(A_MANO[1],))
        _envio(db, 11, manual_cust_id=900)
        _sync(db)
        pregunta = self._fila(db)["envio_por_confirmar"]
        assert pregunta["shipping_id"] == "MAN_11"
        ev.responder(db, pregunta["id"], es_de_esta_venta=True, usuario_id=7, alcance=None)
        assert self._fila(db)["lineas"][1]["costo"] == 5000.0

    def test_the_fixed_cost_of_another_document_does_not_count_here(self, db):
        for ct in (1, 2):
            _venta(db, ct, pedido=70 + ct, lineas=(A_MANO[1],))
            _envio(db, 10 + ct, manual_soh_id=70 + ct, manual_bra_id=1)
        _sync(db)
        ids = {f["numero"]: f["lineas"][1]["id"] for f in _listar(db).operaciones}
        overrides.guardar(db, ids[1], {"costo_unitario": 800}, recordar_mapeo=False, usuario_id=7)
        overrides.guardar(db, ids[2], {"costo_unitario": None}, recordar_mapeo=False, usuario_id=7)
        costos = {f["numero"]: f["lineas"][1]["precio_costo"] for f in _listar(db).operaciones}
        assert costos == {1: 800.0, 2: 5000.0}

    def test_the_answer_of_a_fix_shows_the_same_line(self, db):
        op = _venta(db, 1, pedido=70, lineas=(A_MANO[1],))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        ln = db.scalars(
            select(VentaFueraOperacionLinea).where(
                VentaFueraOperacionLinea.operacion_id == op, VentaFueraOperacionLinea.renglon == 2
            )
        ).one()
        assert listado.linea_listado(db, ln, True) == self._fila(db)["lineas"][1]

    @pytest.mark.parametrize("antes_de_atar", [True, False])
    @pytest.mark.parametrize("costo", [0.5, 1])
    def test_a_symbolic_cost_typed_by_a_user_takes_the_real_one(self, db, costo, antes_de_atar):
        op = _venta(db, 1, pedido=70, lineas=(A_MANO[1],))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        linea_id = db.scalars(
            select(VentaFueraOperacionLinea.id).where(
                VentaFueraOperacionLinea.operacion_id == op, VentaFueraOperacionLinea.renglon == 2
            )
        ).one()
        if not antes_de_atar:
            _sync(db)
        overrides.guardar(db, linea_id, {"costo_unitario": costo}, recordar_mapeo=False, usuario_id=7)
        if antes_de_atar:
            assert ev.con_costo_propio(db) == []
            _sync(db)
        fila = self._fila(db)
        assert [ln["precio_costo"] for ln in fila["lineas"]] == [60000.0, 5000.0]  # once: no row of its own
        assert [e["shipping_id"] for e in fila["lineas"][1]["envios_reales"]] == ["MAN_11"]
        assert fila["costo"] == _listar(db).totales["costo"] == 68900.0
        # Replaced when read: what the person typed is still there.
        assert fila["lineas"][1]["override"]["costo_unitario"] == costo

    @pytest.mark.parametrize("costo", [1.01, 800])
    def test_a_cost_typed_by_a_user_wins_and_removing_it_brings_the_real_one_back(self, db, costo):
        _venta(db, 1, pedido=70, lineas=(A_MANO[1],))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        con_real = self._fila(db)
        linea_id = con_real["lineas"][1]["id"]
        overrides.guardar(db, linea_id, {"costo_unitario": costo}, recordar_mapeo=False, usuario_id=7)
        fila = self._fila(db)
        assert [ln["precio_costo"] for ln in fila["lineas"]] == [60000.0, costo]
        assert fila["lineas"][1]["envios_reales"] == []
        overrides.quitar(db, linea_id, usuario_id=7)
        otra_vez = self._fila(db)
        assert [otra_vez[k] for k in ("costo", "total_gauss")] == [con_real[k] for k in ("costo", "total_gauss")]
        assert otra_vez["lineas"][1]["envios_reales"] == con_real["lineas"][1]["envios_reales"]


class TestEnvioDeCatalogo:
    """The same owner rule on the shipping items of the catalogue (460, 2953): one without a carrier cost takes the
    real cost of the shipment of its order number."""

    GASTOS, TIENDA = (460, "Gastos de Envio"), (2953, "Envio tienda nube")

    def _costos(self, db) -> dict[tuple[str, int], list[float]]:
        return {(f["tipo"], f["numero"]): [ln["costo"] for ln in f["lineas"]] for f in _listar(db).operaciones}

    @pytest.mark.parametrize("costo", ["costo_d", "costo"])
    @pytest.mark.parametrize("linea", [GASTOS, TIENDA])
    def test_the_shipment_of_its_order_number_costs_the_line(self, db, linea, costo):
        _venta(db, 1, pedido=70, lineas=(linea,))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        (fila,) = _listar(db, costo=costo).operaciones
        _, envio = fila["lineas"]  # no row of its own
        base = 63900.0 if costo == "costo_d" else 60000.0
        assert (envio["precio"], envio["costo"], envio["total_gauss"]) == (1000.0, 5000.0, -4000.0)
        assert envio["fuente_costo_envio"] == "real_manual"
        assert [e["shipping_id"] for e in envio["envios_reales"]] == ["MAN_11"]
        for figuras in (fila, _listar(db, costo=costo).totales):
            assert (figuras["costo"], figuras["total_gauss"]) == (base + 5000, 96000 - base)
        ln = db.get(VentaFueraOperacionLinea, envio["id"])
        assert listado.linea_listado(db, ln, True, costo) == envio

    def test_one_line_takes_it_the_one_that_carries_the_shipment(self, db):
        _venta(db, 1, pedido=70, lineas=((None, "Envio a mano"), self.GASTOS, self.TIENDA))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert self._costos(db) == {("Fc", 1): [63900.0, 0.0, 0.0, 5000.0]}

    def test_two_invoices_of_one_order_that_charge_it_count_it_once(self, db):
        for ct in (1, 2):
            _venta(db, ct, pedido=70, lineas=(self.GASTOS,))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert self._costos(db) == {("Fc", 1): [63900.0, 2500.0], ("Fc", 2): [63900.0, 2500.0]}

    def test_a_credit_note_keeps_the_cost_and_a_new_invoice_takes_it(self, db):
        _venta(db, 1, pedido=70, lineas=(self.GASTOS,))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _venta(db, 2, pedido=70, tipo="Nc", precio="-100000", lineas=(self.GASTOS,))
        _sync(db)
        nota = [-63900.0, 0.0]
        assert self._costos(db) == {("Fc", 1): [63900.0, 5000.0], ("Nc", 2): nota}
        _venta(db, 3, pedido=70, lineas=(self.GASTOS,))
        _sync(db)
        assert self._costos(db) == {("Fc", 1): [63900.0, 0.0], ("Nc", 2): nota, ("Fc", 3): [63900.0, 5000.0]}

    def test_a_tienda_nube_sale_with_its_carrier_cost_keeps_its_numbers(self, db):
        _venta(db, 1, pedido=70, lineas=((*self.TIENDA, "3200"),))
        _venta(db, 2, pedido=71, lineas=((*self.TIENDA, "3200"),))
        _venta(db, 3, pedido=71, tipo="Nc", precio="-100000", lineas=((*self.TIENDA, "-3200"),))
        antes = _listar(db)
        for pedido in (70, 71):
            _envio(db, pedido, manual_soh_id=pedido, manual_bra_id=1)
        _sync(db)
        ahora = _listar(db)
        assert (ahora.operaciones, ahora.totales) == (antes.operaciones, antes.totales)

    @pytest.mark.parametrize("costo, cuenta", [("1", 5000.0), ("800", 800.0)])
    def test_a_real_cost_typed_by_a_user_wins_and_a_symbolic_one_does_not(self, db, costo, cuenta):
        op = _venta(db, 1, pedido=70, lineas=((*self.GASTOS, "1"),))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _sync(db)
        assert self._costos(db) == {("Fc", 1): [63900.0, 5000.0]}
        # As `overrides.guardar` leaves it on a line whose product is known.
        db.execute(
            text(
                "INSERT INTO ventas_fuera_linea_overrides (origen, empresa, tipo, letra, punto_venta, numero, renglon, "
                "item_id, costo_unitario, articulo, cantidad, precio, estado) VALUES "
                "('gbp', 'DEMO', 'Fc', 'A', 9, 1, 2, 460, :c, 'Gastos de Envio', 1, 1000, 'aplicado')"
            ),
            {"c": costo},
        )
        db.execute(
            text(
                "UPDATE ventas_fuera_operacion_lineas SET override_estado = 'aplicado', precio_costo = :c "
                "WHERE operacion_id = :op AND renglon = 2"
            ),
            {"op": op, "c": costo},
        )
        db.commit()
        assert self._costos(db) == {("Fc", 1): [63900.0, cuenta]}

    @pytest.mark.parametrize("dia, costo", [(date(2026, 9, 30), 0.0), (date(2026, 10, 1), 5000.0)])
    def test_only_since_october(self, db, dia, costo):
        _venta(db, 1, pedido=70, fecha=dia, lineas=(self.GASTOS,))
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, fecha=dia)
        _sync(db, todo=True)
        ln = db.scalars(select(VentaFueraOperacionLinea).where(VentaFueraOperacionLinea.item_id == 460)).one()
        assert listado.linea_listado(db, ln, True)["costo"] == costo


class TestEndpoints:
    def _client(self, engine: Engine, permisos: set[str]) -> TestClient:
        app = FastAPI()
        app.include_router(ventas_fuera_pdf.router, prefix="/api")
        fabrica = sessionmaker(bind=engine, autoflush=False)

        def sesion() -> Iterator[Session]:
            with fabrica() as session:
                yield session

        app.dependency_overrides[get_db] = app.dependency_overrides[get_async_db] = sesion
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=7, es_superadmin=False, sm_id=None, _permisos_cache=set(permisos)
        )
        return TestClient(app)

    def _pregunta(self, client: TestClient, **filtros) -> dict:
        rango = {"desde": "2026-12-01", "hasta": "2026-12-31", **filtros}
        respuesta = client.get(f"{BASE}/operaciones/listado", params=rango)
        assert respuesta.status_code == 200, respuesta.text
        return respuesta.json()["operaciones"][0]

    @pytest.mark.parametrize(
        "accion, estado, costo", [("confirmar", "confirmado", 68900.0), ("rechazar", "rechazado", 63900.0)]
    )
    def test_the_answer_from_the_list(self, db, engine, accion, estado, costo):
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900)
        _sync(db)
        client = self._client(engine, TODOS)
        op = self._pregunta(client, envio_por_confirmar=True)
        envio = op["envio_por_confirmar"]
        assert (envio["shipping_id"], envio["fecha_envio"], envio["costo"]) == ("MAN_11", "2026-12-18", 5000.0)
        respuesta = client.post(f"{BASE}/envios/{envio['id']}/{accion}")
        assert (respuesta.status_code, respuesta.json()) == (200, {"id": envio["id"], "estado": estado})
        op = self._pregunta(client)
        assert (op["envio_por_confirmar"], op["costo"]) == (None, costo)
        assert client.post(f"{BASE}/envios/{envio['id']}/{accion}").status_code == 409
        assert client.post(f"{BASE}/envios/{envio['id'] + 1}/{accion}").status_code == 404

    @pytest.mark.parametrize("falta", [SUBIR, EDITAR, COSTO])
    def test_it_needs_what_a_manual_cost_needs(self, db, engine, falta):
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900)
        _sync(db)
        envio = db.execute(text("SELECT id FROM ventas_fuera_envios")).scalar_one()
        client = self._client(engine, TODOS - {falta})
        for accion in ("confirmar", "rechazar"):
            assert client.post(f"{BASE}/envios/{envio}/{accion}").status_code == 403
        assert _guardados(db)[1, 11][0] == "probable"

    def test_without_ver_costo_no_shipping_cost_is_sent(self, db, engine):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        _venta(db, 2, cliente=901)
        _envio(db, 12, manual_cust_id=901)
        _sync(db)
        client = self._client(engine, {VER, "ventas_fuera.ver_todos_vendedores"})
        body = client.get(f"{BASE}/operaciones/listado", params={"desde": "2026-12-01", "hasta": "2026-12-31"})
        assert body.status_code == 200
        assert "5000" not in body.text


def _marcar_gbp(db: Session) -> None:
    db.execute(
        text(
            "INSERT INTO ventas_fuera_gbp_respaldos (desde, hasta, datos, aplicado_at) "
            "VALUES ('2026-10-01', '2026-12-31', '{}', now())"
        )
    )
    db.commit()


class TestWorker:
    def _run(self, engine: Engine, monkeypatch):
        @contextmanager
        def sesion() -> Iterator[Session]:
            with sessionmaker(bind=engine)() as session, session.begin():
                yield session

        monkeypatch.setattr(handler, "get_background_db", sesion)
        ctx = SimpleNamespace(deadline=datetime.now(UTC) + timedelta(minutes=1))
        return handler.VentasFueraEnviosHandler(hoy=lambda: HOY).run(ctx)

    def test_ties_once_the_sales_come_from_gbp(self, db, engine, monkeypatch):
        _venta(db, 1, pedido=70)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1)
        assert self._run(engine, monkeypatch).detail == {"skipped": "sin_aplicar"}
        assert _guardados(db) == {}
        db.rollback()
        _marcar_gbp(db)
        assert self._run(engine, monkeypatch).detail == {"facturas": 1, "cambios": 1}
        assert _guardados(db) == {(1, 11): ("seguro", TARIFA)}


class TestScript:
    def test_dry_run_then_apply(self, db, engine, monkeypatch, capsys):
        _marcar_gbp(db)
        _venta(db, 1, pedido=70, fecha=VIEJA)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, fecha=VIEJA)
        _venta(db, 2, pedido=71, fecha=VIEJA, lineas=((None, "Envio a mano", "900"),))
        _envio(db, 12, manual_soh_id=71, manual_bra_id=1, fecha=VIEJA)
        monkeypatch.setattr(script, "SessionLocal", sessionmaker(bind=engine))
        script.main([])
        salida = capsys.readouterr().out
        assert "reciben costo de envio real: 1 ventas, $ 5,000.00" in salida
        assert "ya cobran envio (no cambian): 1" in salida
        # Two sales of 100,000 at 63,900 and a hand typed shipping of 1,000 at 900: 72,300 before, 5,000 less after
        assert "72,300.00 -> 67,300.00   56.18% -> 50.34%" in salida
        assert "dry run: nothing written" in salida
        assert _guardados(db) == {}
        db.rollback()
        script.main(["--aplicar"])
        assert "written: 2 ties" in capsys.readouterr().out
        assert _guardados(db) == {(1, 11): ("seguro", TARIFA), (2, 12): ("seguro", TARIFA)}
        totales = listado.listar(db, listado.Filtros(desde=VIEJA, hasta=VIEJA), True).totales
        assert (totales["total_gauss"], totales["markup"]) == (67300.0, 50.34)

    def test_the_report_takes_out_what_moves_to_another_invoice(self, db, engine, monkeypatch, capsys):
        _marcar_gbp(db)
        _venta(db, 1, pedido=70, fecha=VIEJA)
        _envio(db, 11, manual_soh_id=70, manual_bra_id=1, fecha=VIEJA)
        _sync(db, todo=True)
        _venta(db, 2, pedido=70, tipo="Nc", precio="-100000", fecha=VIEJA)
        _venta(db, 3, pedido=70, fecha=VIEJA)
        monkeypatch.setattr(script, "SessionLocal", sessionmaker(bind=engine))
        script.main([])
        # One standing sale of 100,000 at 63,900 less its 5,000: the same before and after.
        assert "31,100.00 -> 31,100.00" in capsys.readouterr().out

    def test_the_report_counts_a_withdrawn_question_as_removed(self, db, engine, monkeypatch, capsys):
        _marcar_gbp(db)
        _venta(db, 1)
        _envio(db, 11, manual_cust_id=900)
        _sync(db)
        db.execute(text("UPDATE etiquetas_envio SET sale_order_id = 40"))
        db.commit()
        monkeypatch.setattr(script, "SessionLocal", sessionmaker(bind=engine))
        script.main([])
        salida = capsys.readouterr().out
        assert "envio atado sin costo real todavia: 0" in salida
        assert "vinculos que se quitan o bajan de costo: 1" in salida

    def test_the_report_with_the_lines_typed_by_hand(self, db, engine, monkeypatch, capsys):
        _marcar_gbp(db)
        lineas = (*A_MANO, (None, "Envio moto", "900"), (460, "Gastos de Envio"))
        for ct, linea in enumerate(lineas, start=1):
            _venta(db, ct, pedido=70 + ct, fecha=VIEJA, lineas=(linea,))
            _envio(db, 10 + ct, manual_soh_id=70 + ct, manual_bra_id=1, fecha=VIEJA)
        monkeypatch.setattr(script, "SessionLocal", sessionmaker(bind=engine))
        antes = _listar(db).totales
        db.rollback()
        script.main([])
        salida = capsys.readouterr().out
        assert "reciben costo de envio real: 3 ventas, $ 15,000.00" in salida
        assert (
            "en su linea de envio, a mano o de catalogo (nuevas y ya atadas): 3 ventas, $ 15,000.00 en lugar de $ 1.00"
            in salida
        )
        assert "con un costo propio en la linea escrita a mano (quedan afuera): 1" in salida
        assert "Fc A 9-3: Envio moto, ARS 900.00" in salida
        script.main(["--aplicar"])
        despues = _listar(db).totales
        assert f"{antes['total_gauss']:,.2f} -> {despues['total_gauss']:,.2f}" in salida
        # After: the 5,000 of each sale, the $ 1 gone and the charge of the two lines at $ 0 counted
        assert f"{despues['total_gauss'] / despues['costo'] * 100:.2f}%" in salida
