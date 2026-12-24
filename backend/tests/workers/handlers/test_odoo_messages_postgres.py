"""`odoo.messages`: what people write in a sale's chat is copied to its invoice in Odoo as internal notes (piconf, plan
of 24/12): once, only when there is an invoice, nobody gets a mail, and what is edited or deleted is there too. Odoo is a
fake that keeps the notes; invented data."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi import UploadFile
from sqlalchemy import select, update

from app.core.config import settings
from app.models.document_message import DocumentMessage
from app.models.document_message_copy import DocumentMessageCopy
from app.models.notificacion import Notificacion
from app.models.venta_pedido import EMITIDO, ENVIANDO, FACTURA, NOTA_CREDITO, VentaDocumento, VentaPedido
from app.services import document_history, document_messages
from app.services.document_history import SALES_ORDER
from app.services.odoo import messages
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, OdooNoExiste, OdooNoResponde
from app.workers.handlers import odoo_messages
from app.workers.registry import REGISTRY
from tests.routers._pg_app import engine  # noqa: F401 - Postgres instead of the conftest's SQLite
from tests.routers.test_ventas_fuera_pedidos_postgres import ANA, CLIENTE, db, usuario  # noqa: F401 - fixtures
from tests.workers.handlers.test_odoo_clientes import _ctx, _Sesiones

pytestmark = pytest.mark.postgres

MOVE = 91
PDF = b"%PDF-1.4 demo"
BELL = "odoo.message_error"


class FakeOdoo:
    """Keeps the notes and files as Odoo would. `lose`: does it, and the answer is lost; `fail`: does nothing."""

    def __init__(self) -> None:
        self.notes: dict[int, dict] = {}
        self.files: dict[int, dict] = {}
        self.calls: list[tuple[str, dict, Any]] = []
        self.moves = {MOVE}
        self.lose: set[str] = set()
        self.fail: set[str] = set()
        self.before: dict[str, Any] = {}

    def execute_kw(self, identidad, model, method, args=(), kwargs=None, timeout=None) -> Any:
        name = f"{model}.{method}"
        self.calls.append((name, dict(kwargs or {}), timeout))
        if name in self.before:
            self.before.pop(name)()
        if name in self.fail:
            raise OdooNoResponde(name, "connection error (ConnectTimeout)")
        result = getattr(self, f"{model}_{method}".replace(".", "_"))(*args, **(kwargs or {}))
        if name in self.lose:
            raise OdooNoResponde(name, "connection error (ReadTimeout)")
        return result

    def count(self, name: str) -> int:
        return sum(call == name for call, _, _ in self.calls)

    @staticmethod
    def _match(row: dict, domain: list) -> bool:
        return all(op == "=" and row[field] == value for field, op, value in domain)

    def mail_message_search(self, domain, limit=None) -> list[int]:
        return [i for i, note in self.notes.items() if self._match(note, domain)][:limit]

    def account_move_message_post(self, ids, **values) -> int:
        if ids[0] not in self.moves:
            raise OdooNoExiste("account.move.message_post", "gone")
        note_id = 500 + len(self.notes)
        self.notes[note_id] = {**values, "model": "account.move", "res_id": ids[0], "attachment_ids": []}
        return note_id

    def mail_message_write(self, ids, values) -> bool:
        links = values.pop("attachment_ids", [])
        for note in [self.notes[note_id] for note_id in ids]:
            for command, file_id, *_ in links:
                assert command == 4 and file_id in self.files
                if file_id not in note["attachment_ids"]:
                    note["attachment_ids"].append(file_id)
            note.update(values)
        return True

    def ir_attachment_search_read(self, domain, fields) -> list[dict]:
        rows = [{"id": i, **f} for i, f in self.files.items() if self._match(f, domain)]
        return [{key: row[key] for key in ("id", *fields)} for row in rows]

    def ir_attachment_create(self, vals_list) -> list[int]:
        created = []
        for values in vals_list:
            file_id = 700 + self.count("ir.attachment.create") - 1
            self.files[file_id] = values
            created.append(file_id)
        return created

    def ir_attachment_unlink(self, ids) -> bool:
        for file_id in ids:
            del self.files[file_id]
            for note in self.notes.values():
                note["attachment_ids"] = [i for i in note["attachment_ids"] if i != file_id]
        return True


@pytest.fixture()
def odoo(monkeypatch: pytest.MonkeyPatch) -> FakeOdoo:
    fake = FakeOdoo()
    monkeypatch.setattr(messages, "identidad_sistema", lambda: Identidad(7, "clave-de-prueba-no-real"))
    monkeypatch.setattr(messages, "cliente", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def _app(db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:  # noqa: F811
    monkeypatch.setattr(settings, "COMPRAS_UPLOADS_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "ODOO_ARCA_AMBIENTE", "homologation")
    monkeypatch.setattr(odoo_messages, "get_background_db", _Sesiones(db))
    monkeypatch.setattr(document_messages, "require_access", lambda _, __, kind, ___: document_messages.KINDS[kind])
    monkeypatch.setattr(document_messages, "sse_publish_any_process", lambda *_, **__: None)
    monkeypatch.setattr(document_history, "sse_publish_any_process", lambda *_, **__: None)
    yield


@pytest.fixture()
def sale(db, usuario) -> int:  # noqa: F811
    order = VentaPedido(pricing_cust_id=CLIENTE, sm_id=ANA, creado_por_usuario_id=usuario.id)
    db.add(order)
    db.commit()
    return order.id


_number = iter(range(1, 1000))


def _invoice(db, sale: int, move: int = MOVE, **changes) -> VentaDocumento:  # noqa: F811
    number = next(_number)
    issued = {
        "odoo_move_id": move,
        "ambiente": "homologation",
        "tipo": "1",
        "letra": "A",
        "numero": f"00001-{number:08d}",
        "fecha": date(2026, 12, 24),
        "cae": "86000000000001",
        "cae_vence": date(2027, 1, 3),
        "neto": 100,
        "importe_iva": 21,
        "total": 121,
    }
    if changes.get("estado", EMITIDO) != EMITIDO:
        issued = {}
    row = VentaDocumento(
        **{
            "pedido_id": sale,
            "clase": FACTURA,
            "estado": EMITIDO,
            "receptor_cust_id": CLIENTE,
            "receptor_documento_tipo": "CUIT",
            "receptor_documento": "20000000001",
            "receptor_condicion_iva": "Responsable Inscripto",
            "moneda": "ARS",
            "cotizacion": 1,
            **issued,
            **changes,
        }
    )
    db.add(row)
    db.commit()
    return row


def _write(db, user, sale: int, body: str, *files: tuple[str, bytes]) -> int:  # noqa: F811
    uploads = [UploadFile(BytesIO(content), filename=name) for name, content in files]
    return document_messages.post(db, user, SALES_ORDER, sale, body, files=uploads).id


def _run() -> dict:
    result = odoo_messages.handler.run(_ctx())
    assert result.success
    return result.detail


def _copy(db, message_id: int) -> DocumentMessageCopy:  # noqa: F811
    return db.get(DocumentMessageCopy, message_id, populate_existing=True)


def _due(db) -> None:  # noqa: F811
    db.execute(update(DocumentMessageCopy).values(next_attempt_at=datetime.now(UTC) - timedelta(minutes=1)))
    db.commit()


def test_it_looks_every_minute_and_never_delays_the_other_jobs() -> None:
    assert odoo_messages.handler in REGISTRY
    assert odoo_messages.handler.name == "odoo.messages"
    assert odoo_messages.handler.interval == timedelta(minutes=1)
    assert odoo_messages.handler.own_thread


def test_messages_wait_for_the_invoice_and_then_all_are_copied_oldest_first(db, usuario, sale, odoo) -> None:  # noqa: F811
    document_history.record(db, SALES_ORDER, sale, "Creó la venta", user_id=usuario.id)
    first = _write(db, usuario, sale, "Primero")
    _write(db, usuario, sale, "Segundo")
    _invoice(db, sale, 80, estado=ENVIANDO)
    _invoice(db, sale, 81, ambiente="production")
    assert _run() == {"copied": 0, "failed": 0}
    assert odoo.calls == [] and _copy(db, first) is None

    invoice = _invoice(db, sale)
    _invoice(db, sale, 95, clase=NOTA_CREDITO, origen_id=invoice.id)
    assert _run() == {"copied": 2, "failed": 0}
    assert [note["body"].split("<p>")[-1] for note in odoo.notes.values()] == ["Primero</p>", "Segundo</p>"]
    assert {note["res_id"] for note in odoo.notes.values()} == {MOVE}
    calls = len(odoo.calls)
    assert _run() == {"copied": 0, "failed": 0}
    assert len(odoo.calls) == calls


def test_a_note_sends_no_mail_and_says_who_wrote_it_and_when(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Mirá <b>esto</b> & avisame\nGracias")
    db.execute(update(DocumentMessage).values(created_at=datetime(2026, 12, 24, 13, 5, 7, tzinfo=UTC)))
    db.commit()
    _run()
    _, sent, _ = next(call for call in odoo.calls if call[0] == "account.move.message_post")
    context = sent.pop("context")
    assert context["mail_create_nosubscribe"] is True
    # Nothing else: no recipients, no subject, no attachments that Odoo could read as an invoice.
    assert sent == {
        "body": "<p><b>Operador Demo</b>, 24/12/2026 10:05, desde Pricing</p>"
        "<p>Mirá &lt;b&gt;esto&lt;/b&gt; &amp; avisame<br/>Gracias</p>",
        "body_is_html": True,
        "message_type": "notification",
        "subtype_xmlid": "mail.mt_note",
        "message_id": f"<pricing-document-message-{message}@pricing>",
        "date": "2026-12-24 13:05:07",
    }


def test_a_lost_answer_does_not_repeat_the_note(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola")
    odoo.lose = {"account.move.message_post"}
    assert _run() == {"copied": 0, "failed": 1}
    copy = _copy(db, message)
    assert (copy.attempts, copy.last_error) == (1, "OdooNoResponde account.move.message_post")
    assert timedelta(minutes=1) < copy.next_attempt_at - datetime.now(UTC) <= timedelta(minutes=2)
    odoo.lose = set()
    assert _run() == {"copied": 0, "failed": 0}  # not yet
    _due(db)
    assert _run() == {"copied": 1, "failed": 0}
    copy = _copy(db, message)
    assert len(odoo.notes) == 1 and copy.odoo_note_id in odoo.notes
    assert (copy.attempts, copy.last_error) == (0, None)


def test_a_message_that_fails_does_not_stop_the_others(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    _write(db, usuario, sale, "Uno")
    _write(db, usuario, sale, "Dos")
    odoo.before = {"account.move.message_post": lambda: (_ for _ in ()).throw(RuntimeError("Uno"))}
    assert _run() == {"copied": 1, "failed": 1}
    assert [note["body"].split("<p>")[-1] for note in odoo.notes.values()] == ["Dos</p>"]


def test_the_files_go_after_the_note_and_only_what_is_missing_is_sent_again(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "", ("remito.pdf", PDF), ("orden.pdf", PDF + b" 2"))
    odoo.lose = {"ir.attachment.create"}
    assert _run() == {"copied": 0, "failed": 1}
    assert [f["name"] for f in odoo.files.values()] == ["remito.pdf"]
    odoo.lose = set()
    _due(db)
    assert _run() == {"copied": 1, "failed": 0}
    note = odoo.notes[_copy(db, message).odoo_note_id]
    assert sorted(note["attachment_ids"]) == sorted(odoo.files)
    assert [f["name"] for f in odoo.files.values()] == ["remito.pdf", "orden.pdf"]
    # Of the note, never of the invoice.
    assert {(f["res_model"], f["res_id"]) for f in odoo.files.values()} == {
        ("mail.message", _copy(db, message).odoo_note_id)
    }
    assert base64.b64decode(odoo.files[700]["datas"]) == PDF
    assert odoo.files[700]["mimetype"] == "application/pdf"
    assert len(odoo.notes) == 1
    assert {timeout for name, _, timeout in odoo.calls if name == "ir.attachment.create"} == {messages.FILE_TIMEOUT}


def test_a_file_missing_from_the_disk_is_named_and_does_not_block(db, usuario, sale, odoo, tmp_path) -> None:  # noqa: F811
    _invoice(db, sale)
    _write(db, usuario, sale, "Va", ("remito <1>.pdf", PDF), ("orden.pdf", PDF))
    row = db.scalars(select(DocumentMessage)).one()
    (tmp_path / row.attachments[0].path).unlink()
    assert _run() == {"copied": 1, "failed": 0}
    (note,) = odoo.notes.values()
    lost = document_messages.nombre_seguro("remito <1>.pdf").replace("<", "&lt;").replace(">", "&gt;")
    assert f"<p>Archivo que no se encontró en Pricing: {lost}</p>" in note["body"]
    assert [f["name"] for f in odoo.files.values()] == ["orden.pdf"]


def test_an_edited_message_changes_its_note_and_its_text_is_escaped(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola", ("remito.pdf", PDF))
    _run()
    document_messages.edit(db, usuario, message, "Chau <a href='x'>link</a>")
    assert _run() == {"copied": 1, "failed": 0}
    (note,) = odoo.notes.values()
    assert "(editado)" in note["body"] and "Hola" not in note["body"]
    assert "Chau &lt;a href=&#x27;x&#x27;&gt;link&lt;/a&gt;" in note["body"]
    assert len(odoo.files) == 1 and odoo.count("account.move.message_post") == 1


def test_what_is_edited_while_it_is_being_copied_is_copied_again(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola")
    odoo.before = {"account.move.message_post": lambda: document_messages.edit(db, usuario, message, "Chau")}
    assert _run() == {"copied": 2, "failed": 0}
    (note,) = odoo.notes.values()
    assert "Chau" in note["body"]


def test_a_deleted_message_leaves_neither_its_text_nor_its_files(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Secreto", ("remito.pdf", PDF))
    _run()
    document_messages.delete(db, usuario, message)
    assert _run() == {"copied": 1, "failed": 0}
    (note,) = odoo.notes.values()
    assert note["body"].endswith("<p>Mensaje eliminado en Pricing</p>")
    assert odoo.files == {} and note["attachment_ids"] == []


def test_deleted_before_being_copied_is_never_sent(db, usuario, sale, odoo) -> None:  # noqa: F811
    message = _write(db, usuario, sale, "Secreto")
    tried = _write(db, usuario, sale, "Otro secreto")
    document_messages.delete(db, usuario, message)
    _invoice(db, sale)
    odoo.fail = {"account.move.message_post"}
    assert _run() == {"copied": 0, "failed": 1}
    document_messages.delete(db, usuario, tried)
    odoo.fail = set()
    _due(db)
    assert _run() == {"copied": 1, "failed": 0}
    assert odoo.notes == {} and _copy(db, message) is None and _copy(db, tried).odoo_note_id is None


def test_a_deleted_message_whose_answer_was_lost_is_looked_for(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Secreto")
    odoo.lose = {"account.move.message_post"}
    _run()
    document_messages.delete(db, usuario, message)
    odoo.lose = set()
    _due(db)
    _run()
    (note,) = odoo.notes.values()
    assert "Secreto" not in note["body"]


def test_what_was_deleted_in_odoo_is_not_made_again(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    copied = _write(db, usuario, sale, "Hola")
    _run()
    odoo.notes.clear()
    document_messages.edit(db, usuario, copied, "Chau")
    odoo.moves.clear()
    never = _write(db, usuario, sale, "Nuevo")
    assert _run() == {"copied": 0, "failed": 0}
    assert odoo.notes == {} and _copy(db, copied).stopped and _copy(db, never).stopped
    calls = len(odoo.calls)
    _due(db)
    _run()
    assert len(odoo.calls) == calls


def test_a_message_stays_on_its_invoice_and_new_ones_go_to_the_newest(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    first = _write(db, usuario, sale, "Uno")
    _run()
    odoo.moves.add(99)
    _invoice(db, sale, 99)
    document_messages.edit(db, usuario, first, "Uno bis")
    _write(db, usuario, sale, "Dos")
    _run()
    assert [(n["res_id"], n["body"].split("<p>")[-1]) for n in odoo.notes.values()] == [
        (MOVE, "Uno bis</p>"),
        (99, "Dos</p>"),
    ]


def test_the_eighth_failure_rings_once_and_it_goes_on(db, usuario, sale, odoo, monkeypatch) -> None:  # noqa: F811
    told = []
    monkeypatch.setattr(odoo_messages, "crear_notificaciones_para_permisos", lambda _, **k: told.append(k))
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Texto privado")
    odoo.fail = {"account.move.message_post"}
    for _ in range(10):
        _due(db)
        _run()
    (notice,) = told
    assert notice["tipo"] == BELL and notice["permisos_requeridos"] == ["usuarios.gestionar_odoo"]
    assert f"N° {sale}" in notice["mensaje"] and "privado" not in notice["mensaje"]
    copy = _copy(db, message)
    assert copy.attempts == 10
    assert timedelta(hours=5) < copy.next_attempt_at - datetime.now(UTC) <= timedelta(hours=6)
    odoo.fail = set()
    _due(db)
    assert _run() == {"copied": 1, "failed": 0}


def test_a_long_outage_rings_once_and_not_once_per_message(db, usuario, sale, odoo, monkeypatch) -> None:  # noqa: F811
    told = []
    monkeypatch.setattr(odoo_messages, "crear_notificaciones_para_permisos", lambda _, **k: told.append(k))
    _invoice(db, sale)
    for body in ("Uno", "Dos", "Tres"):
        _write(db, usuario, sale, body)
    odoo.fail = {"mail.message.search"}
    for _ in range(9):
        _due(db)
        _run()
    assert len(told) == 1
    odoo.fail = set()
    _due(db)
    assert _run() == {"copied": 3, "failed": 0}
    # Solved: another outage is told again.
    _write(db, usuario, sale, "Cuatro")
    odoo.fail = {"mail.message.search"}
    for _ in range(9):
        _due(db)
        _run()
    assert len(told) == 2


def test_one_that_never_gets_through_does_not_silence_another_problem(db, usuario, sale, odoo, monkeypatch) -> None:  # noqa: F811
    told = []
    monkeypatch.setattr(odoo_messages, "crear_notificaciones_para_permisos", lambda _, **k: told.append(k))
    _invoice(db, sale)
    _write(db, usuario, sale, "Uno", ("remito.pdf", PDF))
    odoo.fail = {"ir.attachment.create"}
    for _ in range(8):
        _due(db)
        _run()
    _write(db, usuario, sale, "Dos")
    odoo.fail |= {"account.move.message_post"}
    for _ in range(8):
        _due(db)
        _run()
    assert len(told) == 2


def _two_minutes_pass(db) -> None:  # noqa: F811
    """After a failure that has to wait hours for its next attempt."""
    now = datetime.now(UTC)
    copy = db.scalars(select(DocumentMessageCopy).execution_options(populate_existing=True)).one()
    assert timedelta(minutes=1) < copy.changed_attempt_at - now <= timedelta(minutes=2)
    copy.next_attempt_at, copy.changed_attempt_at = now + timedelta(hours=5), now
    db.commit()


def test_what_is_deleted_while_it_waits_to_retry_waits_two_minutes_not_hours(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Secreto", ("remito.pdf", PDF))
    odoo.fail = {"ir.attachment.create"}
    assert _run() == {"copied": 0, "failed": 1}  # the note is there, its file is not
    _two_minutes_pass(db)
    assert _run() == {"copied": 0, "failed": 0}  # it did not change: it waits its hours
    document_messages.delete(db, usuario, message)
    assert _run() == {"copied": 1, "failed": 0}
    (note,) = odoo.notes.values()
    assert "Secreto" not in note["body"]


def test_edited_while_a_slow_odoo_saves_it_the_note_is_not_repeated(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola")
    post, slow = odoo.account_move_message_post, []

    def still_saving(ids, **values) -> int:
        slow.append((ids, values))
        document_messages.edit(db, usuario, message, "Chau")
        raise OdooNoResponde("account.move.message_post", "connection error (ReadTimeout)")

    odoo.account_move_message_post = still_saving
    assert _run() == {"copied": 0, "failed": 1}
    odoo.account_move_message_post = post
    assert _run() == {"copied": 0, "failed": 0}  # changed or not, Odoo may still be at it
    (ids, values), *_ = slow
    post(ids, **values)
    _two_minutes_pass(db)
    assert _run() == {"copied": 1, "failed": 0}
    (note,) = odoo.notes.values()
    assert "Chau" in note["body"] and "Hola" not in note["body"]


def test_what_changes_in_a_note_pricing_knows_does_not_wait(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola")
    _run()
    document_messages.edit(db, usuario, message, "Chau")
    odoo.fail = {"mail.message.write"}
    assert _run() == {"copied": 0, "failed": 1}
    odoo.fail = set()
    document_messages.delete(db, usuario, message)
    assert _run() == {"copied": 1, "failed": 0}
    (note,) = odoo.notes.values()
    assert note["body"].endswith("<p>Mensaje eliminado en Pricing</p>")


def test_if_a_note_was_repeated_both_change_and_neither_keeps_what_was_deleted(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola", ("remito.pdf", PDF))
    _run()
    (first,) = odoo.notes.values()
    odoo.notes[999] = {**first, "attachment_ids": []}
    document_messages.edit(db, usuario, message, "Chau")
    assert _run() == {"copied": 1, "failed": 0}
    assert ["Chau" in note["body"] for note in odoo.notes.values()] == [True, True]
    assert {f["res_id"] for f in odoo.files.values()} == set(odoo.notes)
    document_messages.delete(db, usuario, message)
    assert _run() == {"copied": 1, "failed": 0}
    assert all(note["body"].endswith("<p>Mensaje eliminado en Pricing</p>") for note in odoo.notes.values())
    assert odoo.files == {} and len(odoo.notes) == 2


def test_a_note_on_another_invoice_is_found_when_pricing_lost_track_of_it(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola")
    _run()
    odoo.moves.add(99)
    _invoice(db, sale, 99)
    db.delete(_copy(db, message))  # as after a downgrade and an upgrade
    db.commit()
    assert _run() == {"copied": 1, "failed": 0}
    assert [note["res_id"] for note in odoo.notes.values()] == [MOVE]


def test_with_odoo_off_no_attempt_is_spent(db, usuario, sale, odoo, monkeypatch) -> None:  # noqa: F811
    _invoice(db, sale)
    message = _write(db, usuario, sale, "Hola")

    def off():
        raise OdooNoConfigurado("ODOO_URL is not set")

    monkeypatch.setattr(messages, "cliente", off)
    assert _run() == {"skipped": "not configured"}
    assert _copy(db, message) is None and db.query(Notificacion).count() == 0


def test_it_stops_at_its_deadline(db, usuario, sale, odoo) -> None:  # noqa: F811
    _invoice(db, sale)
    _write(db, usuario, sale, "Hola")
    assert odoo_messages.handler.run(_ctx(segundos=-1)).detail == {"copied": 0, "failed": 0}
    assert odoo.calls == []
