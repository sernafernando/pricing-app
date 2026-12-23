"""Mail of three mailboxes (two read by the user, one not), customers, suppliers and users to suggest from. Shared by
the SQLite and the Postgres tests. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models.cliente_contacto import ClienteContacto
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailMensaje, MailSyncEstado
from app.models.proveedor import Proveedor
from app.models.proveedor_contacto import ProveedorContacto
from app.models.tb_customer import TBCustomer
from app.models.usuario import AuthProvider, RolUsuario, Usuario
from app.services.mail import sugerencias


def buzon(db, nombre: str, usuario_id: int | None) -> MailBuzon:
    b = MailBuzon(
        direccion=f"{nombre}@example.com",
        nombre=nombre,
        imap_host="imap.example.com",
        imap_puerto=993,
        smtp_host="smtp.example.com",
        smtp_puerto=465,
        usuario=f"{nombre}@example.com",
        password_cifrada=b"x",
    )
    db.add(b)
    db.flush()
    if usuario_id:
        db.add(MailBuzonAsignacion(buzon_id=b.id, usuario_id=usuario_id))
    return b


_uid = iter(range(1, 10_000))


def mail(db, b: MailBuzon, otro: str, *, dias: int = 1, entrante: bool = True, **campos) -> None:
    datos = {
        "carpeta": "INBOX" if entrante else "INBOX.Sent",
        "de": otro if entrante else b.direccion,
        "para": [b.direccion] if entrante else [otro],
        "cc": [],
        "contraparte": otro,
        "fecha": datetime.now(UTC) - timedelta(days=dias),
        **campos,
    }
    db.add(MailMensaje(buzon_id=b.id, uidvalidity=1, uid=next(_uid), entrante=entrante, **datos))


def armar(db, usuario_id: int) -> None:
    sugerencias._leidas.clear()  # kept by mailbox id, which every test repeats
    ventas, compras = buzon(db, "ventas", usuario_id), buzon(db, "compras", usuario_id)
    ajeno = buzon(db, "gerencia", None)
    # Used a lot long ago, used twice this week, used once this week.
    for _ in range(3):
        mail(db, ventas, "viejo@lopez.example.org", dias=900, de_nombre="Pedro López")
    mail(db, ventas, "laura@lopez.example.org", dias=2, de_nombre="Laura Gómez")
    mail(db, compras, "laura@lopez.example.org", dias=3, entrante=False)
    mail(db, ventas, "una@lopez.example.org", dias=2, de_nombre="Una Vez")
    # Every recipient of a mail, the hidden ones of a sent one too.
    mail(
        db,
        ventas,
        "directo@varios.example.org",
        entrante=False,
        para=["directo@varios.example.org", "segundo@varios.example.org"],
        cc=["copia@varios.example.org"],
        bcc=["oculta@varios.example.org"],
    )
    mail(db, ajeno, "secreto@lopez.example.org", de_nombre="Secreto López")
    # Never suggested: automatic senders, broken addresses, and whoever only wrote to Spam.
    for direccion in (
        "no-reply@avisos.example.org",
        "noreply@avisos.example.org",
        "ventas-no_responder@avisos.example.org",
        "donotreply@avisos.example.org",
        "mailer-daemon@avisos.example.org",
        "avisos.example.org",
    ):
        mail(db, ventas, direccion, de_nombre="Avisos")
    mail(db, ventas, "premio@avisos.example.org", carpeta="INBOX.spam")
    db.add(MailSyncEstado(buzon_id=ventas.id, carpeta="INBOX.spam", delimitador=".", atributos=["\\Junk"]))

    db.add(TBCustomer(comp_id=1, cust_id=100, cust_name="LÓPEZ HERMANOS SA", cust_email=" Laura@Lopez.example.org "))
    db.add(TBCustomer(comp_id=1, cust_id=101, cust_name="Núñez Computación", cust_email="info@nunez.example.org"))
    db.add(TBCustomer(comp_id=1, cust_id=102, cust_name="Sin Mail López"))
    db.add(TBCustomer(comp_id=2, cust_id=103, cust_name="Otra Empresa López", cust_email="otra@empresa.example.org"))
    for valor, borrado in (("pagos@nunez.example.org", None), ("borrado@nunez.example.org", datetime.now(UTC))):
        db.add(
            ClienteContacto(
                cust_id=101, tipo="email", valor=valor, valor_normalizado=valor, fuente="manual", borrado_at=borrado
            )
        )
    activo = Proveedor(nombre="Mayorista Sur", origen="manual", activo=True, email="ventas@sur.example.org")
    baja = Proveedor(nombre="Mayorista Norte", origen="manual", activo=False, email="ventas@norte.example.org")
    db.add_all([activo, baja])
    db.flush()
    db.add(ProveedorContacto(proveedor_id=activo.id, nombre="Marta Ríos", email="marta@sur.example.org"))
    for n, (nombre, sigue) in enumerate((("Sofía Depósito", True), ("Sofía Exempleada", False))):
        db.add(
            Usuario(
                username=f"sofia{n}",
                email=f"sofia{n}@example.com",
                nombre=nombre,
                password_hash="x",
                rol=RolUsuario.VENTAS,
                auth_provider=AuthProvider.LOCAL,
                activo=sigue,
            )
        )
    db.commit()
