"""`20270141_odoo_clientes` on Postgres (cargador-clientes PR1): the customer record Pricing owns and its map to the
GBP and Odoo ids. Runs in a throwaway schema next to bare `usuarios`, `configuracion` and `tb_customer`. Every name and
document is invented.

What the database itself guarantees:
- one continuous numbering (owner 15/12): `pricing_cust_id` has no default, so while GBP is the ERP nothing in
  Pricing mints a number; the own sequence exists but is only used after the cutover turns it on, and then continues
  after the highest number already known;
- the document is required and digits only (S3), but NOT unique (GBP has duplicates);
- one row per Pricing number, per GBP customer and per Odoo partner;
- a row is pending to Odoo until it has its partner, and "creado" always has one (S7 retry);
- the downgrade drops it all.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.odoo_cliente import (
    CLAVE_NUMERACION_PROPIA,
    SECUENCIA_PROPIA,
    NumeracionPropiaInactiva,
    NumeracionPropiaYaActiva,
    activar_numeracion_propia,
    nuevo_pricing_cust_id,
    numeracion_propia_activa,
)
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270141_odoo_clientes"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
_INSERT = (
    "INSERT INTO odoo_clientes (pricing_cust_id, gbp_cust_id, odoo_partner_id, nombre, documento_tipo, documento, "
    "origen, odoo_estado) VALUES (:pid, :gid, :oid, :nombre, :tipo, :doc, :origen, :estado)"
)
_SIN_NUMERO = "INSERT INTO odoo_clientes (nombre, documento_tipo, documento, origen) VALUES ('A', 'DNI', '1', 'alta')"


def _module():
    spec = importlib.util.spec_from_file_location(_PATH.stem, _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stubs(eng, con_tb_customer: bool = True) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO usuarios VALUES (7)"))
        conn.execute(
            text(
                "CREATE TABLE configuracion (clave VARCHAR(100) PRIMARY KEY, valor TEXT NOT NULL, descripcion TEXT, "
                "tipo VARCHAR(50), fecha_modificacion TIMESTAMP DEFAULT now())"
            )
        )
        if con_tb_customer:
            conn.execute(text("CREATE TABLE tb_customer (comp_id INTEGER, cust_id INTEGER)"))


def _build(eng) -> None:
    _stubs(eng)
    run_migration(eng, "upgrade", _PATH)


def _build_sin_tb_customer(eng) -> None:
    _stubs(eng, con_tb_customer=False)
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


def test_the_migration_and_the_model_name_the_same_sequence() -> None:
    assert _module().SECUENCIA_PROPIA == SECUENCIA_PROPIA


@pytest.mark.postgres
def test_while_gbp_is_the_erp_pricing_never_mints_a_number() -> None:
    with throwaway_schema(_build) as eng:
        _refused(eng, _SIN_NUMERO, {})
        with Session(eng) as db:
            assert numeracion_propia_activa(db) is False
            with pytest.raises(NumeracionPropiaInactiva):
                nuevo_pricing_cust_id(db)
        with eng.begin() as conn:
            # The sequence exists but was never used.
            assert conn.execute(text(f"SELECT is_called FROM {SECUENCIA_PROPIA}")).scalar() is False


@pytest.mark.postgres
def test_the_cutover_continues_after_the_highest_known_number() -> None:
    """START = max(existing pricing_cust_id) + 1."""
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=427_001, gid=427_001))
            conn.execute(text(_INSERT), _row(pid=427_773, gid=427_773))
            conn.execute(text("INSERT INTO tb_customer VALUES (1, 427500)"))
        with Session(eng) as db:
            assert activar_numeracion_propia(db) == 427_774
            db.commit()
        with Session(eng) as db:
            assert numeracion_propia_activa(db) is True
            assert [nuevo_pricing_cust_id(db), nuevo_pricing_cust_id(db)] == [427_774, 427_775]
            valor = db.execute(
                text("SELECT valor FROM configuracion WHERE clave = :c"), {"c": CLAVE_NUMERACION_PROPIA}
            ).scalar()
        assert valor == "activa"


@pytest.mark.postgres
def test_the_cutover_skips_past_a_gbp_number_that_was_never_loaded() -> None:
    """A GBP customer outside the initial load (S4) still owns its number: the own sequence never reuses it."""
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=427_001, gid=427_001))
            conn.execute(text("INSERT INTO tb_customer VALUES (1, 427900)"))
        with Session(eng) as db:
            assert activar_numeracion_propia(db) == 427_901
            db.commit()
            assert nuevo_pricing_cust_id(db) == 427_901


@pytest.mark.postgres
def test_the_cutover_works_once_gbp_tables_are_gone() -> None:
    with throwaway_schema(_build_sin_tb_customer) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=12, gid=12))
        with Session(eng) as db:
            assert activar_numeracion_propia(db) == 13


@pytest.mark.postgres
def test_the_cutover_runs_only_once() -> None:
    with throwaway_schema(_build) as eng:
        with Session(eng) as db:
            activar_numeracion_propia(db)
            db.commit()
            with pytest.raises(NumeracionPropiaYaActiva):
                activar_numeracion_propia(db)


@pytest.mark.postgres
def test_a_minted_number_that_already_exists_fails_instead_of_colliding() -> None:
    """If the setting is flipped by hand, without the cutover's restart, the first minted number collides: loudly."""
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=1, gid=1))
            conn.execute(
                text("INSERT INTO configuracion (clave, valor) VALUES (:c, 'activa')"), {"c": CLAVE_NUMERACION_PROPIA}
            )
        with Session(eng) as db:
            numero = nuevo_pricing_cust_id(db)
            db.commit()
        assert numero == 1
        _refused(eng, _INSERT, _row(pid=numero, gid=None))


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
def test_only_known_document_kinds_and_origins_and_positive_ids() -> None:
    with throwaway_schema(_build) as eng:
        _refused(eng, _INSERT, _row(tipo="LE"))
        _refused(eng, _INSERT, _row(origen="gbp"))
        _refused(eng, _INSERT, _row(pid=0, gid=None))
        _refused(eng, _INSERT, _row(pid=5, gid=-4))
        _refused(eng, _INSERT, _row(pid=6, gid=6, oid=0))
        _refused(eng, _INSERT, _row(pid=7, gid=7, oid=-3))
        with eng.begin() as conn:
            for n, tipo in enumerate(("DNI", "CUIT", "CUIL"), start=1):
                conn.execute(text(_INSERT), _row(pid=n, gid=n, tipo=tipo, origen="alta"))


