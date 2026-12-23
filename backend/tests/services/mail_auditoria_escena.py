"""The audit rows of two mailboxes, one per mail action each, and a product row. Shared by the SQLite and the Postgres
tests of who sees them. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime

from app.models.auditoria import ENTIDAD_MAIL_BUZON, ENTIDAD_POR_TIPO, Auditoria, TipoAccion, de_entidad
from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailMensaje

CONFIGURACION = (TipoAccion.MAIL_BUZON_CREADO, TipoAccion.MAIL_BUZON_EDITADO, TipoAccion.MAIL_BUZON_ASIGNADO)
CONTENIDO = (TipoAccion.MAIL_ENVIADO, TipoAccion.MAIL_LEIDO, TipoAccion.MAIL_VINCULADO, TipoAccion.MAIL_CIERRE)


def armar(db, autor_id: int) -> dict[str, int]:
    """Row id by name: `<mio|ajeno>_<ACTION>` and `producto`. Every row is written by `autor_id`."""
    filas = {
        "producto": Auditoria(
            usuario_id=autor_id, tipo_accion=TipoAccion.MODIFICAR_PRECIO_CLASICA, item_id=1, valores_nuevos={"p": 1}
        )
    }
    for n, nombre in enumerate(("mio", "ajeno"), start=1):
        direccion = f"{nombre}@example.com"
        buzon = MailBuzon(
            direccion=direccion,
            nombre=nombre,
            imap_host="imap.example.com",
            imap_puerto=993,
            smtp_host="smtp.example.com",
            smtp_puerto=465,
            usuario=direccion,
            password_cifrada=b"x",
        )
        db.add(buzon)
        db.flush()
        mail = MailMensaje(
            buzon_id=buzon.id,
            carpeta="INBOX",
            uidvalidity=1,
            uid=n,
            message_id=f"<{nombre}@example.org>",
            hilo_id=f"<{nombre}@example.org>",
            de="cliente@example.org",
            para=[direccion],
            cc=[],
            asunto="Consulta",
            fecha=datetime(2026, 12, 1, tzinfo=UTC),
            entrante=True,
        )
        db.add(mail)
        db.flush()
        for tipo in (*CONFIGURACION, *CONTENIDO):
            del_buzon = ENTIDAD_POR_TIPO[tipo] == ENTIDAD_MAIL_BUZON
            valores = {"para": ["cliente@example.org"], "asunto": "Secreto"}
            if tipo == TipoAccion.MAIL_LEIDO:
                valores = {"buzon_id": buzon.id}
            filas[f"{nombre}_{tipo.name}"] = Auditoria(
                usuario_id=autor_id,
                tipo_accion=tipo,
                valores_nuevos=valores,
                **de_entidad(tipo, buzon.id if del_buzon else mail.id),
            )
    db.add_all(filas.values())
    db.commit()
    return {nombre: fila.id for nombre, fila in filas.items()}
