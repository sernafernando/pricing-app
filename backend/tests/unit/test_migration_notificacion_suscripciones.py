"""Migration `20261126_notificacion_suscripciones`: the subscriptions table, the two permissions (ADMIN
only), and Gabe's explicit receive row for `compras.factura_cargada` (it replaces the code hardcode).
Upgrade and downgrade run for real on a throwaway Postgres schema."""

from __future__ import annotations

from sqlalchemy import text

from tests.unit.test_migration_ml_publicaciones_pausar_perm import _run, _script, pg_schema  # noqa: F401

_REVISION = "20261126_notificacion_suscripciones"
CODIGOS = ["notificaciones.gestionar", "notificaciones.gestionar_propias"]


def test_it_sits_on_top_of_the_cobranza_adjuntos_migration() -> None:
    assert _script().get_revision(_REVISION).down_revision == "20261126_tactical_cobranza_adjuntos"


def _base_tables(eng, *, with_gabe: bool) -> None:
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE usuarios (id integer PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE roles (id serial PRIMARY KEY, codigo varchar(50) UNIQUE NOT NULL)"))
        conn.execute(
            text(
                "CREATE TABLE permisos (id serial PRIMARY KEY, codigo varchar(100) UNIQUE NOT NULL, "
                "nombre varchar(255) NOT NULL, descripcion text, categoria varchar(50) NOT NULL, "
                "orden integer, es_critico boolean, created_at timestamptz DEFAULT now())"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE roles_permisos_base (id serial PRIMARY KEY, rol_id integer NOT NULL, "
                "permiso_id integer NOT NULL, UNIQUE (rol_id, permiso_id))"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE usuarios_permisos_override (id serial PRIMARY KEY, usuario_id integer NOT NULL, "
                "permiso_id integer NOT NULL)"
            )
        )
        conn.execute(text("INSERT INTO roles (codigo) VALUES ('ADMIN'), ('GERENTE'), ('PRICING')"))
        conn.execute(text("INSERT INTO usuarios (id) VALUES (1)"))
        if with_gabe:
            conn.execute(text("INSERT INTO usuarios (id) VALUES (3)"))


def test_upgrade_seeds_admin_only_and_gabe_and_downgrade_removes_everything(pg_schema) -> None:  # noqa: F811
    eng = pg_schema
    module = _script().get_revision(_REVISION).module
    _base_tables(eng, with_gabe=True)

    _run(eng, module, "upgrade")
    with eng.connect() as conn:
        rows = conn.execute(
            text("SELECT codigo, categoria, es_critico FROM permisos ORDER BY codigo"),
        ).all()
        assert [tuple(r) for r in rows] == [
            ("notificaciones.gestionar", "administracion", True),
            ("notificaciones.gestionar_propias", "administracion", True),
        ]
        granted = conn.execute(
            text(
                "SELECT r.codigo, p.codigo FROM roles_permisos_base b JOIN roles r ON r.id = b.rol_id "
                "JOIN permisos p ON p.id = b.permiso_id ORDER BY p.codigo"
            )
        ).all()
        assert [tuple(r) for r in granted] == [("ADMIN", c) for c in CODIGOS]
        subs = conn.execute(text("SELECT user_id, tipo, recibir FROM notificacion_suscripciones")).all()
        assert [tuple(r) for r in subs] == [(3, "compras.factura_cargada", True)]

    _run(eng, module, "downgrade")
    with eng.connect() as conn:
        for table in ("permisos", "roles_permisos_base", "usuarios_permisos_override"):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
        assert conn.execute(text("SELECT to_regclass('notificacion_suscripciones')")).scalar_one() is None


def test_without_user_3_no_subscription_row_is_seeded(pg_schema) -> None:  # noqa: F811
    eng = pg_schema
    module = _script().get_revision(_REVISION).module
    _base_tables(eng, with_gabe=False)
    _run(eng, module, "upgrade")
    with eng.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM notificacion_suscripciones")).scalar_one() == 0
