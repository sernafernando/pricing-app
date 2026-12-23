"""Mail address suggestions on Postgres: the same answers as in tests/routers/test_mail_sugerencias.py, and the customers
with an email read through their own index. Invented data."""

from __future__ import annotations

import uuid
from typing import Iterator

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.cliente_contacto import ClienteContacto
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje, MailSyncEstado
from app.models.permiso import Permiso, RolPermisoBase, UsuarioPermisoOverride
from app.models.proveedor import Proveedor
from app.models.proveedor_contacto import ProveedorContacto
from app.models.rol import Rol
from app.models.tb_customer import TBCustomer
from app.models.usuario import RolUsuario, Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.services.mail.sugerencias import buscar
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types
from tests.services.mail_sugerencias_escena import armar

pytestmark = pytest.mark.postgres

_TABLES = [
    Rol.__table__,
    Usuario.__table__,
    Permiso.__table__,
    RolPermisoBase.__table__,
    UsuarioPermisoOverride.__table__,
    UsuarioRolAdicional.__table__,
    TBCustomer.__table__,
    ClienteContacto.__table__,
    Proveedor.__table__,
    ProveedorContacto.__table__,
    MailBuzon.__table__,
    MailBuzonAsignacion.__table__,
    MailMensaje.__table__,
    MailSyncEstado.__table__,
]


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"mail_sug_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            for table in _TABLES:
                table.create(bind=conn)
        session = sessionmaker(bind=engine)()
        yield session
    finally:
        if session is not None:
            session.close()
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture()
def lector(db) -> Usuario:
    rol = Rol(codigo="VENTAS", nombre="Ventas")
    db.add(rol)
    db.flush()
    for codigo in ("mail.ver", "clientes.ver", "administracion.ver_proveedores"):
        permiso = Permiso(codigo=codigo, nombre=codigo, categoria="mail")
        db.add(permiso)
        db.flush()
        db.add(RolPermisoBase(rol_id=rol.id, permiso_id=permiso.id))
    usuario = Usuario(nombre="Lector", rol=RolUsuario.VENTAS, rol_id=rol.id)
    db.add(usuario)
    db.commit()
    armar(db, usuario.id)
    return usuario


def test_the_same_suggestions_as_on_sqlite(db, lector):
    def pedir(q: str) -> list[tuple]:
        return [(s.direccion, s.nombre, s.empresa, s.tipo) for s in buscar(db, lector, q)]

    assert pedir("lopez") == [
        ("laura@lopez.example.org", "Laura Gómez", "LÓPEZ HERMANOS SA", "cliente"),
        ("una@lopez.example.org", "Una Vez", None, "mail"),
        ("viejo@lopez.example.org", "Pedro López", None, "mail"),
    ]
    assert [d for d, *_ in pedir("varios.example oculta")] == ["oculta@varios.example.org"]
    assert [d for d, *_ in pedir("mayorista")] == ["marta@sur.example.org", "ventas@sur.example.org"]


def test_the_customers_with_email_come_from_their_index(db, lector):
    db.execute(
        text(
            "INSERT INTO tb_customer (comp_id, cust_id, cust_name) SELECT 1, 1000 + n, 'Sin mail ' || n "
            "FROM generate_series(1, 20000) n"
        )
    )
    db.execute(text("ANALYZE tb_customer"))
    vistos: list[str] = []

    def anotar(conn, cursor, sql, params, context, many):
        if "FROM tb_customer" in sql:
            vistos.append(cursor.mogrify(sql, params).decode())

    event.listen(db.get_bind(), "before_cursor_execute", anotar)
    try:
        buscar(db, lector, "lopez")
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", anotar)
    assert len(vistos) == 1
    plan = "\n".join(f for (f,) in db.connection().exec_driver_sql("EXPLAIN " + vistos[0].replace("%", "%%")))
    assert "ix_tb_customer_con_email" in plan
