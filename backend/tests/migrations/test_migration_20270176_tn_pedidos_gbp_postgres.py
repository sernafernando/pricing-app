"""`20270176_tn_pedidos_gbp` (tn-pedidos-gbp S1, S2, S4, S6) on a real Postgres:
- the switch row (OFF, no allowlist, no "send from") and its change history;
- one send row per TN order (BIGINT id, a closed set of states);
- the permission `tienda_nube.enviar_pedidos_gbp`, granted to ADMIN only (SUPERADMIN has it implicitly);
- the TN channel entry in the GBP WS panel: a seller stays unique among seller rows, one row per channel.
The downgrade removes all of it. Runs in a throwaway schema, after the WS panel's own migration."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.services.ml_ads.test_account_level_migration import _script_directory
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

REVISION = "20270176_tn_pedidos_gbp"
_VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
_PATH = _VERSIONS / f"{REVISION}.py"
_WS_PANEL = _VERSIONS / "20270147_gbp_ws_vendedores.py"
BIG_ID = 2_153_740_153
PERMISO = "tienda_nube.enviar_pedidos_gbp"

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
CREATE TABLE tn_order_gbp (
    tn_order_id bigint PRIMARY KEY, review_reasons jsonb NOT NULL DEFAULT '[]', tn_updated_at_seen timestamptz NOT NULL
);
INSERT INTO tn_order_gbp VALUES
    (2153740101, '["customer_cuit_unverified"]', '2026-12-20 10:00:00+00'),
    (2153740102, '["item_link_duda"]', '2026-12-20 10:00:00+00'),
    (2153740103, '[]', '2026-12-20 10:00:00+00');
INSERT INTO usuarios (id) VALUES (1);
INSERT INTO roles (id, codigo) VALUES (1, 'ADMIN'), (2, 'VENTAS'), (3, 'SUPERADMIN');
"""


def _base(eng) -> None:
    with eng.begin() as conn:
        for statement in _DDL.split(";"):
            if statement.strip():
                conn.execute(text(statement))
    run_migration(eng, "upgrade", _WS_PANEL)


def _build(eng) -> None:
    _base(eng)
    run_migration(eng, "upgrade", _PATH)


def _ws(conn, sm_id: int, usuario: str, canal: str | None = None) -> None:
    conn.execute(
        text(
            "INSERT INTO gbp_ws_vendedores (sm_id, usuario, password_cifrada, creado_por, canal) "
            "VALUES (:sm, :u, 'x', 1, :canal)"
        ),
        {"sm": sm_id, "u": usuario, "canal": canal},
    )


def _roles_con_permiso(conn) -> set[str]:
    return set(
        conn.execute(
            text(
                "SELECT r.codigo FROM roles_permisos_base x JOIN roles r ON r.id = x.rol_id "
                "JOIN permisos p ON p.id = x.permiso_id WHERE p.codigo = :c"
            ),
            {"c": PERMISO},
        ).scalars()
    )


def test_chains_on_main_head_and_keeps_a_single_head() -> None:
    script = _script_directory()
    assert script.get_revision(REVISION).down_revision == "20270175_ml_publicar_padron"
    [head] = script.get_heads()
    assert REVISION in {r.revision for r in script.walk_revisions(base="base", head=head)}


@pytest.mark.postgres
def test_the_switch_starts_off_with_no_allowlist_and_no_send_from() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            row = conn.execute(text("SELECT id, enabled, only_orders, send_from FROM tn_pedidos_gbp_config")).all()
            history = conn.execute(text("SELECT count(*) FROM tn_pedidos_gbp_config_historial")).scalar()
        assert [tuple(r) for r in row] == [(1, False, [], None)]
        assert history == 0


@pytest.mark.postgres
def test_one_send_row_per_tn_order_with_a_closed_set_of_states() -> None:
    insert = "INSERT INTO tn_order_gbp_envio (tn_order_id, state, claimed_at) VALUES (:id, :state, now())"
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            conn.execute(text(insert), {"id": BIG_ID, "state": "sending"})
            row = conn.execute(
                text(
                    "SELECT attempts, annotation_done, created_by_v5, follow_up_attempts, follow_up_next_at "
                    "FROM tn_order_gbp_envio"
                )
            ).one()
        assert tuple(row) == (0, False, False, 0, None)
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text(insert), {"id": BIG_ID, "state": "sending"})
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(text(insert), {"id": 1, "state": "deleted"})


@pytest.mark.postgres
def test_cuit_orders_left_in_review_are_rebuilt_by_the_shadow() -> None:
    # Owner 22/12: CUIT buyers are created from ARCA now, so the shadow builds them again (it rebuilds rows whose
    # `tn_updated_at_seen` is older than the TN order's update). Only those rows move.
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            vistos = dict(conn.execute(text("SELECT tn_order_id, tn_updated_at_seen::text FROM tn_order_gbp")).all())
    assert vistos == {
        2153740101: "2026-12-20 09:59:59+00",
        2153740102: "2026-12-20 10:00:00+00",
        2153740103: "2026-12-20 10:00:00+00",
    }


@pytest.mark.postgres
def test_the_permission_goes_to_admin_only() -> None:
    with throwaway_schema(_build) as eng:
        with eng.connect() as conn:
            assert _roles_con_permiso(conn) == {"ADMIN"}


@pytest.mark.postgres
def test_a_channel_row_can_share_its_seller_but_each_channel_and_seller_is_unique() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            _ws(conn, 22, "vendedor22")
            _ws(conn, 22, "canaltn", "tiendanube")
            canales = conn.execute(text("SELECT canal FROM gbp_ws_vendedores ORDER BY id")).scalars().all()
        assert canales == [None, "tiendanube"]
        for sm_id, usuario, canal in ((22, "otro22", None), (5, "otrocanal", "tiendanube"), (6, "x6", "mercadolibre")):
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    _ws(conn, sm_id, usuario, canal)


@pytest.mark.postgres
def test_downgrade_removes_everything_and_restores_the_unique_seller() -> None:
    with throwaway_schema(_build) as eng:
        with eng.begin() as conn:
            _ws(conn, 22, "vendedor22")
            _ws(conn, 22, "canaltn", "tiendanube")
        run_migration(eng, "downgrade", _PATH)
        with eng.connect() as conn:
            tables = set(
                conn.execute(
                    text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
                ).scalars()
            )
            permiso = conn.execute(text("SELECT count(*) FROM permisos WHERE codigo = :c"), {"c": PERMISO}).scalar()
            filas = conn.execute(text("SELECT usuario FROM gbp_ws_vendedores")).scalars().all()
        assert not tables & {"tn_pedidos_gbp_config", "tn_pedidos_gbp_config_historial", "tn_order_gbp_envio"}
        assert permiso == 0
        assert filas == ["vendedor22"]
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO gbp_ws_vendedores (sm_id, usuario, password_cifrada, creado_por) "
                        "VALUES (22, 'otro', 'x', 1)"
                    )
                )
