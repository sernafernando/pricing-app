"""Which requests to ARCA `pricing_bridge_invoice` settles before sending another one, on a real Postgres."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.services.odoo.test_odoo_arca_addon import arca

pytestmark = pytest.mark.postgres


def test_an_approved_request_without_its_cae_saved_is_still_unsettled(pg_db) -> None:
    pg_db.execute(text("CREATE TEMP TABLE account_move (id int, afip_auth_code varchar)"))
    pg_db.execute(
        text("CREATE TEMP TABLE pricing_afip_request (id int, move_id int, journal_id int, doc_type text, state text)")
    )
    pg_db.execute(text("INSERT INTO account_move VALUES (1, '86000000000001'), (2, NULL), (3, NULL)"))
    pg_db.execute(
        text(
            "INSERT INTO pricing_afip_request VALUES (10, 1, 8, '6', 'issued'), (11, 2, 8, '6', 'issued'), "
            "(12, 3, 8, '6', 'open'), (13, 3, 8, '6', 'absent'), (14, 3, 8, '6', 'rejected'), "
            "(15, 3, 8, '6', 'not_issued'), (16, 3, 8, '1', 'open'), (17, 3, 9, '6', 'open'), "
            "(19, 2, 8, '6', 'solved'), (18, 99, 8, '6', 'issued')"  # its invoice is gone: a person has to know
        )
    )
    filas = pg_db.connection().exec_driver_sql(arca.UNSETTLED, (8, "6")).fetchall()
    assert [fila[0] for fila in filas] == [11, 12, 13, 18]
