"""The general audit list never shows a familiar chat's WhatsApp rows but to its line's owner (owner L10: "esos solo los
puede ver quién es el dueño de la línea"; handoffs/whatsapp-familiar-plan.md). A send row names the line and the message
id `<fromMe>_<jid>_<id>`, i.e. the familiar's number; a state row names the chat. Rows written before the entity
columns carry the chat id in `item_id`. Invented numbers and names."""

from __future__ import annotations

import uuid
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints.auditoria import listar_auditoria_general
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.permiso import Permiso, RolPermisoBase, UsuarioPermisoOverride
from app.models.rol import Rol
from app.models.usuario import RolUsuario, Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.models.whatsapp import WhatsappChat, WhatsappFamiliar, WhatsappPhone
from app.services.permisos_service import verificar_permiso
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [
    Rol.__table__,
    Usuario.__table__,
    Permiso.__table__,
    RolPermisoBase.__table__,
    UsuarioPermisoOverride.__table__,
    UsuarioRolAdicional.__table__,
    WhatsappPhone.__table__,
    WhatsappChat.__table__,
    WhatsappFamiliar.__table__,
    Auditoria.__table__,
]
FAMILIAR = "5491100000001"
CLIENTE = "5491100000002"
DUENO = 1  # owns the seller line
NO_DUENOS = (2, 3)  # an admin, a seller reading the same line


@pytest.fixture()
def db() -> Iterator[Session]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"wa_aud_{uuid.uuid4().hex[:8]}"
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


def _fila(tipo, usuario_id, valores, **columnas):
    return Auditoria(
        usuario_id=usuario_id, tipo_accion=tipo, valores_anteriores=None, valores_nuevos=valores, **columnas
    )


@pytest.fixture()
def escena(db):
    """A seller line with a familiar chat and a customer chat; the familiar's number also writes on the shared line
    (there it is no familiar). Each chat has a send row; the familiar chat also a pre-entity state row (chat id in
    `item_id`), and a product row whose product id happens to equal that chat id."""
    db.add_all([Usuario(id=i, nombre=f"Usuario {i}") for i in (1, 2, 3)])
    general = WhatsappPhone(session="Ventas_Prueba", label="General")
    linea = WhatsappPhone(session="Vendedor_Prueba", label="Vendedor", sm_id=31, owner_usuario_id=DUENO)
    db.add_all([general, linea])
    db.flush()
    db.add(WhatsappFamiliar(phone_id=linea.id, numero=FAMILIAR, created_by=DUENO, duenio_usuario_id=DUENO))
    familiar = WhatsappChat(
        phone_id=linea.id, chat_key=FAMILIAR, jid=f"{FAMILIAR}@c.us", peer_phone=FAMILIAR, is_group=False
    )
    cliente = WhatsappChat(
        phone_id=linea.id, chat_key=CLIENTE, jid=f"{CLIENTE}@c.us", peer_phone=CLIENTE, is_group=False
    )
    en_general = WhatsappChat(
        phone_id=general.id, chat_key=FAMILIAR, jid=f"{FAMILIAR}@c.us", peer_phone=FAMILIAR, is_group=False
    )
    db.add_all([familiar, cliente, en_general])
    db.flush()

    def envio(chat, phone):
        valores = {"phone_id": phone.id, "linea": phone.label, "waha_id": f"true_{chat.jid}_X1"}
        return _fila(
            TipoAccion.WHATSAPP_MENSAJE_ENVIADO,
            DUENO,
            valores,
            **de_entidad(TipoAccion.WHATSAPP_MENSAJE_ENVIADO, chat.id),
        )

    filas = {
        "familiar_envio": envio(familiar, linea),
        "familiar_estado_viejo": _fila(
            TipoAccion.WHATSAPP_CHAT_ESTADO, DUENO, {"estado": "ignorado"}, item_id=familiar.id
        ),
        "cliente_envio": envio(cliente, linea),
        "general_envio": envio(en_general, general),
        "producto": _fila(TipoAccion.MODIFICAR_PRECIO_CLASICA, 2, {"precio": 10}, item_id=familiar.id),
    }
    db.add_all(filas.values())
    db.commit()
    return {nombre: fila.id for nombre, fila in filas.items()}


