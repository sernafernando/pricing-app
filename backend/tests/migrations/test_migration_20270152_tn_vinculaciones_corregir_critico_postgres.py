"""`20270152_tn_vinculaciones_corregir_critico`: `tn.vinculaciones.corregir` becomes critical (like
`admin.gestionar_tn_publicacion`); `tn.vinculaciones.ver` stays non-critical; the downgrade restores the flag.
Runs in a throwaway Postgres schema on top of `20270149_tn_vinculaciones` and bare stand-ins of its tables."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy import text

from tests.migrations.test_migration_20270149_tn_vinculaciones_postgres import _build as build_20270149
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270152_tn_vinculaciones_corregir_critico"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_CRITICOS = "SELECT codigo, es_critico FROM permisos WHERE codigo LIKE 'tn.vinculaciones.%' ORDER BY codigo"
_GRANTED = "SELECT COUNT(*) FROM roles_permisos_base"


def _module():
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_chains_onto_the_tables_migration() -> None:
    module = _module()
    assert (module.revision, module.down_revision) == (REVISION, "20270151_productos_oculto_categoria")


def test_upgrade_makes_only_corregir_critical_and_downgrade_restores_it() -> None:
    with throwaway_schema(build_20270149) as eng:
        with eng.connect() as conn:
            assert conn.execute(text(_CRITICOS)).all() == [
                ("tn.vinculaciones.corregir", False),
                ("tn.vinculaciones.ver", False),
            ]
            grants = conn.execute(text(_GRANTED)).scalar()

        run_migration(eng, "upgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text(_CRITICOS)).all() == [
                ("tn.vinculaciones.corregir", True),
                ("tn.vinculaciones.ver", False),
            ]
            assert conn.execute(text(_GRANTED)).scalar() == grants

        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            assert conn.execute(text(_CRITICOS)).all() == [
                ("tn.vinculaciones.corregir", False),
                ("tn.vinculaciones.ver", False),
            ]
            assert conn.execute(text(_GRANTED)).scalar() == grants
