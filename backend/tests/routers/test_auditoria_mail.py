"""`GET /api/auditoria` shows a mail row (To, CC, subject, who read what) only to who reads that mailbox in Mail; who
administers the mailboxes also sees their setup rows, never the mail. The MCP reads the same endpoint
(tests/mcp/test_mcp_mail.py). Invented data."""

from __future__ import annotations

import pytest

from app.models.auditoria import ENTIDAD_POR_TIPO, Auditoria, TipoAccion, de_entidad
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.services.mail.bandeja import TIPOS_MAIL
from tests.services.mail_auditoria_escena import CONFIGURACION, CONTENIDO, armar

URL = "/api/auditoria"


@pytest.fixture()
def filas(db, active_user, admin_user) -> dict[str, int]:
    return armar(db, admin_user.id)


@pytest.fixture()
def lee(client, auth_headers, rol_ventas, grant_permiso, filas):
    """What the reader (role VENTAS) gets, by row name; `total` must not give the hidden ones away."""
    grant_permiso(rol_ventas, "productos.ver_auditoria")
    nombres = {id_: nombre for nombre, id_ in filas.items()}

    def leer(**params) -> set[str]:
        r = client.get(URL, params=params, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["total"] == len(r.json()["registros"])
        return {nombres[f["id"]] for f in r.json()["registros"]}

    return leer


def _asignar(db, filas, **a_quien) -> None:
    buzon = db.query(MailBuzon).filter(MailBuzon.direccion == "mio@example.com").one()
    db.add(MailBuzonAsignacion(buzon_id=buzon.id, **a_quien))
    db.commit()


def _de(buzon: str, *grupos) -> set[str]:
    return {f"{buzon}_{tipo.name}" for grupo in grupos for tipo in grupo}


def test_the_scene_covers_every_mail_action():
    assert set(CONTENIDO) | set(CONFIGURACION) == TIPOS_MAIL
    assert {t for t in TipoAccion if t.name.startswith("MAIL_")} == TIPOS_MAIL
    assert TIPOS_MAIL <= set(ENTIDAD_POR_TIPO)


def test_without_a_mailbox_no_mail_row_shows(lee, rol_ventas, grant_permiso):
    assert lee() == {"producto"}
    grant_permiso(rol_ventas, "mail.ver")
    assert lee() == {"producto"}
    assert lee(tipos_accion="MAIL_ENVIADO") == set()


@pytest.mark.parametrize("via", ["usuario", "rol", "rol_adicional"])
def test_the_rows_of_my_mailbox_show_and_the_others_do_not(
    db, lee, filas, active_user, rol_ventas, rol_admin, grant_permiso, via
):
    grant_permiso(rol_ventas, "mail.ver")
    if via == "usuario":
        _asignar(db, filas, usuario_id=active_user.id)
    elif via == "rol":
        _asignar(db, filas, rol_id=rol_ventas.id)
    else:
        db.add(UsuarioRolAdicional(usuario_id=active_user.id, rol_id=rol_admin.id))
        _asignar(db, filas, rol_id=rol_admin.id)
    assert lee() == {"producto"} | _de("mio", CONTENIDO, CONFIGURACION)


def test_an_assigned_mailbox_without_mail_ver_shows_nothing(db, lee, filas, active_user):
    _asignar(db, filas, usuario_id=active_user.id)
    assert lee() == {"producto"}


def test_a_switched_off_mailbox_shows_nothing(db, lee, filas, active_user, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "mail.ver")
    _asignar(db, filas, usuario_id=active_user.id)
    db.query(MailBuzon).update({"activo": False})
    db.commit()
    assert lee() == {"producto"}


def test_who_administers_the_mailboxes_sees_their_setup_never_the_mail(lee, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "mail.administrar")
    grant_permiso(rol_ventas, "mail.ver")
    assert lee() == {"producto"} | _de("mio", CONFIGURACION) | _de("ajeno", CONFIGURACION)


def test_a_deleted_mail_keeps_its_reads_for_its_mailbox_only(db, lee, filas, active_user, rol_ventas, grant_permiso):
    """A read row names its mailbox; a link or close row of a mail that is gone cannot be placed, so it stays hidden."""
    grant_permiso(rol_ventas, "mail.ver")
    _asignar(db, filas, usuario_id=active_user.id)
    db.query(MailMensaje).delete()
    db.commit()
    assert lee(tipos_accion="MAIL_LEIDO,MAIL_VINCULADO,MAIL_CIERRE") == {"mio_MAIL_LEIDO"}


def test_a_mail_row_that_names_no_mailbox_stays_hidden(db, lee, filas, active_user, rol_ventas, grant_permiso):
    grant_permiso(rol_ventas, "mail.ver")
    _asignar(db, filas, usuario_id=active_user.id)
    db.add(Auditoria(usuario_id=active_user.id, tipo_accion=TipoAccion.MAIL_ENVIADO, valores_nuevos={"asunto": "X"}))
    db.add(
        Auditoria(
            usuario_id=active_user.id,
            tipo_accion=TipoAccion.MAIL_LEIDO,
            valores_nuevos=None,
            **de_entidad(TipoAccion.MAIL_LEIDO, 999999),
        )
    )
    db.commit()
    assert lee() == {"producto"} | _de("mio", CONTENIDO, CONFIGURACION)
