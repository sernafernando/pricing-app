"""`scripts/sync_tiendanube_orders.py`: one bad record never stops the rest of the batch, an error line never carries
the order JSON (PII), and a TN order id above 2**31 - 1 is stored once the column is BIGINT.

Incident 2026-12-10: TN order ids crossed int4. The first one raised NumericValueOutOfRange and, with no per-record
rollback, every later record of every run failed with PendingRollbackError, so the mirror stopped at 2026-12-09."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.services.ml_ads.test_contributions_migration import throwaway_schema

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sync_tiendanube_orders.py"
BIG_ID = 2_153_740_153  # a real-size TN order id, above int4


def _table(order_id_type: str) -> str:
    return (
        "CREATE TABLE tb_tiendanube_orders (comp_id INTEGER NOT NULL, tno_id BIGINT NOT NULL, tno_cd TIMESTAMP, "
        f"tn_id INTEGER, tno_orderid {order_id_type}, tno_json TEXT, bra_id INTEGER, soh_id BIGINT, cust_id INTEGER, "
        "tno_iscancelled BOOLEAN, created_at TIMESTAMP, updated_at TIMESTAMP, PRIMARY KEY (comp_id, tno_id))"
    )


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("sync_tiendanube_orders", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _record(tno_id: int, order_id: int, email: str = "buyer@example.com") -> dict:
    return {
        "comp_id": 1,
        "tno_id": tno_id,
        "tno_cd": "2026-12-10T10:00:00",
        "tn_id": 1,
        "tno_orderID": order_id,
        "tno_JSon": json.dumps({"id": order_id, "number": tno_id, "contact_email": email}),
        "bra_id": 45,
        "soh_id": None,
        "cust_id": 7,
        "tno_isCancelled": False,
    }


def _stored(eng) -> list[tuple[int, int]]:
    with eng.connect() as conn:
        return [tuple(r) for r in conn.execute(text("SELECT tno_id, tno_orderid FROM tb_tiendanube_orders ORDER BY 1"))]


@pytest.mark.postgres
def test_a_bad_record_is_skipped_and_the_rest_are_stored(script, capsys) -> None:
    """On the old int4 column the big id fails; the records before and after it are still stored."""
    with throwaway_schema(lambda eng: _run(eng, _table("INTEGER"))) as eng:
        with Session(bind=eng) as db:
            counts = script.procesar_registros(db, [_record(1, 100), _record(2, BIG_ID), _record(3, 300)])
            db.commit()
        assert counts == {"nuevos": 2, "actualizados": 0, "errores": 1}
        assert _stored(eng) == [(1, 100), (3, 300)]
    out = capsys.readouterr().out
    assert "Error procesando registro 2" in out
    assert "NumericValueOutOfRange" in out
    assert "buyer@example.com" not in out  # the SQL parameters (the order JSON) are never printed
    assert "PendingRollbackError" not in out


@pytest.mark.postgres
def test_a_big_order_id_is_stored_on_bigint_and_updated_in_place(script) -> None:
    with throwaway_schema(lambda eng: _run(eng, _table("BIGINT"))) as eng:
        with Session(bind=eng) as db:
            assert script.procesar_registros(db, [_record(2, BIG_ID)]) == {"nuevos": 1, "actualizados": 0, "errores": 0}
            db.commit()
            changed = _record(2, BIG_ID)
            changed["tno_isCancelled"] = True
            assert script.procesar_registros(db, [changed]) == {"nuevos": 0, "actualizados": 1, "errores": 0}
            db.commit()
        assert _stored(eng) == [(2, BIG_ID)]
        with eng.connect() as conn:
            assert conn.execute(text("SELECT tno_iscancelled FROM tb_tiendanube_orders")).scalar_one() is True


@pytest.mark.postgres
def test_a_record_without_keys_is_counted_without_printing_it(script, capsys) -> None:
    with throwaway_schema(lambda eng: _run(eng, _table("BIGINT"))) as eng:
        with Session(bind=eng) as db:
            bad = _record(5, 500)
            bad["comp_id"] = None
            assert script.procesar_registros(db, [bad, _record(6, 600)]) == {
                "nuevos": 1,
                "actualizados": 0,
                "errores": 1,
            }
            db.commit()
        assert _stored(eng) == [(6, 600)]
    assert "buyer@example.com" not in capsys.readouterr().out


def _run(eng, statement: str) -> None:
    with eng.begin() as conn:
        conn.execute(text(statement))
