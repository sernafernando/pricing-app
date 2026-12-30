"""Lending WhatsApp chats (owner 30/12): the loans that exist stay read-only, a whole line can be lent (one open loan
per person and line), and `whatsapp.prestar` is seeded for administrators only. The downgrade removes exactly that.
Runs in a throwaway Postgres schema next to bare stand-ins of the permission tables."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import exc, text

from tests.migrations.test_migration_whatsapp_responder_accesos_postgres import _GRANTED, _OVERRIDES
from tests.migrations.test_migration_whatsapp_responder_accesos_postgres import _build as _build_loans
from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270230_whatsapp_lend_chats"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_LOAN = "INSERT INTO whatsapp_accesos_cliente (usuario_id, cust_id, phone_id, revocado_at) VALUES (2, {}, 1, {})"


def _build(eng) -> None:
    _build_loans(eng)
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE whatsapp_envios (id SERIAL PRIMARY KEY, chat_id BIGINT)"))
        conn.execute(text(_LOAN.format(100, "NULL")))
        conn.execute(
            text(
                "CREATE TABLE crm_clasificaciones (id SERIAL PRIMARY KEY, whatsapp_chat_id BIGINT, fecha DATE, "
                "usuario_id INTEGER, tipo TEXT, clasificado_at TIMESTAMPTZ DEFAULT clock_timestamp())"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX uq_crm_clasificaciones_chat_fecha_clase ON crm_clasificaciones "
                "(whatsapp_chat_id, fecha) WHERE tipo NOT IN ('no_correspondia', 'contactado_mail')"
            )
        )
    run_migration(eng, "upgrade", _PATH)


def test_it_hangs_from_the_single_head() -> None:
    script = _script_directory()
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_stored_loans_stay_read_only_a_line_is_lent_once_and_only_admin_may_lend() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            antes = "SELECT cust_id, puede_responder, responder_phone_id FROM whatsapp_accesos_cliente"
            assert [tuple(r) for r in conn.execute(text(antes))] == [(100, False, None)]
            assert ("ADMIN", "whatsapp.prestar") in [tuple(r) for r in conn.execute(text(_GRANTED))]
            responder = "SELECT descripcion FROM permisos WHERE codigo = 'whatsapp.responder'"
            assert "un compañero le prestó" in conn.execute(text(responder)).scalar_one()
            assert "whatsapp.prestar" not in [r[1] for r in conn.execute(text(_OVERRIDES))]
            conn.execute(text(_LOAN.format("NULL", "NOW()")))  # one taken away stays as history
            conn.execute(text(_LOAN.format("NULL", "NULL")))  # the whole line, next to a customer's loan
        with pytest.raises(exc.IntegrityError), eng.begin() as conn:
            conn.execute(text(_LOAN.format("NULL", "NULL")))

        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM permisos WHERE codigo = 'whatsapp.prestar'")).scalar() == 0
            assert "Nunca en la línea de otro vendedor" in conn.execute(text(responder)).scalar_one()
            assert [r[0] for r in conn.execute(text("SELECT cust_id FROM whatsapp_accesos_cliente"))] == [100]
        with pytest.raises(exc.IntegrityError), eng.begin() as conn:
            conn.execute(text(_LOAN.format("NULL", "NULL")))
        run_migration(eng, "upgrade", _PATH)


@pytest.mark.postgres
def test_a_chats_day_takes_a_class_of_each_seller_and_going_back_keeps_the_newest() -> None:
    clase = (
        "INSERT INTO crm_clasificaciones (whatsapp_chat_id, fecha, usuario_id, tipo) VALUES (1, '2026-12-30', {}, '{}')"
    )
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(clase.format(1, "cotizacion")))
            conn.execute(text(clase.format(2, "seguimiento")))
            conn.execute(text(clase.format(1, "no_correspondia")))  # a closing mark is another row
        with pytest.raises(exc.IntegrityError), eng.begin() as conn:
            conn.execute(text(clase.format(1, "incidente")))
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            quedan = conn.execute(text("SELECT tipo FROM crm_clasificaciones ORDER BY id")).scalars().all()
        assert quedan == ["seguimiento", "no_correspondia"]
        with pytest.raises(exc.IntegrityError), eng.begin() as conn:
            conn.execute(text(clase.format(3, "incidente")))
