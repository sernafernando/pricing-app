"""Mail S1 (handoffs/mail-estetica-y-enviados-tarea.md): the send stores its own copy of a sent mail while `mail.sync`
may be reading the same message from the Sent folder in another process. Both store through `sync.guardar`, which
takes a per-folder lock, so the second one sees the first one's row and the mail is never stored twice. Real
PostgreSQL, two connections. Invented data."""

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
from app.services.mail import envio, sync
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [MailBuzon.__table__, MailMensaje.__table__, MailAdjunto.__table__]
CARPETA = "INBOX.Sent"


def _crudo() -> bytes:
    m = EmailMessage()
    m["From"] = "ventas@example.com"
    m["To"] = "cliente@example.org"
    m["Subject"] = "Presupuesto"
    m["Date"] = "Tue, 15 Dec 2026 13:30:00 -0300"
    m["Message-ID"] = "<enviado@example.com>"
    m.set_content("Va el presupuesto.")
    return m.as_bytes()


@pytest.fixture()
def fabrica() -> Iterator[sessionmaker]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"mail_env_{uuid.uuid4().hex[:8]}"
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
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _filas(fabrica) -> list[tuple[int, int]]:
    with fabrica() as db:
        return [(m.uidvalidity, m.uid) for m in db.query(MailMensaje).order_by(MailMensaje.id)]


def _en_otro_hilo(funcion) -> tuple[threading.Thread, threading.Event]:
    listo = threading.Event()

    def correr():
        funcion()
        listo.set()

    hilo = threading.Thread(target=correr, daemon=True)
    hilo.start()
    return hilo, listo


def test_the_send_waits_for_a_sync_that_is_storing_the_same_folder_and_does_not_duplicate(fabrica):
    sincro: Session = fabrica()
    try:
        # The sync is storing the server's copy and has not committed yet.
        assert sync.guardar(sincro, [sync.mensaje(1, CARPETA, 9, 42, _crudo(), False)]) == 1

        def enviar():
            with fabrica() as db:
                envio.guardar_en_enviados(db, 1, CARPETA, _crudo(), None, envio_id=5)
                db.commit()

        hilo, listo = _en_otro_hilo(enviar)
        assert not listo.wait(1.0), "the send must wait for the sync's lock on the folder"
        sincro.commit()
        hilo.join(10)
        assert listo.is_set()
    finally:
        sincro.close()
    assert _filas(fabrica) == [(9, 42)]


def test_a_sync_that_reads_the_folder_while_the_send_stores_its_copy_takes_it_over(fabrica):
    db: Session = fabrica()
    try:
        envio.guardar_en_enviados(db, 1, CARPETA, _crudo(), None, envio_id=5)  # not committed yet

        def sincronizar():
            with fabrica() as otra:
                sync.guardar(otra, [sync.mensaje(1, CARPETA, 9, 42, _crudo(), False)])
                otra.commit()

        hilo, listo = _en_otro_hilo(sincronizar)
        assert not listo.wait(1.0), "the sync must wait for the send's lock on the folder"
        db.commit()
        hilo.join(10)
        assert listo.is_set()
    finally:
        db.close()
    assert _filas(fabrica) == [(9, 42)]  # one row, now under the server's UID
