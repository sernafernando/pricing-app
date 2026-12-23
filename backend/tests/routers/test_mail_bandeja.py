"""Mail E3 (handoffs/mail-imap-plan.md §2): `mail.ver` reads only the mailboxes assigned to the user or to one of
their roles: list, search, read (quoted text trimmed, audited) and attachments fetched on demand. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.secretos import cifrador_mail
from app.models.auditoria import Auditoria, TipoAccion
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailSyncEstado
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.services.mail import avisos as avisos_mail
from app.services.mail import bandeja as servicio

VER = "mail.ver"
CLAVE = "clave-inventada"


@pytest.fixture(autouse=True)
def claves(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MAIL_CREDENTIALS_KEYS", Fernet.generate_key().decode())


@pytest.fixture()
def ver(rol_ventas, grant_permiso) -> None:
    grant_permiso(rol_ventas, VER)


def _buzon(db, direccion: str) -> MailBuzon:
    b = MailBuzon(
        direccion=direccion,
        nombre=direccion.split("@")[0],
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario=direccion,
        password_cifrada=cifrador_mail().cifrar(CLAVE),
    )
    db.add(b)
    db.flush()
    return b


def _mensaje(db, buzon, uid, asunto, *, entrante=True, texto="Hola", hilo="<h1@example.org>", dia=1) -> MailMensaje:
    m = MailMensaje(
        buzon_id=buzon.id,
        carpeta="INBOX" if entrante else "Sent",
        uidvalidity=7,
        uid=uid,
        message_id=f"<m{uid}@example.org>",
        hilo_id=hilo,
        entrante=entrante,
        de="cliente@example.org" if entrante else buzon.direccion,
        de_nombre="Cliente Ejemplo",
        para=[buzon.direccion],
        cc=[],
        asunto=asunto,
        fecha=datetime(2026, 12, dia, 10, 0, tzinfo=UTC),
        texto=texto,
        html="<p>Hola</p><script>x()</script>",
    )
    db.add(m)
    db.flush()
    return m


@pytest.fixture()
def datos(db, active_user, rol_ventas):
    propio = _buzon(db, "ventas@example.com")
    por_rol = _buzon(db, "compras@example.com")
    ajeno = _buzon(db, "gerencia@example.com")
    db.add(MailBuzonAsignacion(buzon_id=propio.id, usuario_id=active_user.id))
    db.add(MailBuzonAsignacion(buzon_id=por_rol.id, rol_id=rol_ventas.id))
    m1 = _mensaje(db, propio, 1, "Consulta de stock", texto="¿Tienen stock?\n\nOn Mon, X wrote:\n> viejo", dia=1)
    m2 = _mensaje(db, propio, 2, "Re: Consulta de stock", entrante=False, dia=2)
    m3 = _mensaje(db, por_rol, 3, "Factura proveedor", hilo="<h2@example.org>", dia=3)
    secreto = _mensaje(db, ajeno, 4, "Sueldos", hilo="<h3@example.org>", dia=4)
    db.add(MailAdjunto(mensaje_id=m3.id, indice=0, nombre="factura.pdf", tipo="application/pdf", tamano=10))
    db.commit()
    return {"propio": propio, "por_rol": por_rol, "ajeno": ajeno, "m1": m1, "m2": m2, "m3": m3, "secreto": secreto}


class TestPermisos:
    def test_without_mail_ver_it_is_403(self, client, auth_headers):
        assert client.get("/api/mail/mis-buzones", headers=auth_headers).status_code == 403
        assert client.get("/api/mail/mensajes", headers=auth_headers).status_code == 403

    def test_another_mailbox_is_404_everywhere(self, client, auth_headers, ver, datos):
        ajeno, secreto = datos["ajeno"], datos["secreto"]
        assert client.get("/api/mail/mensajes", params={"buzon_id": ajeno.id}, headers=auth_headers).status_code == 404
        assert client.get(f"/api/mail/mensajes/{secreto.id}", headers=auth_headers).status_code == 404
        assert client.get(f"/api/mail/mensajes/{secreto.id}/adjuntos/0", headers=auth_headers).status_code == 404


class TestLista:
    def test_my_mailboxes_come_from_me_and_my_roles(self, client, db, auth_headers, ver, datos, active_user, rol_admin):
        db.add(UsuarioRolAdicional(usuario_id=active_user.id, rol_id=rol_admin.id))
        db.add(MailBuzonAsignacion(buzon_id=datos["ajeno"].id, rol_id=rol_admin.id))
        db.commit()
        r = client.get("/api/mail/mis-buzones", headers=auth_headers)
        assert [b["direccion"] for b in r.json()] == [
            "compras@example.com",
            "gerencia@example.com",
            "ventas@example.com",
        ]
        assert "password" not in str(r.json())

    def test_lists_newest_first_only_my_mailboxes_and_filters(self, client, auth_headers, ver, datos):
        r = client.get("/api/mail/mensajes", headers=auth_headers).json()
        assert [m["asunto"] for m in r["mensajes"]] == [
            "Factura proveedor",
            "Re: Consulta de stock",
            "Consulta de stock",
        ]
        assert r["total"] == 3
        recibidos = client.get("/api/mail/mensajes", params={"carpeta": "recibidos"}, headers=auth_headers).json()
        assert [m["asunto"] for m in recibidos["mensajes"]] == ["Factura proveedor", "Consulta de stock"]
        busqueda = client.get("/api/mail/mensajes", params={"q": "factura"}, headers=auth_headers).json()
        assert [m["asunto"] for m in busqueda["mensajes"]] == ["Factura proveedor"]
        comodin = client.get("/api/mail/mensajes", params={"q": "%"}, headers=auth_headers).json()
        assert comodin["total"] == 0  # a % is searched literally, not as a wildcard
        uno = client.get(
            "/api/mail/mensajes", params={"buzon_id": datos["propio"].id, "limit": 1, "offset": 1}, headers=auth_headers
        ).json()
        assert ([m["asunto"] for m in uno["mensajes"]], uno["total"]) == (["Consulta de stock"], 2)
        assert "html" not in r["mensajes"][0] and "texto" not in r["mensajes"][0]


class TestLeer:
    def test_reads_with_the_quoted_text_trimmed_the_thread_and_an_audit(
        self, client, db, auth_headers, ver, datos, active_user
    ):
        m1 = datos["m1"]
        r = client.get(f"/api/mail/mensajes/{m1.id}", headers=auth_headers)
        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["texto_visible"] == "¿Tienen stock?"
        assert cuerpo["html"] == "<p>Hola</p><script>x()</script>"  # raw: the frontend sanitizes it
        assert [h["asunto"] for h in cuerpo["hilo"]] == ["Consulta de stock", "Re: Consulta de stock"]
        (audit,) = db.query(Auditoria).filter(Auditoria.tipo_accion == TipoAccion.MAIL_LEIDO).all()
        assert (audit.usuario_id, audit.entidad_tipo, audit.entidad_id) == (active_user.id, "mail_mensaje", m1.id)

    def test_an_attachment_is_fetched_from_the_server_on_demand(self, client, auth_headers, ver, datos, monkeypatch):
        vistos = {}

        def bajar(host, puerto, usuario, password, carpeta, uidvalidity, uid, indice):
            vistos["pedido"] = (usuario, password, carpeta, uidvalidity, uid, indice)
            return b"%PDF-1.4"

        monkeypatch.setattr(servicio, "bajar_adjunto", bajar)
        m3 = datos["m3"]
        r = client.get(f"/api/mail/mensajes/{m3.id}/adjuntos/0", headers=auth_headers)
        assert r.status_code == 200
        assert r.content == b"%PDF-1.4"
        assert r.headers["content-type"].startswith("application/pdf")  # a known type keeps its type
        assert 'attachment; filename="factura.pdf"' in r.headers["content-disposition"]
        assert vistos["pedido"] == ("compras@example.com", CLAVE, "INBOX", 7, 3, 0)
        assert client.get(f"/api/mail/mensajes/{m3.id}/adjuntos/5", headers=auth_headers).status_code == 404

    def test_an_attachment_name_outside_latin1_still_downloads(self, client, db, auth_headers, ver, datos, monkeypatch):
        monkeypatch.setattr(servicio, "bajar_adjunto", lambda *a: b"x")
        m3 = datos["m3"]
        db.query(MailAdjunto).filter_by(mensaje_id=m3.id).one().nombre = "factura – €.pdf"
        db.commit()
        r = client.get(f"/api/mail/mensajes/{m3.id}/adjuntos/0", headers=auth_headers)
        assert r.status_code == 200
        assert "filename*=UTF-8''factura%20%E2%80%93%20%E2%82%AC.pdf" in r.headers["content-disposition"]

    @pytest.mark.parametrize(
        ("tipo", "archivo", "servido"),
        [
            ("image/png", "adjunto-2.png", "image/png"),  # an inline image with only a Content-ID
            ("message/rfc822", "adjunto-2.eml", "application/octet-stream"),  # a forwarded mail
            ("application/x-inventado", "adjunto-2", "application/octet-stream"),  # no known extension
            (None, "adjunto-2", "application/octet-stream"),
        ],
    )
    def test_an_unnamed_attachment_downloads_with_an_extension_from_its_type(
        self, client, db, auth_headers, ver, datos, monkeypatch, tipo, archivo, servido
    ):
        """mail-attachments-formatting S1: a part without a filename (inline image, forwarded mail) downloaded as
        `adjunto-1` with no extension, which the OS cannot open. Its number is the one the reader shows."""
        monkeypatch.setattr(servicio, "bajar_adjunto", lambda *a: b"\x89PNG-bytes")
        m3 = datos["m3"]
        db.add(MailAdjunto(mensaje_id=m3.id, indice=1, nombre=None, tipo=tipo, tamano=10))
        db.commit()
        r = client.get(f"/api/mail/mensajes/{m3.id}/adjuntos/1", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.content == b"\x89PNG-bytes"
        assert r.headers["content-type"].startswith(servido)
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-disposition"] == f"attachment; filename=\"{archivo}\"; filename*=UTF-8''{archivo}"
        leido = client.get(f"/api/mail/mensajes/{m3.id}", headers=auth_headers).json()
        assert leido["adjuntos"][1] == {"indice": 1, "nombre": None, "tipo": tipo, "tamano": 10}  # metadata as received


class TestLeidos:
    """Owner 15/12: he could not tell read mail from unread. A received mail starts as the server has it (\\Seen) and
    opening it in Pricing marks it read; what the user sent is always read."""

    def test_the_list_says_which_mail_is_unread_and_how_many(self, client, auth_headers, ver, datos):
        r = client.get("/api/mail/mensajes", headers=auth_headers)
        assert r.status_code == 200, r.text
        cuerpo = r.json()
        por_asunto = {m["asunto"]: m["leido"] for m in cuerpo["mensajes"]}
        assert por_asunto["Consulta de stock"] is False
        assert por_asunto["Re: Consulta de stock"] is True  # sent
        unread = sum(1 for m in cuerpo["mensajes"] if m["entrante"] and not m["leido"])
        assert cuerpo["no_leidos"] == unread > 0

    def test_opening_a_mail_marks_it_read_for_the_list(self, client, auth_headers, ver, datos):
        m1 = datos["m1"]
        assert client.get(f"/api/mail/mensajes/{m1.id}", headers=auth_headers).json()["leido"] is True
        lista = client.get("/api/mail/mensajes", headers=auth_headers).json()
        assert {m["id"]: m["leido"] for m in lista["mensajes"]}[m1.id] is True

    def test_reading_tells_who_sees_the_mailbox_once_and_only_them(
        self, client, db, auth_headers, ver, datos, active_user, admin_user, monkeypatch
    ):
        """Owner 23/12: the unread circle of the other tabs and users changes without a refresh."""
        avisos = []
        monkeypatch.setattr(
            avisos_mail,
            "sse_publish_any_process",
            lambda canal, data=None, *, usuario_id=None: avisos.append((canal, data, usuario_id)),
        )
        m1 = datos["m1"]
        db.add(MailBuzonAsignacion(buzon_id=datos["ajeno"].id, usuario_id=admin_user.id))  # another mailbox only
        db.commit()
        assert client.get(f"/api/mail/mensajes/{m1.id}", headers=auth_headers).status_code == 200
        assert avisos == [("mail:nuevo", {"hint": "leido", "ids": [m1.id]}, active_user.id)]
        assert client.get(f"/api/mail/mensajes/{m1.id}", headers=auth_headers).status_code == 200  # already read
        assert client.get(f"/api/mail/mensajes/{datos['m2'].id}", headers=auth_headers).status_code == 200  # sent
        assert len(avisos) == 1

    def test_a_failed_notice_never_breaks_the_read(self, client, db, auth_headers, ver, datos, monkeypatch):
        def falla(*a, **k):
            raise RuntimeError("caído")

        monkeypatch.setattr(servicio, "usuarios_del_buzon", falla)
        r = client.get(f"/api/mail/mensajes/{datos['m1'].id}", headers=auth_headers)
        assert r.status_code == 200, r.text
        db.refresh(datos["m1"])
        assert datos["m1"].leido is True


class TestSinLeer:
    """Owner 15/12: "mis pendientes debería traer los mails sin leer que tenés". `no_leidos=true` lists only the
    received mail not read yet, of the user's mailboxes only (the rule of the list)."""

    def test_only_my_unread_received_mail_newest_first(self, client, db, auth_headers, ver, datos):
        datos["m3"].leido = True
        db.commit()
        r = client.get("/api/mail/mensajes", params={"no_leidos": "true", "limit": 5}, headers=auth_headers)
        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert [m["id"] for m in cuerpo["mensajes"]] == [datos["m1"].id]  # not the sent m2, not the read m3
        assert cuerpo["total"] == cuerpo["no_leidos"] == 1
        # The unread mail of a mailbox that is not mine is neither listed nor counted.
        assert datos["secreto"].id not in [m["id"] for m in cuerpo["mensajes"]]

    def test_without_the_filter_the_list_is_as_before(self, client, auth_headers, ver, datos):
        r = client.get("/api/mail/mensajes", headers=auth_headers)
        assert {m["id"] for m in r.json()["mensajes"]} == {datos["m1"].id, datos["m2"].id, datos["m3"].id}


