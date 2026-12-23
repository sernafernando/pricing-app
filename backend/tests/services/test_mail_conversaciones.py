"""Threading of the grouped mail list (odd/tasks/mail-conversaciones.md S6): Message-ID, In-Reply-To and the whole
References chain inside one mailbox, tolerant of missing parents and of any arrival order, never by subject.
Invented data."""

from __future__ import annotations

from itertools import permutations
from typing import Optional

import pytest

from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailMensaje
from app.scripts.mail_conversaciones_recalcular import recalcular
from app.services.mail import conversaciones, sync


def _buzon(db, direccion: str) -> int:
    b = MailBuzon(
        direccion=direccion, nombre="Ventas", imap_host="imap.example.com", imap_puerto=993,
        smtp_host="smtp.example.com", smtp_puerto=465, usuario=direccion, password_cifrada=b"x",
    )  # fmt: skip
    db.add(b)
    db.commit()
    return b.id


@pytest.fixture()
def buzon(db) -> int:
    return _buzon(db, "ventas@example.com")


def _crudo(nombre: str, refs: str = "", responde: Optional[str] = None, asunto: Optional[str] = None) -> bytes:
    """A mail `<nombre@x>`; `refs` are the names of its References chain, `responde` its raw In-Reply-To."""
    cabeceras = ["From: a@example.org", "To: ventas@example.com", f"Subject: {asunto or nombre}"]
    cabeceras += ["Date: Mon, 14 Dec 2026 10:00:00 -0300", f"Message-ID: <{nombre}@x>"]
    if refs:
        cabeceras.append("References: " + "\r\n ".join(f"<{r}@x>" for r in refs.split()))
    if responde:
        cabeceras.append(f"In-Reply-To: {responde}")
    return ("\r\n".join(cabeceras) + "\r\n\r\nHola\r\n").encode()


def _guardar(db, buzon: int, *crudos: bytes, carpeta: str = "INBOX", lote: bool = False) -> None:
    desde = db.query(MailMensaje).count() + 1
    filas = [sync.mensaje(buzon, carpeta, 7, desde + n, c, True) for n, c in enumerate(crudos)]
    for grupo in [filas] if lote else [[f] for f in filas]:
        assert sync.guardar(db, grupo) == len(grupo)
        db.commit()


def _grupos(db, buzon: int) -> set[frozenset[str]]:
    db.expire_all()
    grupos: dict[str, set[str]] = {}
    for m in db.query(MailMensaje).filter_by(buzon_id=buzon):
        grupos.setdefault(conversaciones.clave(m), set()).add(m.message_id.strip("<>").split("@")[0])
    return {frozenset(g) for g in grupos.values()}


CADENA = {
    "raiz": _crudo("raiz"),
    "r1": _crudo("r1", responde="<raiz@x>"),  # no References
    "r2": _crudo("r2", responde="<r1@x>"),  # names only its parent
    "r3": _crudo("r3", refs="r1 r2"),  # a chain cut at the start
}


@pytest.mark.parametrize("orden", list(permutations(CADENA)))
def test_a_conversation_is_one_whatever_the_arrival_order(db, buzon, orden):
    _guardar(db, buzon, *(CADENA[n] for n in orden))
    assert _grupos(db, buzon) == {frozenset(CADENA)}


def test_a_batch_is_joined_too(db, buzon):
    _guardar(db, buzon, *CADENA.values(), lote=True)
    assert _grupos(db, buzon) == {frozenset(CADENA)}


def test_replies_that_share_a_missing_parent_stay_together(db, buzon):
    _guardar(db, buzon, _crudo("a", refs="perdido1 perdido2"), _crudo("b", refs="perdido2 perdido3"))
    assert _grupos(db, buzon) == {frozenset({"a", "b"})}


def test_the_same_subject_alone_never_joins(db, buzon):
    _guardar(db, buzon, _crudo("a", asunto="Consulta"), _crudo("b", asunto="Re: Consulta"))
    assert _grupos(db, buzon) == {frozenset({"a"}), frozenset({"b"})}


def test_prose_in_an_old_in_reply_to_joins_nothing_but_its_id(db, buzon):
    _guardar(
        db, buzon, _crudo("raiz"), _crudo("otra"), _crudo("z", responde='"Message of Monday from Ana" <raiz@x>'),
        _crudo("w", responde='"Message of Monday from Luis"'),
    )  # fmt: skip
    assert _grupos(db, buzon) == {frozenset({"raiz", "z"}), frozenset({"otra"}), frozenset({"w"})}


def test_another_mailbox_never_joins_and_the_crm_thread_is_untouched(db, buzon):
    ajeno = _buzon(db, "gerencia@example.com")
    _guardar(db, ajeno, _crudo("r1", responde="<raiz@x>"))
    _guardar(db, buzon, *CADENA.values())
    assert _grupos(db, ajeno) == {frozenset({"r1"})}
    hilos = {m.message_id: m.hilo_id for m in db.query(MailMensaje).filter_by(buzon_id=buzon)}
    assert hilos == {"<raiz@x>": "<raiz@x>", "<r1@x>": "<raiz@x>", "<r2@x>": "<r1@x>", "<r3@x>": "<r1@x>"}


def test_a_joined_conversation_keeps_the_key_of_its_oldest_mail(db, buzon):
    _guardar(db, buzon, CADENA["r1"])
    antes = conversaciones.clave(db.query(MailMensaje).one())
    _guardar(db, buzon, CADENA["r2"], CADENA["r3"])
    assert {conversaciones.clave(m) for m in db.query(MailMensaje)} == {antes}


def test_a_failure_joining_never_loses_the_mail(db, buzon, monkeypatch):
    def falla(*a):
        raise RuntimeError("x")

    monkeypatch.setattr(conversaciones, "enlazar", falla)
    _guardar(db, buzon, CADENA["r2"])
    assert db.query(MailMensaje).one().hilo_id == "<r1@x>"


class TestRecalcular:
    def _viejos(self, db, buzon) -> None:
        """As stored before the column existed."""
        _guardar(db, buzon, *CADENA.values(), _crudo("sola"))
        db.query(MailMensaje).update({MailMensaje.conversacion: None})
        db.commit()
        assert len(_grupos(db, buzon)) == 3

    def test_the_dry_run_counts_and_changes_nothing(self, db, buzon):
        self._viejos(db, buzon)
        (linea,) = recalcular(db, apply=False)
        assert linea == {
            "buzon_id": buzon, "mails": 5, "conversaciones_antes": 3, "conversaciones": 2, "mas_larga": 4, "filas": 2,
        }  # fmt: skip
        assert len(_grupos(db, buzon)) == 3

    def test_apply_joins_them_and_a_second_run_changes_nothing(self, db, buzon):
        self._viejos(db, buzon)
        list(recalcular(db, apply=True))
        assert _grupos(db, buzon) == {frozenset(CADENA), frozenset({"sola"})}
        (linea,) = recalcular(db, apply=True)
        assert (linea["filas"], linea["conversaciones_antes"]) == (0, 2)
