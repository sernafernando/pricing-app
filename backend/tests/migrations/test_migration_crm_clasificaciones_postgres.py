"""`20270119_crm_clasificaciones` (CRM D4 PR 2b, plan §9): the seller's class of each call (one row per Anura call)
and of each WhatsApp conversation (one row per chat and day). The database enforces the five classes, the origin
matching exactly one reference, and one class per item. A new table only; the downgrade drops it. Runs in a
throwaway Postgres schema next to bare stand-ins of the tables it references."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270119_crm_clasificaciones"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE usuarios (id SERIAL PRIMARY KEY, username VARCHAR(100) UNIQUE)",
    "CREATE TABLE anura_llamadas (id BIGSERIAL PRIMARY KEY)",
    "CREATE TABLE whatsapp_chats (id BIGSERIAL PRIMARY KEY)",
    "INSERT INTO usuarios (username) VALUES ('dmendoza')",
    "INSERT INTO anura_llamadas (id) VALUES (3000000001), (3000000002)",
    "INSERT INTO whatsapp_chats (id) VALUES (3000000005)",
]
_INSERT = (
    "INSERT INTO crm_clasificaciones (usuario_id, fecha, origen, anura_llamada_id, whatsapp_chat_id, tipo) "
    "VALUES (1, '{fecha}', '{origen}', {llamada}, {chat}, '{tipo}')"
)
_TABLE = (
    "SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() "
    "AND table_name = 'crm_clasificaciones'"
)


def _fila(fecha="2026-12-09", origen="llamada", llamada="3000000001", chat="NULL", tipo="cotizacion") -> str:
    return _INSERT.format(fecha=fecha, origen=origen, llamada=llamada, chat=chat, tipo=tipo)


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_right_after_the_daily_activity_and_is_an_ancestor_of_the_single_head() -> None:
    script = _script_directory()
    # Assigned by the orchestrator: 0111 daily activity (2a) -> 0119 this -> 0112 W4.
    assert script.get_revision(REVISION).down_revision == "20270111_crm_actividad_diaria"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_one_class_per_call_and_per_chat_day_valid_values_only_and_dropped_on_downgrade() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_fila()))
            conn.execute(text(_fila(origen="whatsapp", llamada="NULL", chat="3000000005", tipo="seguimiento")))
            # The same chat on another day is another conversation.
            conn.execute(
                text(_fila(fecha="2026-12-10", origen="whatsapp", llamada="NULL", chat="3000000005", tipo="incidente"))
            )
            # Owner L5: an unanswered chat that needed no answer.
            conn.execute(
                text(
                    _fila(
                        fecha="2026-12-11", origen="whatsapp", llamada="NULL", chat="3000000005", tipo="no_correspondia"
                    )
                )
            )
            fila = conn.execute(
                text("SELECT clasificado_at IS NOT NULL FROM crm_clasificaciones WHERE anura_llamada_id IS NOT NULL")
            ).scalar_one()
            assert fila is True
        for invalido in (
            _fila(fecha="2026-12-10"),  # the same call twice, even on another day
            _fila(origen="whatsapp", llamada="NULL", chat="3000000005"),  # the same chat and day twice
            _fila(llamada="3000000002", tipo="venta"),  # not one of the five classes
            _fila(llamada="3000000002", tipo="no_correspondia"),  # the no-answer mark is for chats only
            _fila(llamada="3000000002", chat="3000000005"),  # both references
            _fila(origen="whatsapp", llamada="3000000002"),  # origin and reference disagree
            _fila(origen="email", llamada="NULL", chat="NULL"),  # no reference, unknown origin
            _fila(llamada="999"),  # a call that does not exist
        ):
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    conn.execute(text(invalido))
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM anura_llamadas WHERE id = 3000000001"))
            # A call removed upstream takes its class with it.
            assert conn.execute(text("SELECT count(*) FROM crm_clasificaciones")).scalar_one() == 3
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text(_TABLE)).scalar_one() == 0
