"""What the shipping of a por fuera Tienda Nube invoice cost us (`ventas_fuera_pdf.tn_envio.costos_envio`).

Owner 09/12 (handoffs/tn-descuentos-envios-tarea.md L1-L2): the shipping cost is what the carrier charges us for that
shipment. TN orders go by Flex (our motomensajería, a manual label in Envíos Flex) or by a courier (EnvioPack); with no
real cost, "ponele un estimado en base a envíos anteriores al mismo lugar". The chain, first hit wins:

1. `real_flex`: the Flex label of the TN order (its number in the label comment), at `costo_efectivo`;
2. `real_enviopack`: TN's `shipping_cost_owner` (the checkout quote, VAT included) net of VAT;
3. `estimado_cp` / `estimado_cordon` / `estimado_localidad`: the median cost of the last 90 days of Flex labels to the
   same postcode / cordon / locality, with at least 3 shipments;
4. nothing: no cost (`None`), never a $0.

Real Postgres, every table without foreign keys; every code, name and amount is INVENTED.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterator, Optional

import pytest
from sqlalchemy import Engine, Enum, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateTable

from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.commercial_transaction import CommercialTransaction
from app.models.configuracion import Configuracion
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.operador import Operador
from app.models.tb_customer import TBCustomer
from app.models.tienda_nube_order import TiendaNubeOrder
from app.models.tn_order import TnOrder
from app.models.transporte import Transporte
from app.models.usuario import Usuario
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.services.ventas_fuera_pdf import tn_envio
from app.services.ventas_fuera_pdf.tn_envio import CostoEnvio, costos_envio
from tests.conftest import _patch_pg_types_for_sqlite, _restore_pristine_pg_types
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

TABLAS = [
    VentaFueraOperacion.__table__,
    CommercialTransaction.__table__,
    TiendaNubeOrder.__table__,
    TnOrder.__table__,
    EtiquetaEnvio.__table__,
    Logistica.__table__,
    Transporte.__table__,
    LogisticaCostoCordon.__table__,
    CodigoPostalCordon.__table__,
    TBCustomer.__table__,
    Configuracion.__table__,
    Operador.__table__,  # a label eager-loads its operator and users
    Usuario.__table__,
]
FECHA = date(2026, 11, 20)
MOTO = "table_7537269"
ENVIOPACK = "enviopack_D_N"
CP, OTRO_CP, CP_INTERIOR = "1824", "1832", "5000"


def _crear(engine: Engine) -> None:
    """Without foreign keys: the resolver only reads these tables."""
    _restore_pristine_pg_types(TABLAS)
    try:
        with engine.begin() as conn:
            for table in TABLAS:
                for column in table.columns:
                    if isinstance(column.type, Enum):
                        column.type.create(bind=conn, checkfirst=True)
                conn.execute(CreateTable(table, include_foreign_key_constraints=[]))
            conn.execute(
                text(
                    "INSERT INTO logisticas (id, nombre, activa) VALUES (1, 'MOTO UNO', true);"
                    "INSERT INTO cp_cordones (codigo_postal, localidad, cordon) VALUES "
                    f"('{CP}', 'Lanus', 'Cordón 1'), ('{OTRO_CP}', 'Lomas', 'Cordón 1'), "
                    f"('{CP_INTERIOR}', 'Cordoba', NULL), ('5001', 'Cordoba', NULL);"
                    # The tariff in force on the shipping date, and a later raise that must not apply to it.
                    "INSERT INTO logistica_costo_cordon (logistica_id, cordon, costo, vigente_desde) VALUES "
                    "(1, 'Cordon 1', 5000, '2026-01-01'), (1, 'Cordon 1', 9000, '2026-12-01')"
                )
            )
    finally:
        _patch_pg_types_for_sqlite()


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema("tn_envio", [], after=_crear) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE ventas_fuera_operaciones, tb_commercial_transactions, tb_tiendanube_orders, tn_orders, "
                "etiquetas_envio, tb_customer"
            )
        )


def _factura(engine: Engine, op_id: int, *, soh: Optional[int] = None, cust: Optional[int] = None) -> None:
    """A por fuera Fc B 3-<op_id> and its ERP transaction (same letter, point of sale and number)."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, "
                "punto_venta, numero, fecha, importe, saldo, total_lineas, recargo_financiero, origen) VALUES "
                "(:id, 1, 'EMPRESA', 'V', 'CLIENTE', 'Fc', 'B', 3, :id, :f, 0, 0, 0, 0, 'pdf')"
            ),
            {"id": op_id, "f": FECHA},
        )
        conn.execute(
            text(
                "INSERT INTO tb_commercial_transactions (ct_transaction, comp_id, bra_id, ct_kindof, ct_pointofsale, "
                "ct_docnumber, ct_date, ct_soh_id, ct_soh_bra_id, cust_id) VALUES "
                "(:tx, 1, 1, 'B', 3, :doc, :f, :soh, 1, :cust)"
            ),
            {"tx": 900000 + op_id, "doc": f"{op_id:08d}", "f": FECHA, "soh": soh, "cust": cust},
        )


