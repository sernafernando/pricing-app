"""The mail list grouped by conversation (odd/tasks/mail-conversaciones.md S1, S2, S5, S7, S8). Invented data."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.models.auditoria import Auditoria
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje, MailSyncEstado


def _buzon(db, direccion: str) -> MailBuzon:
    b = MailBuzon(
        direccion=direccion, nombre="Ventas", imap_host="imap.example.com", imap_puerto=993,
        smtp_host="smtp.example.com", smtp_puerto=465, usuario=direccion, password_cifrada=b"x",
    )  # fmt: skip
    db.add(b)
    db.flush()
    return b


def _mail(db, buzon, nombre: str, dia: int, *, hilo: str, refs: str = "", **campos: Any) -> MailMensaje:
    entrante = campos.get("entrante", True)
    valores = {
        "carpeta": "INBOX" if entrante else "Sent",
        "entrante": True,
        "leido": True,
        "de": "ana@example.org" if entrante else buzon.direccion,
        "de_nombre": "Ana" if entrante else "Ventas",
        "para": [buzon.direccion] if entrante else ["ana@example.org"],
        "asunto": f"Asunto {nombre}",
        "texto": f"Texto {nombre}\n\nOn Mon, X wrote:\n> viejo",
        **campos,
    }
    m = MailMensaje(
        buzon_id=buzon.id, uidvalidity=7, uid=db.query(MailMensaje).count() + 1, message_id=f"<{nombre}@x>",
        referencias=" ".join(f"<{r}@x>" for r in refs.split()) or None, hilo_id=f"<{hilo}@x>", cc=[],
        fecha=datetime(2026, 12, dia, 10, 0, tzinfo=UTC), **valores,
    )  # fmt: skip
    db.add(m)
    db.flush()
    return m


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, "mail.ver")


@pytest.fixture()
def d(db, active_user) -> dict[str, Any]:
    propio, otro, ajeno = (_buzon(db, f"{n}@example.com") for n in ("ventas", "compras", "gerencia"))
    for b in (propio, otro):
        db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=active_user.id))
    for carpeta, flags in (("INBOX", []), ("Sent", ["\\Sent"]), ("Trash", ["\\Trash"]), ("Archivo", [])):
        db.add(MailSyncEstado(buzon_id=propio.id, carpeta=carpeta, delimitador=".", atributos=flags))
    r = {
        "propio": propio,
        "otro": otro,
        "ajeno": ajeno,
        "c1": _mail(db, propio, "c1", 1, hilo="c1"),
        "c2": _mail(db, propio, "c2", 2, hilo="c1", refs="c1", entrante=False),
        "c3": _mail(db, propio, "c3", 5, hilo="c1", refs="c1 c2", carpeta="Archivo", leido=False, tiene_adjuntos=True),
        "sola": _mail(db, propio, "sola", 4, hilo="sola", leido=False),
        "copia": _mail(db, otro, "c1", 3, hilo="c1"),  # the same thread in my other mailbox
        "secreto": _mail(db, ajeno, "c4", 9, hilo="c1", refs="c1", leido=False),
    }
    db.commit()
    return r


@pytest.fixture()
def pedir(client, auth_headers, ver):
    def _pedir(ruta: str, esperado: int = 200, **params: Any) -> Any:
        r = client.get(f"/api/mail/{ruta}", params=params, headers=auth_headers)
        assert r.status_code == esperado, r.text
        return r.json()

    return _pedir


def _ids(pagina: dict) -> list[list[int]]:
    return [c["ids"] for c in pagina["conversaciones"]]


class TestLista:
    def test_one_row_per_conversation_newest_first(self, pedir, d):
        r = pedir("conversaciones")
        assert _ids(r) == [[d["c1"].id, d["c2"].id, d["c3"].id], [d["sola"].id], [d["copia"].id]]
        assert r["total"] == 3
        fila = r["conversaciones"][0]
        assert fila["asunto"] == "Asunto c1"  # the first mail's
        assert fila["participantes"] == ["Ana", "Ventas"]
        assert (fila["cantidad"], fila["ids_no_leidos"], fila["tiene_adjuntos"]) == (3, [d["c3"].id], True)
        assert fila["fecha"].startswith("2026-12-05")
        assert fila["extracto"] == "Texto c3"
        assert fila["ids_enviados"] == [d["c2"].id]
        assert dict(zip(fila["ids"], fila["carpetas"], strict=True))[d["c2"].id] == d["c2"].carpeta
        assert fila["coincidencias"] == []

    def test_a_mailbox_that_is_not_mine_adds_nothing_and_is_404(self, pedir, d):
        assert d["secreto"].id not in sum(_ids(pedir("conversaciones")), [])
        pedir("conversaciones", 404, buzon_id=d["ajeno"].id)
        pedir("seleccion-conversaciones", 404, buzon_id=d["ajeno"].id)
        pedir(f"mensajes/{d['secreto'].id}/conversacion", 404)
        assert pedir("posicion", mensaje_id=d["secreto"].id, agrupar=True) == {"offset": None}

    def test_only_what_i_sent_says_who_i_wrote_to(self, db, pedir, d):
        _mail(db, d["propio"], "env", 20, hilo="env", entrante=False, para=["luis@example.org"])
        db.commit()
        fila = pedir("conversaciones")["conversaciones"][0]
        assert (fila["solo_enviados"], fila["participantes"]) == (True, ["luis@example.org"])

    def test_pages_count_conversations(self, pedir, d):
        r = pedir("conversaciones", limit=1, offset=1)
        assert (_ids(r), r["total"]) == ([[d["sola"].id]], 3)
        r = pedir("conversaciones", limit=1, offset=9)
        assert (_ids(r), r["total"]) == ([], 3)

    def test_a_conversation_shows_whole_when_any_mail_matches(self, pedir, d):
        entera = [d["c1"].id, d["c2"].id, d["c3"].id]
        r = pedir("conversaciones", q="Asunto c2")
        assert (_ids(r), r["total"]) == ([entera], 1)
        assert r["conversaciones"][0]["coincidencias"] == [d["c2"].id]
        assert _ids(pedir("conversaciones", carpeta="enviados")) == [entera]
        assert _ids(pedir("conversaciones", carpeta_servidor="Archivo", buzon_id=d["propio"].id)) == [entera]
        r = pedir("conversaciones", no_leidos=True)  # the unread mail of INBOX, as in the plain list
        assert (_ids(r), r["conversaciones"][0]["coincidencias"]) == ([[d["sola"].id]], [d["sola"].id])

    def test_the_unread_total_is_the_one_of_the_plain_list(self, pedir, d):
        assert pedir("conversaciones")["no_leidos"] == pedir("mensajes")["no_leidos"] == 1

    def test_the_link_of_the_conversation_is_its_newest_linked_mail(self, db, pedir, d):
        d["c1"].cliente_cust_id = 5
        db.commit()
        assert pedir("conversaciones")["conversaciones"][0]["vinculo"]["id"] == 5
        r = pedir("conversaciones", vinculo="sin_vincular", buzon_id=d["propio"].id)
        assert r["conversaciones"][0]["coincidencias"] == [d["c2"].id, d["c3"].id]

    def test_trash_stays_out_and_inside_it_a_conversation_is_only_what_is_there(self, db, pedir, d):
        tirado = _mail(db, d["propio"], "c5", 8, hilo="c1", refs="c1", carpeta="Trash")
        db.commit()
        assert tirado.id not in sum(_ids(pedir("conversaciones")), [])
        en_trash = {"carpeta_servidor": "Trash", "buzon_id": d["propio"].id}
        assert _ids(pedir("conversaciones", **en_trash)) == [[tirado.id]]
        assert [m["id"] for m in pedir(f"mensajes/{tirado.id}/conversacion")] == [tirado.id]
        assert tirado.id not in [m["id"] for m in pedir(f"mensajes/{d['c1'].id}/conversacion")]
        assert pedir("seleccion-conversaciones", **en_trash)["ids"] == [tirado.id]


class TestArbol:
    def _arbol(self, pedir, m) -> list[tuple[str, int]]:
        return [(f["asunto"].split()[-1], f["nivel"]) for f in pedir(f"mensajes/{m.id}/conversacion")]

    def test_each_reply_hangs_from_the_mail_it_answers(self, db, pedir, d):
        _mail(db, d["propio"], "rama", 6, hilo="c1", refs="c1")
        db.commit()
        assert self._arbol(pedir, d["c3"]) == [("c1", 0), ("c2", 1), ("c3", 2), ("rama", 1)]

    def test_a_missing_parent_hangs_from_the_nearest_ancestor_else_the_first(self, db, pedir, d):
        _mail(db, d["propio"], "sinpadre", 6, hilo="c1", refs="c1 c2 perdido")
        _mail(db, d["propio"], "huerfano", 7, hilo="c1", refs="nadie")
        db.commit()
        assert self._arbol(pedir, d["c1"]) == [("c1", 0), ("c2", 1), ("c3", 2), ("sinpadre", 2), ("huerfano", 1)]

    def test_mails_that_name_each_other_never_loop(self, db, pedir, d):
        a = _mail(db, d["propio"], "la", 6, hilo="l", refs="lb")
        _mail(db, d["propio"], "lb", 7, hilo="l", refs="la")
        db.commit()
        assert sorted(self._arbol(pedir, a)) == [("la", 1), ("lb", 0)]

    def test_opening_the_tree_reads_nothing(self, db, pedir, d):
        arbol = pedir(f"mensajes/{d['c1'].id}/conversacion")
        assert [m["leido"] for m in arbol] == [True, True, False]
        assert [m["carpeta"] for m in arbol] == ["INBOX", "Sent", "Archivo"]
        db.expire_all()
        assert d["c3"].leido is False
        assert db.query(Auditoria).count() == 0


class TestSeleccion:
    def test_whole_conversations_and_which_mail_is_ours(self, pedir, d):
        r = pedir("seleccion-conversaciones", q="Asunto c3")
        assert sorted(r["ids"]) == [d["c1"].id, d["c2"].id, d["c3"].id]
        assert (r["total"], r["conversaciones"], r["ids_enviados"]) == (1, 1, [d["c2"].id])

    def test_the_limit_never_cuts_a_conversation(self, pedir, d, monkeypatch):
        monkeypatch.setattr("app.services.mail.acciones.MAX_SELECCION", 4)
        r = pedir("seleccion-conversaciones")
        assert (len(r["ids"]), r["conversaciones"], r["total"]) == (4, 2, 3)
        monkeypatch.setattr("app.services.mail.acciones.MAX_SELECCION", 2)
        r = pedir("seleccion-conversaciones")
        assert (r["ids"], r["conversaciones"], r["total"]) == ([], 0, 3)


class TestPosicion:
    @pytest.mark.parametrize("filtros", [{}, {"carpeta": "recibidos"}, {"q": "Asunto"}])
    def test_it_is_the_row_of_the_mail_in_each_list(self, db, pedir, d, filtros):
        d["sola"].fecha = None  # a mail without a date goes last
        db.commit()
        for n, m in enumerate(pedir("mensajes", **filtros)["mensajes"]):
            assert pedir("posicion", mensaje_id=m["id"], agrupar=False, **filtros) == {"offset": n}
        for n, ids in enumerate(_ids(pedir("conversaciones", **filtros))):
            for i in ids:
                assert pedir("posicion", mensaje_id=i, agrupar=True, **filtros) == {"offset": n}

    def test_a_mail_out_of_the_filter_has_none(self, pedir, d):
        for agrupar in (True, False):
            assert pedir("posicion", mensaje_id=d["c1"].id, agrupar=agrupar, q="sola") == {"offset": None}


class TestPreferencia:
    def test_off_until_the_user_turns_it_on_and_only_for_them(
        self, client, pedir, auth_headers, admin_auth_headers, rol_admin, grant_permiso
    ):
        grant_permiso(rol_admin, "mail.ver")
        assert pedir("preferencias") == {"agrupar": False}
        for valor in (True, False, True):
            r = client.put("/api/mail/preferencias", json={"agrupar": valor}, headers=auth_headers)
            assert r.status_code == 200, r.text
            assert pedir("preferencias") == {"agrupar": valor}
        r = client.get("/api/mail/preferencias", headers=admin_auth_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"agrupar": False}

    @pytest.mark.parametrize(
        "ruta", ["conversaciones", "seleccion-conversaciones", "preferencias", "mensajes/1/conversacion"]
    )
    def test_without_mail_ver_it_is_403(self, client, auth_headers, ruta):
        assert client.get(f"/api/mail/{ruta}", headers=auth_headers).status_code == 403


def test_the_plain_list_and_reader_ignore_the_conversation(db, pedir, d):
    """S5: with the switch off everything is as today, whatever the threading joined."""
    antes = (pedir("mensajes"), pedir(f"mensajes/{d['sola'].id}")["hilo"])
    d["sola"].conversacion = "<c1@x>"
    db.commit()
    assert _ids(pedir("conversaciones"))[0] == [d["c1"].id, d["c2"].id, d["sola"].id, d["c3"].id]
    despues = (pedir("mensajes"), pedir(f"mensajes/{d['sola'].id}")["hilo"])
    assert [m["id"] for m in antes[0]["mensajes"]] == [m["id"] for m in despues[0]["mensajes"]]
    assert [h["id"] for h in antes[1]] == [h["id"] for h in despues[1]] == [d["sola"].id]
