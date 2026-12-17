"""`20270155_tn_push_pendiente` (tn-vinculaciones, the TN push outbox): the table `tn_push_pendiente` (one row per item
whose TN values must be computed again, with a token) and `tn_vinculos_variante.token_empujado`. The downgrade drops
both. Runs in a throwaway Postgres schema next to a bare stand-in of `tn_vinculos_variante`."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270155_tn_push_pendiente"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_STUBS = [
    "CREATE TABLE tn_vinculos_variante (tn_variant_id BIGINT PRIMARY KEY, tn_product_id BIGINT NOT NULL, "
    "item_id INTEGER)",
    "INSERT INTO tn_vinculos_variante (tn_variant_id, tn_product_id, item_id) VALUES (1586768712, 385471153, 10)",
]


def _module():
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _STUBS:
            conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def _columnas(conn, tabla: str) -> dict[str, tuple[str, str]]:
    filas = conn.execute(
        text(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :t"
        ),
        {"t": tabla},
    ).all()
    return {nombre: (tipo, nulo) for nombre, tipo, nulo in filas}


def test_chains_after_the_branch_head() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (REVISION, "20270154_tactical_cobranza_verificada")


def test_the_chain_keeps_a_single_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    raiz = _PATH.parents[2]
    config = Config(str(raiz / "alembic.ini"))
    config.set_main_option("script_location", str(raiz / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    [head] = scripts.get_heads()
    assert REVISION in {r.revision for r in scripts.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_creates_the_outbox_and_the_pushed_token() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            assert _columnas(conn, "tn_push_pendiente") == {
                "item_id": ("integer", "NO"),
                "token": ("character varying", "NO"),
                "motivo": ("character varying", "NO"),
                "encolado_at": ("timestamp with time zone", "NO"),
                "intentos": ("integer", "NO"),
                "proximo_intento_at": ("timestamp with time zone", "NO"),
                "ultimo_error": ("text", "YES"),
                "estado": ("character varying", "NO"),
            }
            assert _columnas(conn, "tn_vinculos_variante")["token_empujado"] == ("character varying", "YES")
            conn.execute(
                text(
                    "INSERT INTO tn_push_pendiente (item_id, token, motivo) "
                    "VALUES (10, '0b6f4a8e-5b8f-4f43-9d55-0d0c7e2a1f11', 'stock')"
                )
            )
            fila = conn.execute(
                text("SELECT intentos, encolado_at IS NOT NULL, proximo_intento_at IS NOT NULL FROM tn_push_pendiente")
            ).one()
            assert tuple(fila) == (0, True, True)
            assert conn.execute(text("SELECT token_empujado FROM tn_vinculos_variante")).scalar() is None
        with pytest.raises(IntegrityError), eng.begin() as conn:
            conn.execute(text("INSERT INTO tn_push_pendiente (item_id, token, motivo) VALUES (10, 'x', 'stock')"))


@pytest.mark.postgres
def test_the_downgrade_drops_both_and_keeps_the_links() -> None:
    with throwaway_schema(_build) as eng:
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('tn_push_pendiente')")).scalar() is None
            assert "token_empujado" not in _columnas(conn, "tn_vinculos_variante")
            assert conn.execute(text("SELECT item_id FROM tn_vinculos_variante")).scalar() == 10