def _orden_tn(
    engine: Engine,
    soh: int,
    numero: int,
    opcion: str,
    *,
    zip_code: str = CP,
    costo_owner: Optional[str] = None,
) -> None:
    raw = {"number": numero, "shipping_address": {"zipcode": zip_code}}
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tb_tiendanube_orders (comp_id, tno_id, tno_orderid, soh_id, bra_id) "
                "VALUES (1, :soh, :oid, :soh, 1)"
            ),
            {"soh": soh, "oid": 70000 + numero},
        )
        conn.execute(
            text(
                "INSERT INTO tn_orders (tn_order_id, number, tn_updated_at, raw, shipping_option_code, "
                "shipping_cost_owner) VALUES (:oid, :n, now(), CAST(:raw AS jsonb), :opt, :owner)"
            ),
            {"oid": 70000 + numero, "n": numero, "raw": json.dumps(raw), "opt": opcion, "owner": costo_owner},
        )


def _etiqueta(
    engine: Engine,
    shipping_id: str,
    *,
    comentario: Optional[str] = None,
    zip_code: str = CP,
    fecha: date = FECHA,
    override: Optional[str] = None,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO etiquetas_envio (shipping_id, fecha_envio, logistica_id, es_manual, manual_zip_code, "
                "manual_comment, costo_override) VALUES (:s, :f, 1, true, :z, :c, :o)"
            ),
            {"s": shipping_id, "f": fecha, "z": zip_code, "c": comentario, "o": override},
        )


def _historia(engine: Engine, zip_code: str, *costos: str) -> None:
    """Earlier Flex shipments to `zip_code`, each at the given cost (an override, so any postcode resolves)."""
    for i, costo in enumerate(costos):
        _etiqueta(engine, f"H_{zip_code}_{i}", zip_code=zip_code, fecha=FECHA - timedelta(days=10 + i), override=costo)


class TestReal:
    def test_a_flex_order_costs_its_label_at_the_tariff_in_force_on_the_shipping_date(
        self, engine: Engine, db: Session
    ) -> None:
        _factura(engine, 101, soh=5001)
        _orden_tn(engine, 5001, 1501, MOTO)
        _etiqueta(engine, "MAN_1", comentario="TN 1501 - tocar timbre")

        assert costos_envio(db, [101]) == {101: CostoEnvio(Decimal("5000.00"), tn_envio.FUENTE_REAL_FLEX)}

    def test_the_tn_number_must_be_a_whole_token_of_the_comment(self, engine: Engine, db: Session) -> None:
        _factura(engine, 102, soh=5002)
        _orden_tn(engine, 5002, 1502, MOTO)
        _etiqueta(engine, "MAN_2", comentario="pedido 15020")  # another order whose number starts with 1502

        assert costos_envio(db, [102])[102] == CostoEnvio(None, None)

    def test_two_labels_with_the_number_take_the_one_to_the_order_postcode(self, engine: Engine, db: Session) -> None:
        _factura(engine, 103, soh=5003)
        _orden_tn(engine, 5003, 1503, MOTO)
        _etiqueta(engine, "MAN_3A", comentario="1503", zip_code=OTRO_CP, override="7777")
        _etiqueta(engine, "MAN_3B", comentario="1503", override="6000")

        assert costos_envio(db, [103])[103] == CostoEnvio(Decimal("6000.00"), tn_envio.FUENTE_REAL_FLEX)

    def test_a_label_outside_the_shipping_window_is_not_the_order_label(self, engine: Engine, db: Session) -> None:
        _factura(engine, 104, soh=5004)
        _orden_tn(engine, 5004, 1504, MOTO)
        _etiqueta(engine, "MAN_4", comentario="1504", fecha=FECHA - timedelta(days=40))

        assert costos_envio(db, [104])[104] == CostoEnvio(None, None)

    def test_an_enviopack_order_costs_the_tn_owner_cost_net_of_vat(self, engine: Engine, db: Session) -> None:
        _factura(engine, 105, soh=5005)
        _orden_tn(engine, 5005, 1505, ENVIOPACK, costo_owner="12100.00")

        assert costos_envio(db, [105]) == {105: CostoEnvio(Decimal("10000.00"), tn_envio.FUENTE_REAL_ENVIOPACK)}