class TestCarpetas:
    """mail-todas-las-carpetas S2: the folder tree of my mailboxes, with each folder's unread count."""

    def _carpetas(self, db, datos):
        propio, ajeno = datos["propio"], datos["ajeno"]
        estados = [
            (propio, "INBOX", []),
            (propio, "Sent", ["\\Sent"]),
            (propio, "INBOX.spam", ["\\Junk"]),
            (propio, "INBOX.Trash", ["\\Trash"]),
            (ajeno, "INBOX.spam", []),
        ]
        for buzon, nombre, atributos in estados:
            db.add(MailSyncEstado(buzon_id=buzon.id, carpeta=nombre, delimitador=".", atributos=atributos))
        db.add(MailSyncEstado(buzon_id=propio.id, carpeta="INBOX.Viejo", delimitador=".", en_servidor=False))
        tirado = _mensaje(db, propio, 30, "En la papelera", hilo="<p30@example.org>")
        tirado.carpeta = "INBOX.Trash"  # unread, but the Trash mirrors no read state: it counts none
        for uid, leido in ((10, False), (11, False), (12, True)):
            m = _mensaje(db, propio, uid, f"Oferta {uid}", hilo=f"<s{uid}@example.org>")
            m.carpeta, m.leido = "INBOX.spam", leido
        db.commit()

    def test_the_folders_of_my_mailboxes_with_their_unread_counts(self, client, db, auth_headers, ver, datos):
        self._carpetas(db, datos)
        r = client.get("/api/mail/carpetas", headers=auth_headers)
        assert r.status_code == 200, r.text
        propio = datos["propio"].id
        assert r.json() == [
            {
                "buzon_id": propio,
                "nombre": "INBOX",
                "delimitador": ".",
                "papelera": False,
                "enviados": False,
                "no_leidos": 1,
            },
            {
                "buzon_id": propio,
                "nombre": "Sent",
                "delimitador": ".",
                "papelera": False,
                "enviados": True,
                "no_leidos": 0,
            },
            {
                "buzon_id": propio,
                "nombre": "INBOX.spam",
                "delimitador": ".",
                "papelera": False,
                "enviados": False,
                "no_leidos": 2,
            },
            {
                "buzon_id": propio,
                "nombre": "INBOX.Trash",
                "delimitador": ".",
                "papelera": True,
                "enviados": False,
                "no_leidos": 0,
            },
        ]  # never a folder gone from the server, nor one of a mailbox not mine

    def test_without_mail_ver_it_is_403(self, client, auth_headers):
        assert client.get("/api/mail/carpetas", headers=auth_headers).status_code == 403

    def test_the_list_shows_one_server_folder_and_says_each_mails_folder(self, client, db, auth_headers, ver, datos):
        self._carpetas(db, datos)
        params = {"buzon_id": datos["propio"].id, "carpeta_servidor": "INBOX.spam"}
        r = client.get("/api/mail/mensajes", params=params, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert sorted(m["asunto"] for m in r.json()["mensajes"]) == ["Oferta 10", "Oferta 11", "Oferta 12"]
        assert {m["carpeta"] for m in r.json()["mensajes"]} == {"INBOX.spam"}
        sin_leer = client.get("/api/mail/mensajes", params={**params, "no_leidos": True}, headers=auth_headers)
        assert sorted(m["asunto"] for m in sin_leer.json()["mensajes"]) == ["Oferta 10", "Oferta 11"]  # GGA
        r = client.get("/api/mail/seleccion", params=params, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["total"] == 3

    def test_trash_and_spam_show_only_in_their_own_folder(self, client, db, auth_headers, ver, datos):
        """GGA: deleted or spam mail must not come back in Todos, Sin vincular or a customer's ficha."""
        self._carpetas(db, datos)
        tirado = _mensaje(db, datos["propio"], 20, "Borrado", hilo="<t20@example.org>")
        tirado.carpeta, tirado.cliente_cust_id = "INBOX.Trash", 5
        db.query(MailMensaje).filter_by(carpeta="INBOX.spam").update({MailMensaje.cliente_cust_id: 5})
        db.commit()
        todos = client.get("/api/mail/mensajes", headers=auth_headers).json()["mensajes"]
        assert not {m["carpeta"] for m in todos} & {"INBOX.Trash", "INBOX.spam"}
        ficha = client.get("/api/mail/mensajes", params={"cliente_cust_id": 5}, headers=auth_headers).json()
        assert ficha["mensajes"] == []
        params = {"buzon_id": datos["propio"].id, "carpeta_servidor": "INBOX.Trash"}
        papelera = client.get("/api/mail/mensajes", params=params, headers=auth_headers).json()["mensajes"]
        assert sorted(m["asunto"] for m in papelera) == ["Borrado", "En la papelera"]