def _auditoria(db, usuario_id, tipos_accion=None):
    respuesta = listar_auditoria_general(
        page=1,
        page_size=50,
        usuarios=None,
        tipos_accion=tipos_accion,
        fecha_desde=None,
        fecha_hasta=None,
        item_id=None,
        es_masivo=None,
        db=db,
        current_user=db.get(Usuario, usuario_id),
    )
    return {r.id for r in respuesta.registros}, respuesta.total


def test_the_line_owner_sees_every_row_of_his_familiar_chat(db, escena):
    ids, total = _auditoria(db, DUENO)
    assert ids == set(escena.values())
    assert total == len(escena)


@pytest.mark.parametrize("usuario_id", NO_DUENOS)
def test_a_familiar_chats_rows_are_hidden_from_everyone_but_the_line_owner(db, escena, usuario_id):
    ids, total = _auditoria(db, usuario_id)
    ocultas = {escena["familiar_envio"], escena["familiar_estado_viejo"]}
    assert ids == set(escena.values()) - ocultas
    assert total == len(escena) - len(ocultas)  # the page count does not give them away either


@pytest.mark.parametrize("usuario_id", NO_DUENOS)
def test_filtering_by_the_whatsapp_actions_does_not_bring_them_back(db, escena, usuario_id):
    tipos = f"{TipoAccion.WHATSAPP_MENSAJE_ENVIADO.name},{TipoAccion.WHATSAPP_CHAT_ESTADO.name}"
    ids, total = _auditoria(db, usuario_id, tipos)
    assert ids == {escena["cliente_envio"], escena["general_envio"]}
    assert total == 2


def test_a_line_without_owner_hides_its_familiar_rows_from_everyone(db, escena):
    db.query(WhatsappPhone).filter_by(label="Vendedor").update({"owner_usuario_id": None})
    db.commit()
    for usuario_id in (DUENO, *NO_DUENOS):
        ids, _ = _auditoria(db, usuario_id)
        assert escena["familiar_envio"] not in ids
        assert escena["familiar_estado_viejo"] not in ids


def test_an_admin_reading_every_line_does_not_see_them(db, escena):
    """User 2 with the real ADMIN role, holding `whatsapp.ver_todas_lineas` through it: still not the line's owner."""
    rol = Rol(codigo="ADMIN", nombre="Administrador")
    permiso = Permiso(codigo="whatsapp.ver_todas_lineas", nombre="Ver todas las líneas", categoria="whatsapp")
    db.add_all([rol, permiso])
    db.flush()
    db.add(RolPermisoBase(rol_id=rol.id, permiso_id=permiso.id))
    admin = db.get(Usuario, 2)
    admin.rol_id, admin.rol = rol.id, RolUsuario.ADMIN
    db.commit()
    assert verificar_permiso(db, admin, "whatsapp.ver_todas_lineas")

    ids, total = _auditoria(db, 2)
    assert escena["familiar_envio"] not in ids
    assert escena["familiar_estado_viejo"] not in ids
    assert total == 3


def test_a_mark_bound_to_a_previous_owner_hides_them_from_everyone(db, escena):
    """The mark is bound to user 3, the line's owner is now user 1: hidden from both and from everyone else, until the
    new owner adopts or releases it."""
    db.query(WhatsappFamiliar).update({"duenio_usuario_id": 3})
    db.commit()
    for usuario_id in (1, 2, 3):
        ids, total = _auditoria(db, usuario_id)
        assert escena["familiar_envio"] not in ids
        assert escena["familiar_estado_viejo"] not in ids
        assert total == 3
