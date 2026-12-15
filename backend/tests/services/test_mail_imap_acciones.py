"""The IMAP commands behind the bulk actions (handoffs/mail-acciones-masivas-tarea.md S2): MOVE when the server has it,
else COPY + \\Deleted + UID EXPUNGE of exactly those UIDs; a delete without Trash is \\Deleted + UID EXPUNGE of those
UIDs. Without UIDPLUS nothing is expunged (a plain EXPUNGE would purge any other \\Deleted mail of the folder). Folder
names go out in modified UTF-7. The imap-tools client is a fake that records the commands. Invented data."""

from __future__ import annotations

import pytest

from app.services.mail import acciones, sync


class Carpetas:
    def __init__(self, registro):
        self.registro = registro

    def set(self, nombre, readonly=True):
        self.registro.append(("SELECT", nombre, readonly))


class Cliente:
    def __init__(self, registro, capacidades):
        self.registro = registro
        self.capabilities = capacidades
        self.falla: set[str] = set()  # commands the server answers NO
        self.validez = b"7"  # the UIDVALIDITY of the folder's SELECT answer

    def response(self, codigo):
        assert codigo == "UIDVALIDITY"
        return codigo, [self.validez]

    def uid(self, comando, *args):
        self.registro.append((comando, *args))
        return ("NO" if comando in self.falla else "OK"), [b""]


def _conexion(*capacidades):
    registro: list = []
    c = object.__new__(sync._ImapTools)
    c._mb = type("MB", (), {})()
    c._mb.client = Cliente(registro, tuple(capacidades))
    c._mb.folder = Carpetas(registro)
    c._carpeta = None
    return c, registro


def test_move_uses_uid_move_when_the_server_has_it():
    c, registro = _conexion("IMAP4REV1", "MOVE", "UIDPLUS")
    c.mover("INBOX", [3, 5], "INBOX.Trash", 7)
    assert registro == [("SELECT", "INBOX", False), ("MOVE", "3,5", '"INBOX.Trash"')]


def test_without_move_it_copies_flags_and_expunges_only_those_uids():
    c, registro = _conexion("IMAP4REV1", "UIDPLUS")
    c.mover("INBOX", [3, 5], "Papelera ñ", 7)
    assert registro == [
        ("SELECT", "INBOX", False),
        ("COPY", "3,5", '"Papelera &APE-"'),
        ("STORE", "3,5", "+FLAGS.SILENT", "(\\Deleted)"),
        ("EXPUNGE", "3,5"),
    ]


@pytest.mark.parametrize("accion", ["mover", "borrar"])
def test_without_uidplus_nothing_is_expunged(accion):
    c, registro = _conexion("IMAP4REV1")
    with pytest.raises(acciones.SinUidplus):
        if accion == "mover":
            c.mover("INBOX", [3], "INBOX.Trash", 7)
        else:
            c.borrar("INBOX", [3], 7)
    assert not [r for r in registro if r[0] in ("COPY", "STORE", "EXPUNGE")]


def test_delete_without_trash_flags_and_expunges_only_those_uids():
    c, registro = _conexion("IMAP4REV1", "UIDPLUS")
    c.borrar("INBOX.Trash", [8], 7)
    assert registro == [
        ("SELECT", "INBOX.Trash", False),
        ("STORE", "8", "+FLAGS.SILENT", "(\\Deleted)"),
        ("EXPUNGE", "8"),
    ]


def test_unread_is_written_back_with_minus_flags():
    c, registro = _conexion("IMAP4REV1")
    c.desmarcar_vistos("INBOX", [4])
    assert registro == [("SELECT", "INBOX", False), ("STORE", "4", "-FLAGS.SILENT", "(\\Seen)")]


def test_folder_names_go_out_in_modified_utf7_and_quoted():
    assert sync.nombre_imap("INBOX.Archive") == '"INBOX.Archive"'
    assert sync.nombre_imap("Entwürfe & co") == '"Entw&APw-rfe &- co"'
    assert sync.nombre_imap('Raro "x"') == '"Raro \\"x\\""'


def test_a_copy_that_could_not_be_removed_from_its_folder_says_so():
    """Without MOVE: once COPY went through, a failed STORE or EXPUNGE must not be retried as a new COPY."""
    c, registro = _conexion("IMAP4REV1", "UIDPLUS")
    c._mb.client.falla = {"EXPUNGE"}
    with pytest.raises(acciones.CopiadoSinQuitar):
        c.mover("INBOX", [3], "INBOX.Archive", 7)


@pytest.mark.parametrize("accion", ["mover", "borrar"])
def test_a_folder_renumbered_since_it_was_read_is_never_touched(accion):
    """Verify #2727 (a): the UIDVALIDITY checked is the one of the read-write SELECT the action runs under."""
    c, registro = _conexion("IMAP4REV1", "MOVE", "UIDPLUS")
    c._mb.client.validez = b"8"
    with pytest.raises(acciones.CarpetaRenumerada):
        if accion == "mover":
            c.mover("INBOX", [3], "INBOX.Archive", 7)
        else:
            c.borrar("INBOX", [3], 7)
    assert registro == [("SELECT", "INBOX", False)]