class TestEstimado:
    def test_without_a_real_cost_the_median_of_the_last_shipments_to_the_same_postcode(
        self, engine: Engine, db: Session
    ) -> None:
        _factura(engine, 201, soh=6001)
        _orden_tn(engine, 6001, 2601, MOTO)
        _historia(engine, CP, "4000", "5500", "9000")

        assert costos_envio(db, [201])[201] == CostoEnvio(Decimal("5500.00"), tn_envio.FUENTE_ESTIMADO_CP)

    def test_with_fewer_than_three_to_the_postcode_the_same_cordon(self, engine: Engine, db: Session) -> None:
        _factura(engine, 202, soh=6002)
        _orden_tn(engine, 6002, 2602, MOTO)
        _historia(engine, CP, "4000")
        _historia(engine, OTRO_CP, "3000", "3500", "8000")

        # Cordón 1 holds both postcodes: 3000, 3500, 4000, 8000 -> median 3750.
        assert costos_envio(db, [202])[202] == CostoEnvio(Decimal("3750.00"), tn_envio.FUENTE_ESTIMADO_CORDON)

    def test_a_postcode_without_cordon_falls_back_to_its_locality(self, engine: Engine, db: Session) -> None:
        _factura(engine, 203, soh=6003)
        _orden_tn(engine, 6003, 2603, MOTO, zip_code=CP_INTERIOR)
        _historia(engine, "5001", "11000", "12000", "13000")

        assert costos_envio(db, [203])[203] == CostoEnvio(Decimal("12000.00"), tn_envio.FUENTE_ESTIMADO_LOCALIDAD)

    def test_shipments_older_than_90_days_or_after_the_invoice_do_not_count(self, engine: Engine, db: Session) -> None:
        _factura(engine, 204, soh=6004)
        _orden_tn(engine, 6004, 2604, MOTO)
        for i, dias in enumerate((-91, 1, 2)):
            _etiqueta(engine, f"V_{i}", fecha=FECHA + timedelta(days=dias), override="4000")

        assert costos_envio(db, [204])[204] == CostoEnvio(None, None)

    def test_an_invoice_without_tn_order_estimates_from_the_erp_customer_postcode(
        self, engine: Engine, db: Session
    ) -> None:
        _factura(engine, 205, cust=77)
        with engine.begin() as conn:
            conn.execute(text(f"INSERT INTO tb_customer (comp_id, cust_id, cust_zip) VALUES (1, 77, 'B{CP}XYZ')"))
        _historia(engine, CP, "4000", "5000", "6000")

        assert costos_envio(db, [205])[205] == CostoEnvio(Decimal("5000.00"), tn_envio.FUENTE_ESTIMADO_CP)


class TestSinCosto:
    def test_nothing_to_go_by_is_no_cost_never_zero(self, engine: Engine, db: Session) -> None:
        _factura(engine, 301)

        assert costos_envio(db, [301]) == {301: CostoEnvio(None, None)}

    def test_an_invoice_with_no_erp_transaction_is_no_cost(self, engine: Engine, db: Session) -> None:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO ventas_fuera_operaciones (id, carga_id, empresa, vendedor, cliente, tipo, letra, "
                    "punto_venta, numero, fecha, importe, saldo, total_lineas, recargo_financiero, origen) VALUES "
                    "(302, 1, 'EMPRESA', 'V', 'CLIENTE', 'Fc', 'B', 3, 302, :f, 0, 0, 0, 0, 'pdf')"
                ),
                {"f": FECHA},
            )
        _historia(engine, CP, "4000", "5000", "6000")

        assert costos_envio(db, [302]) == {302: CostoEnvio(None, None)}

    def test_no_operations_is_an_empty_answer(self, db: Session) -> None:
        assert costos_envio(db, []) == {}
