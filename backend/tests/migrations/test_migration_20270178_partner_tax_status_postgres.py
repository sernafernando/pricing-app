"""`20270178_partner_tax_status` (padron-propio-arca) on a real Postgres: the switch starts OFF with 30 and 90 days, one
review row per partner, the permission goes to ADMIN only, the downgrade removes all of it. The review list's upsert
runs here too, against the migration's own table."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.partner_tax_status import PartnerTaxReview, PartnerTaxStatus
from app.services import afip_tickets
from app.services.partner_tax import registry, review
from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270178_partner_tax_status"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{REVISION}.py"
PERMISO = "administracion.gestionar_padron"
TABLES = {"afip_access_tickets", "partner_tax_status", "partner_tax_review", "partner_tax_config"}
CUIT = "20999999999"
NOW = datetime(2026, 12, 23, 5, 0, tzinfo=UTC)

_DDL = """
CREATE TABLE usuarios (id serial PRIMARY KEY);
CREATE TABLE roles (id serial PRIMARY KEY, codigo varchar(50) UNIQUE);
CREATE TABLE permisos (
    id serial PRIMARY KEY, codigo varchar(100) UNIQUE NOT NULL, nombre varchar(200), descripcion text,
    categoria varchar(50), orden int, es_critico boolean, created_at timestamptz
);
CREATE TABLE roles_permisos_base (
    id serial PRIMARY KEY, rol_id int REFERENCES roles(id), permiso_id int REFERENCES permisos(id),
    UNIQUE (rol_id, permiso_id)
);
CREATE TABLE usuarios_permisos_override (
    id serial PRIMARY KEY, usuario_id int REFERENCES usuarios(id), permiso_id int REFERENCES permisos(id),
    concedido boolean NOT NULL
);
INSERT INTO roles (id, codigo) VALUES (1, 'ADMIN'), (2, 'VENTAS'), (3, 'SUPERADMIN');
"""


def _build(eng) -> None:
    with eng.begin() as conn:
        for statement in _DDL.split(";"):
            if statement.strip():
                conn.execute(text(statement))
    run_migration(eng, "upgrade", _PATH)


def test_chains_on_main_head_and_keeps_a_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270177_ml_coupon_seed_used"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_starts_off_with_the_default_periods_and_an_admin_permission() -> None:
    with throwaway_schema(_build) as eng, eng.connect() as conn:
        config = conn.execute(text("SELECT id, enabled, ttl_days, active_days FROM partner_tax_config")).all()
        roles = conn.execute(
            text(
                "SELECT r.codigo FROM roles_permisos_base x JOIN roles r ON r.id = x.rol_id "
                "JOIN permisos p ON p.id = x.permiso_id WHERE p.codigo = :c"
            ),
            {"c": PERMISO},
        ).scalars()
        assert [tuple(r) for r in config] == [(1, False, 30, 90)]
        assert list(roles) == ["ADMIN"]


@pytest.mark.postgres
def test_one_review_row_per_partner_with_closed_types() -> None:
    insert = text(
        "INSERT INTO partner_tax_review (partner_type, partner_id, cuit, stored_condition, arca_condition) "
        "VALUES (:t, 1, '20999999999', 'a', 'b')"
    )
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(insert, {"t": "customer"})
            conn.execute(insert, {"t": "supplier"})
        for repeated in ("customer", "other"):
            with pytest.raises(IntegrityError), eng.begin() as conn:
                conn.execute(insert, {"t": repeated})


@pytest.mark.postgres
def test_the_upserts_work_on_postgres() -> None:
    values = {
        "partner_type": "customer",
        "partner_id": 1,
        "cuit": CUIT,
        "stored_condition": "Responsable Monotributo",
        "arca_condition": "Responsable Inscripto",
        "detected_at": NOW,
        "status": "open",
    }
    with throwaway_schema(_build) as eng, Session(eng) as db:
        registry.ensure_rows(db, [CUIT])
        registry.ensure_rows(db, [CUIT])
        assert db.query(PartnerTaxStatus).count() == 1

        review._upsert(db, [values])
        db.query(PartnerTaxReview).update({"status": "reviewed"})
        review._upsert(db, [{**values, "detected_at": NOW + timedelta(days=1)}])
        db.expire_all()
        assert (row := db.query(PartnerTaxReview).one()).status == "reviewed"
        assert row.detected_at == NOW

        review._upsert(db, [{**values, "stored_condition": "IVA Sujeto Exento"}])
        db.expire_all()
        assert db.query(PartnerTaxReview).one().status == "open"


@pytest.mark.postgres
def test_the_shared_ticket_is_replaced_by_the_newest(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AFIP_CREDENTIALS_KEYS", Fernet.generate_key().decode())
    later = datetime.now(UTC) + timedelta(hours=12)
    with throwaway_schema(_build) as eng:

        @contextmanager
        def session():
            with Session(eng) as db:
                yield db
                db.commit()

        monkeypatch.setattr(afip_tickets, "get_background_db", session)
        afip_tickets._write("prod", "ws", "cert", ("T1", "S1", later))
        afip_tickets._write("prod", "ws", "cert", ("T2", "S2", later))

        assert afip_tickets._read("prod", "ws", "cert") == ("T2", "S2", later)


@pytest.mark.postgres
def test_downgrade_removes_everything() -> None:
    with throwaway_schema(_build) as eng:
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            tables = conn.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
            ).scalars()
            assert not TABLES & set(tables)
            assert conn.execute(text("SELECT count(*) FROM permisos WHERE codigo = :c"), {"c": PERMISO}).scalar() == 0
