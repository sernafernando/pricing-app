"""Mail: every folder (handoffs/mail-todas-las-carpetas-tarea.md, verify #2732): a move in a request and a `mail.sync`
pass of the destination folder may run at once. The move's steps and `sync.guardar` take the per-folder locks of both
folders in one stable order, so whichever goes second sees the first one's row: the mail is never stored twice and no
row is left waiting. Real PostgreSQL, two connections. Invented data."""

from __future__ import annotations

import threading
import uuid
from email.message import EmailMessage
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailAdjunto, MailMensaje
from app.services.mail import acciones, sync
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [MailBuzon.__table__, MailMensaje.__table__, MailAdjunto.__table__]


def _crudo() -> bytes:
    m = EmailMessage()
    m["From"] = "cliente@example.org"
    m["To"] = "ventas@example.com"
    m["Subject"] = "Consulta"
    m["Date"] = "Tue, 15 Dec 2026 13:30:00 -0300"
    m["Message-ID"] = "<movido@example.org>"
    m.set_content("Hola")
    return m.as_bytes()


@pytest.fixture()
def fabrica() -> Iterator[sessionmaker]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"mail_mov_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE proveedores (id INTEGER PRIMARY KEY)"))
            for table in _TABLES:
                table.create(bind=conn)
            conn.execute(
                text(
                    "INSERT INTO mail_buzones (id, direccion, nombre, imap_host, imap_puerto, smtp_host, smtp_puerto,"
                    " usuario, password_cifrada, activo) VALUES (1, 'ventas@example.com', 'Ventas', 'imap.example.com',"
                    " 993, 'smtp.example.com', 465, 'ventas@example.com', 'x', true)"
                )
            )
        fabrica_ = sessionmaker(bind=engine)
        with fabrica_() as db:
            fila = sync.mensaje(1, "INBOX.Archive", 5, 4, _crudo(), True)
            fila.leido = True
            db.add(fila)
            db.commit()
        yield fabrica_
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _fila(fabrica) -> acciones._Fila:
    with fabrica() as db:
        return acciones._fila(db.query(MailMensaje).one())


def _filas(fabrica) -> list[tuple]:
    with fabrica() as db:
        return [(m.carpeta, m.uidvalidity, m.uid, m.leido) for m in db.query(MailMensaje).order_by(MailMensaje.id)]


def _en_otro_hilo(funcion) -> tuple[threading.Thread, threading.Event]:
    listo = threading.Event()

    def correr():
        funcion()
        listo.set()

    hilo = threading.Thread(target=correr, daemon=True)
    hilo.start()
    return hilo, listo


def _sync_guarda(fabrica) -> None:
    with fabrica() as db:
        sync.guardar(db, [sync.mensaje(1, "INBOX", 7, 57, _crudo(), True)])
        db.commit()


def test_a_sync_storing_the_moved_mail_first_and_the_move_registering_after_leave_one_row(fabrica):
    f = _fila(fabrica)
    with fabrica() as db:
        acciones._a_esperar(db, [f], "INBOX", True)
    sincro: Session = fabrica()
    try:
        # The destination's sync is storing the mail under its new UID and has not committed yet.
        sync.guardar(sincro, [sync.mensaje(1, "INBOX", 7, 57, _crudo(), True)])

        def registrar():
            with fabrica() as db:
                acciones._reubicar(db, [f], [], {4: (7, 57)}, "INBOX")

        hilo, listo = _en_otro_hilo(registrar)
        assert not listo.wait(1.0), "the move must wait for the sync's lock on the destination"
        sincro.commit()
        hilo.join(10)
        assert listo.is_set()
    finally:
        sincro.close()
    assert _filas(fabrica) == [("INBOX", 7, 57, True)]  # the sync took the waiting row over: Pricing's state kept


def test_a_move_registering_first_and_a_sync_reading_the_new_uid_after_leave_one_row(fabrica):
    f = _fila(fabrica)
    with fabrica() as db:
        acciones._a_esperar(db, [f], "INBOX", True)
    mover: Session = fabrica()
    try:
        sync.bloquear_carpetas(mover, 1, "INBOX.Archive", "INBOX")  # the move holds both folders, uncommitted
        mover.query(MailMensaje).update(
            {MailMensaje.uidvalidity: 7, MailMensaje.uid: 57, MailMensaje.movido_desde: None}
        )

        hilo, listo = _en_otro_hilo(lambda: _sync_guarda(fabrica))
        assert not listo.wait(1.0), "the sync must wait for the move's lock on the destination"
        mover.commit()
        hilo.join(10)
        assert listo.is_set()
    finally:
        mover.close()
    assert _filas(fabrica) == [("INBOX", 7, 57, True)]