@pytest.mark.postgres
def test_one_row_per_number_per_gbp_customer_and_per_odoo_partner() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row(pid=427_001, gid=427_001, oid=55))
        _refused(eng, _INSERT, _row(pid=427_001, gid=None))
        _refused(eng, _INSERT, _row(pid=427_002, gid=427_001))
        _refused(eng, _INSERT, _row(pid=427_002, gid=427_002, oid=55))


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
def test_the_creator_is_kept_and_survives_the_user_being_deleted() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(_INSERT), _row())
            conn.execute(text("UPDATE odoo_clientes SET creado_por_usuario_id = 7"))
            conn.execute(text("DELETE FROM usuarios WHERE id = 7"))
            fila = conn.execute(text("SELECT creado_por_usuario_id, creado_el FROM odoo_clientes")).one()
        assert fila[0] is None and fila[1] is not None


@pytest.mark.postgres
def test_the_downgrade_drops_the_table_and_the_sequence() -> None:
    with throwaway_schema(_build) as eng:
        run_migration(eng, "downgrade", _PATH)
        with eng.begin() as conn:
            assert conn.execute(text("SELECT to_regclass('odoo_clientes')")).scalar() is None
            assert conn.execute(text(f"SELECT to_regclass('{SECUENCIA_PROPIA}')")).scalar() is None
