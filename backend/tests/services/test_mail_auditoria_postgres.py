"""Who sees a mail audit row, on Postgres (the JSON read and the subquery differ from SQLite). The rule itself:
tests/routers/test_auditoria_mail.py. Invented data."""

from __future__ import annotations

import uuid
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.auditoria import Auditoria, TipoAccion
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.models.permiso import Permiso, RolPermisoBase, UsuarioPermisoOverride
from app.models.rol import Rol
from app.models.usuario import RolUsuario, Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.services.mail.bandeja import auditoria_visible
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types
from tests.services.mail_auditoria_escena import CONFIGURACION, CONTENIDO, armar

pytestmark = pytest.mark.postgres

_TABLES = [
    Rol.__table__,
    Usuario.__table__,
    Permiso.__table__,
    RolPermisoBase.__table__,
    UsuarioPermisoOverride.__table__,
    UsuarioRolAdicional.__table__,
    MailBuzon.__table__,
    MailBuzonAsignacion.__table__,
    MailMensaje.__table__,
    Auditoria.__table__,
]


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"mail_aud_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    session = None
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE proveedores (id INTEGER PRIMARY KEY)"))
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


def test_only_the_rows_of_my_mailbox_and_other_json_shapes_do_not_break_it(db):
    rol = Rol(codigo="VENTAS", nombre="Ventas")
    permiso = Permiso(codigo="mail.ver", nombre="Ver mail", categoria="mail")
    db.add_all([rol, permiso])
    db.flush()
    db.add(RolPermisoBase(rol_id=rol.id, permiso_id=permiso.id))
    lector = Usuario(nombre="Lector", rol=RolUsuario.VENTAS, rol_id=rol.id)
    db.add(lector)
    db.commit()
    filas = armar(db, lector.id)
    mio = db.query(MailBuzon).filter_by(direccion="mio@example.com").one()
    db.add(MailBuzonAsignacion(buzon_id=mio.id, usuario_id=lector.id))
    # another action whose "buzon_id" is no number: it must neither break the query nor be hidden
    rara = Auditoria(
        usuario_id=lector.id, tipo_accion=TipoAccion.MODIFICAR_PRECIO_WEB, valores_nuevos={"buzon_id": "texto"}
    )
    db.add(rara)
    db.commit()

    ids = {i for (i,) in db.query(Auditoria.id).filter(auditoria_visible(db, lector))}
    mias = {filas[f"mio_{tipo.name}"] for tipo in (*CONTENIDO, *CONFIGURACION)}
    assert ids == {filas["producto"], rara.id} | mias

    # with the mails gone only the JSON mailbox id can match, and only a read row has it
    db.query(MailMensaje).delete()
    db.commit()
    del_mail = [f"{b}_{t.name}" for b in ("mio", "ajeno") for t in CONTENIDO if t != TipoAccion.MAIL_ENVIADO]
    quedan = db.query(Auditoria.id).filter(
        auditoria_visible(db, lector), Auditoria.id.in_([filas[n] for n in del_mail])
    )
    assert [i for (i,) in quedan] == [filas["mio_MAIL_LEIDO"]]
