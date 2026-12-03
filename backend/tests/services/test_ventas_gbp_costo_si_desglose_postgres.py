"""`ventas_gbp_costo_si._desglosado`: a GBP sale breaks a combo down when every PART of it is another line of the
same transaction. A notebook variant's discount component (-1, stored since the BOM keeps negative quantities) is not
a part: the same rule as `costo_erp.combos_desglosados` for the PDF, or the combo line and its parts would both carry
the cost (verifier probe, 2026-11-30)."""

from __future__ import annotations

import uuid
from typing import Iterator

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.models.combo_componente import ComboComponenteHistorial
from app.services.ventas_fuera_pdf.costo_erp import combos_desglosados
from app.services.ventas_gbp_costo_si import _desglosado
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

VARIANTE, BASE, DISCO, DESCUENTO, CT = 10, 1, 2, 3, 77


@pytest.fixture()
def engine() -> Iterator[Engine]:
    """A throwaway schema with only the tables the fragment reads."""
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"gbp_desglose_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    with engine.begin() as conn:
        # The dated bill of materials (#2452): empty, so every combo reads today's pairs.
        ComboComponenteHistorial.__table__.create(bind=conn)
        conn.execute(
            text("CREATE TABLE combo_componentes (combo_item_id int, componente_item_id int, cantidad numeric(18,4))")
        )
        conn.execute(
            text(
                "CREATE TABLE tb_item_transactions (comp_id int, ct_transaction int, it_transaction int, item_id int,"
                " it_item_id_origin int, item_idfrompreinvoice int, it_isassociation boolean, it_order int,"
                " it_isassociationgroup boolean)"
            )
        )
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _venta(engine: Engine, *items: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO combo_componentes VALUES (:v, :b, 1), (:v, :d, 1), (:v, :x, -1)"),
            {"v": VARIANTE, "b": BASE, "d": DISCO, "x": DESCUENTO},
        )
        for it, item in enumerate(items, start=1):
            conn.execute(
                text("INSERT INTO tb_item_transactions VALUES (1, :ct, :it, :item, NULL, NULL, false, 1, NULL)"),
                {"ct": CT, "it": it, "item": item},
            )


def _gbp(engine: Engine) -> bool:
    with Session(engine) as db:
        return db.execute(text(f"SELECT {_desglosado(str(VARIANTE), '1', str(CT))}")).scalar()


def test_a_variant_with_its_parts_but_no_discount_line_is_broken_down_like_the_pdf_rule(engine: Engine) -> None:
    _venta(engine, VARIANTE, BASE, DISCO)

    with Session(engine) as db:
        pdf = combos_desglosados(db, {CT: [VARIANTE, BASE, DISCO]})

    assert _gbp(engine) is True
    assert pdf == {CT: {VARIANTE}}


def test_a_variant_missing_a_part_is_not_broken_down(engine: Engine) -> None:
    _venta(engine, VARIANTE, BASE)

    assert _gbp(engine) is False
