"""The grouped mail list on real PostgreSQL (odd/tasks/mail-conversaciones.md S6 and its performance line): the search by
Message-ID, two folders storing at once, and the list over ten times the mail of production. Invented data."""

from __future__ import annotations

import threading
import time
import uuid
from typing import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailSyncEstado
from app.scripts.mail_conversaciones_recalcular import recalcular
from app.services.mail import bandeja, conversaciones, sync
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable, _restore_pristine_pg_types

pytestmark = pytest.mark.postgres

_TABLES = [MailBuzon.__table__, MailMensaje.__table__, MailAdjunto.__table__, MailSyncEstado.__table__]


@pytest.fixture()
def fabrica() -> Iterator[sessionmaker]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    _restore_pristine_pg_types(_TABLES)
    schema = f"mail_conv_{uuid.uuid4().hex[:8]}"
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
                    " usuario, password_cifrada, activo) SELECT n, 'b' || n || '@example.com', 'Ventas',"
                    " 'imap.example.com', 993, 'smtp.example.com', 465, 'u', 'x', true FROM generate_series(1, 20) n"
                )
            )
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def _fila(nombre: str, uid: int, refs: str, carpeta: str = "INBOX") -> MailMensaje:
    crudo = (
        f"From: a@example.org\r\nTo: b1@example.com\r\nSubject: {nombre}\r\nMessage-ID: <{nombre}@x>\r\n"
        f"References: {refs}\r\n\r\nHola\r\n"
    )
    return sync.mensaje(1, carpeta, 7, uid, crudo.encode(), True)


def _claves(fabrica) -> set[str]:
    with fabrica() as db:
        return {conversaciones.clave(m) for m in db.query(MailMensaje)}


def test_any_id_of_the_chain_joins_however_the_header_separates_them(fabrica):
    with fabrica() as db:
        for uid, (nombre, refs) in enumerate(
            [("a", "<p1@x><p2@x>"), ("b", "<p2@x>,<p3@x>"), ("c", "<p0@x>\r\n\t<p3@x>"), ("d", "<p4@x>")], start=1
        ):
            assert sync.guardar(db, [_fila(nombre, uid, refs)]) == 1
        db.commit()
    assert _claves(fabrica) == {"<p1@x><p2@x>", "<p4@x>"}


def test_two_folders_storing_at_once_end_in_one_conversation(fabrica):
    """The second one waits for the first one's commit, so it sees the mail that joins them."""
    uno: Session = fabrica()
    listo = threading.Event()

    def otro() -> None:
        with fabrica() as db:
            sync.guardar(db, [_fila("b", 2, "<p2@x> <p3@x>", "Sent")])
            db.commit()
        listo.set()

    try:
        sync.guardar(uno, [_fila("a", 1, "<p1@x> <p2@x>")])
        hilo = threading.Thread(target=otro, daemon=True)
        hilo.start()
        assert not listo.wait(0.7), "it must wait for the mailbox's conversations lock"
        uno.commit()
        hilo.join(10)
        assert listo.is_set()
    finally:
        uno.close()
    assert _claves(fabrica) == {"<p1@x>"}


# Production on 23/12: 13,634 mails, the biggest mailbox 2,904. Here 140,000 in 20 mailboxes, 35,000 in the biggest,
# with bodies of the usual size, 1 in 5 mails being an answer.
_VOLUMEN = """
INSERT INTO mail_mensajes (buzon_id, carpeta, uidvalidity, uid, message_id, in_reply_to, referencias, hilo_id, entrante,
                           de, de_nombre, para, cc, asunto, fecha, texto, tiene_adjuntos, leido)
SELECT CASE WHEN n % 4 = 0 THEN 1 ELSE 2 + n % 19 END, CASE WHEN n % 6 = 0 THEN 'Sent' ELSE 'INBOX' END, 7, n,
       '<' || md5(n::text) || '@example.org>', r.ref, r.ref, coalesce(r.ref, '<' || md5(n::text) || '@example.org>'),
       n % 6 <> 0, 'ana' || n % 500 || '@example.org', 'Ana', '["b@example.com"]', '[]', 'Asunto ' || n,
       timestamptz '2026-01-01' + n * interval '3 minutes', repeat(md5(n::text), 25), false, n % 10 <> 0
FROM generate_series(1, 140000) n,
     LATERAL (SELECT CASE WHEN n % 20 = 0 AND n > 400 THEN '<' || md5((n - 380 + n % 60)::text) || '@example.org>' END) r(ref)
"""


@pytest.mark.volume
def test_the_list_is_fast_over_ten_times_the_mail_of_production(fabrica, monkeypatch):
    monkeypatch.setattr(bandeja, "buzon_ids", lambda db, usuario: list(range(1, 21)))
    with fabrica() as db:
        db.execute(text(_VOLUMEN))
        db.commit()
        db.execute(text("ANALYZE mail_mensajes"))
        tiempos = {}

        def medir(nombre: str, funcion) -> None:
            funcion()
            desde = time.perf_counter()
            funcion()
            tiempos[nombre] = round((time.perf_counter() - desde) * 1000)

        filtros = {"buzon_id": 1, "carpeta": None, "q": None}
        ultimo = db.query(MailMensaje.id).filter_by(buzon_id=1).order_by(MailMensaje.id.desc()).first()[0]
        medir("one mailbox", lambda: conversaciones.listar(db, None, offset=0, limit=50, **filtros))
        medir("all", lambda: conversaciones.listar(db, None, offset=0, limit=50, **{**filtros, "buzon_id": None}))
        medir(
            "inbox", lambda: conversaciones.listar(db, None, offset=0, limit=50, **{**filtros, "carpeta": "recibidos"})
        )
        medir("search", lambda: conversaciones.listar(db, None, offset=0, limit=50, **{**filtros, "q": "Asunto 13"}))
        medir("tree", lambda: conversaciones.arbol(db, db.get(MailMensaje, ultimo)))
        medir("plain list", lambda: bandeja.listar(db, None, offset=0, limit=50, **filtros))
        medir("recalculate, dry run", lambda: list(recalcular(db, apply=False)))
        desde = time.perf_counter()
        sync.guardar(db, [_fila("nuevo", 200000, "<p2@x> <p3@x>")])
        tiempos["store one"] = round((time.perf_counter() - desde) * 1000)
        db.rollback()
        # A night backfill: a full batch, each mail with the References of a long thread (30 ids).
        lote = [_fila(f"lote{n}", 300000 + n, " ".join(f"<r{n}-{i}@x>" for i in range(30))) for n in range(100)]
        desde = time.perf_counter()
        sync.guardar(db, lote)
        tiempos["store 100"] = round((time.perf_counter() - desde) * 1000)
        db.rollback()
    print("ms:", tiempos)
    assert max(tiempos[k] for k in ("one mailbox", "all", "inbox", "search")) < 3000, tiempos
    assert max(tiempos[k] for k in ("tree", "store one")) < 1500, tiempos
    assert tiempos["store 100"] < 15000, tiempos
