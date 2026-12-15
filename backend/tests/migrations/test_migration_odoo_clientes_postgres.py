"""`20270141_odoo_clientes` on Postgres (cargador-clientes PR1): the customer record Pricing owns and its map to the
GBP and Odoo ids. Runs in a throwaway schema next to a bare `usuarios`. Every name and document is invented.

What the database itself guarantees:
- ids Pricing mints come from an identity that starts at the own range (10,000,000);
- a GBP id inside the own range is refused, never stored (orchestrator guard 2);
- the document is required and digits only (S3, guard 4), but NOT unique (GBP has duplicates, guard 3);
- one row per GBP customer and per Odoo partner;
- a row is pending to Odoo until it has its partner, and "creado" always has one (S7 retry);
- the downgrade drops it all.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270141_odoo_clientes"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_INSERT = (
    "INSERT INTO odoo_clientes (pricing_cust_id, gbp_cust_id, odoo_partner_id, nombre, documento_tipo, documento, "
    "origen, odoo_estado) VALUES (:pid, :gid, :oid, :nombre, :tipo, :doc, :origen, :estado)"
)
_MINT = "INSERT INTO odoo_clientes (nombre, documento_tipo, documento, origen) VALUES (:nombre, 'DNI', :doc, 'alta')"


def _module():
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build(eng) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO usuarios VALUES (7)"))
    run_migration(eng, "upgrade", _PATH)


def _row(**overrides):
    fila = {
        "pid": 427_001,
        "gid": 427_001,
        "oid": None,
        "nombre": "Cliente Inventado",
        "tipo": "DNI",
        "doc": "12345678",
        "origen": "backfill",
    }
    fila.update(overrides)
    fila.setdefault("estado", "creado" if fila["oid"] else "pendiente")
    return fila


def _refused(eng, sql: str, params: dict) -> None:
    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(text(sql), params)


def test_chains_after_the_compras_sobrantes_permission() -> None:
    """Assigned by the orchestrator (15/12): after #2708's 20270140_compras_sobrantes_permiso."""
    module = _module()
    assert (module.revision, module.down_revision) == (REVISION, "20270140_compras_sobrantes_permiso")


def test_the_migration_and_the_model_share_the_own_range() -> None:
    from app.models.odoo_cliente import RANGO_PROPIO_DESDE

    assert _module().RANGO_PROPIO_DESDE == RANGO_PROPIO_DESDE


@pytest.mark.postgres
def test_pricing_mints_ids_from_the_own_range_and_keeps_gbp_ids_as_given() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row())
            primero = conn.execute(text(_MINT + " RETURNING pricing_cust_id"), {"nombre": "A", "doc": "1"}).scalar()
            segundo = conn.execute(text(_MINT + " RETURNING pricing_cust_id"), {"nombre": "B", "doc": "2"}).scalar()
            gbp = conn.execute(text("SELECT pricing_cust_id FROM odoo_clientes WHERE gbp_cust_id = 427001")).scalar()
        assert (primero, segundo, gbp) == (10_000_000, 10_000_001, 427_001)


@pytest.mark.postgres
def test_a_gbp_id_inside_the_own_range_is_refused() -> None:
    with throwaway_schema(_build) as eng:
        _refused(eng, _INSERT, _row(pid=427_002, gid=10_000_000))
        _refused(eng, _INSERT, _row(pid=427_002, gid=0))


@pytest.mark.postgres
def test_the_document_is_required_and_digits_only_but_not_unique() -> None:
    with throwaway_schema(_build) as eng:
        _refused(eng, _INSERT, _row(doc=None))
        _refused(eng, _INSERT, _row(doc="12.345.678"))
        _refused(eng, _INSERT, _row(doc=""))
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=427_001, gid=427_001))
            conn.execute(text(_INSERT), _row(pid=427_002, gid=427_002))
            assert conn.execute(text("SELECT count(*) FROM odoo_clientes WHERE documento = '12345678'")).scalar() == 2


@pytest.mark.postgres
def test_only_known_document_kinds_and_origins() -> None:
    with throwaway_schema(_build) as eng:
        _refused(eng, _INSERT, _row(tipo="LE"))
        _refused(eng, _INSERT, _row(origen="gbp"))
        with eng.begin() as conn:
            for n, tipo in enumerate(("DNI", "CUIT", "CUIL"), start=1):
                conn.execute(text(_INSERT), _row(pid=n, gid=n, tipo=tipo, origen="alta"))


@pytest.mark.postgres
def test_one_row_per_gbp_customer_and_per_odoo_partner() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=427_001, gid=427_001, oid=55))
        _refused(eng, _INSERT, _row(pid=427_002, gid=427_001))
        _refused(eng, _INSERT, _row(pid=427_002, gid=427_002, oid=55))


@pytest.mark.postgres
def test_the_creator_is_kept_and_survives_the_user_being_deleted() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_MINT), {"nombre": "A", "doc": "1"})
            conn.execute(text("UPDATE odoo_clientes SET creado_por_usuario_id = 7"))
            conn.execute(text("DELETE FROM usuarios WHERE id = 7"))
            fila = conn.execute(text("SELECT creado_por_usuario_id, creado_el FROM odoo_clientes")).one()
        assert fila[0] is None and fila[1] is not None


@pytest.mark.postgres
def test_a_row_is_pending_to_odoo_until_it_has_its_partner() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=427_001, gid=427_001))
            fila = conn.execute(
                text("SELECT odoo_estado, odoo_intentos, odoo_proximo_intento_el, odoo_ultimo_error FROM odoo_clientes")
            ).one()
            assert (fila[0], fila[1], fila[3]) == ("pendiente", 0, None) and fila[2] is not None
            conn.execute(text("UPDATE odoo_clientes SET odoo_estado = 'creado', odoo_partner_id = 55"))
        _refused(eng, "UPDATE odoo_clientes SET odoo_partner_id = NULL", {})
        _refused(eng, "UPDATE odoo_clientes SET odoo_estado = 'pendiente'", {})
        _refused(eng, "UPDATE odoo_clientes SET odoo_estado = 'otro', odoo_partner_id = NULL", {})
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=427_002, gid=427_002))
        _refused(eng, "UPDATE odoo_clientes SET odoo_estado = 'creado' WHERE pricing_cust_id = 427002", {})


@pytest.mark.postgres
def test_the_downgrade_drops_the_table() -> None:
    with throwaway_schema(_build) as eng:
        run_migration(eng, "downgrade", _PATH)
        with eng.begin() as conn:
            assert conn.execute(text("SELECT to_regclass('odoo_clientes')")).scalar() is None
