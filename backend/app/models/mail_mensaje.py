"""The mail Pricing read from each mailbox (handoffs/mail-imap-plan.md §3), filled by the `mail.sync` worker job.

One `mail_mensajes` row per message of every folder of the mailbox (LIST), keyed by the server's (folder, UIDVALIDITY, UID); a
message already stored under its Message-ID is never stored twice in the same folder. Attachments keep only their
metadata: the bytes stay on the server and are fetched on demand. `mail_sync_estado` is each folder's progress (the
newest UID read and, for the night backfill, the oldest one) and what LIST says of it: its hierarchy delimiter, its
flags (\\Trash, \\Junk, \\Sent...) and whether the server still has it.

`cliente_cust_id` / `proveedor_id` / `vinculo_por` are filled by the linking stage (E4).
"""

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func, text

from app.core.database import Base


class MailSyncEstado(Base):
    __tablename__ = "mail_sync_estado"

    id = Column(Integer, primary_key=True)
    buzon_id = Column(Integer, ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False)
    carpeta = Column(String(255), nullable=False)
    uidvalidity = Column(BigInteger, nullable=True)
    ultimo_uid = Column(BigInteger, nullable=True)  # newest UID stored
    backfill_hasta_uid = Column(BigInteger, nullable=True)  # oldest UID stored: the backfill reads below it
    backfill_terminado = Column(Boolean, nullable=False, default=False, server_default="false")
    ultimo_sync = Column(DateTime(timezone=True), nullable=True)
    ultimo_error = Column(String(500), nullable=True)
    delimitador = Column(String(8), nullable=True)  # LIST's hierarchy delimiter: the folder tree
    atributos = Column(JSON, nullable=True)  # LIST's flags of the folder
    en_servidor = Column(Boolean, nullable=False, default=True, server_default="true")  # gone from LIST: hidden

    __table_args__ = (UniqueConstraint("buzon_id", "carpeta", name="uq_mail_sync_estado_carpeta"),)


class MailMensaje(Base):
    __tablename__ = "mail_mensajes"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    buzon_id = Column(Integer, ForeignKey("mail_buzones.id", ondelete="CASCADE"), nullable=False)
    carpeta = Column(String(255), nullable=False)
    uidvalidity = Column(BigInteger, nullable=False)
    uid = Column(BigInteger, nullable=False)
    message_id = Column(String(255), nullable=True)
    in_reply_to = Column(String(255), nullable=True)
    referencias = Column(Text, nullable=True)
    # The thread: the first Message-ID of References, else In-Reply-To, else its own Message-ID.
    hilo_id = Column(String(255), nullable=True, index=True)
    # The conversation of the grouped list, only when it differs from `hilo_id`: a mail of the mailbox whose ids chain
    # joins two threads (`conversaciones.enlazar`). `hilo_id` stays: the CRM joins threads across mailboxes by it.
    conversacion = Column(String(255), nullable=True)
    entrante = Column(Boolean, nullable=False)  # the Sent folder = sent, every other folder = received
    de = Column(String(320), nullable=True, index=True)  # lower-cased address
    de_nombre = Column(String(255), nullable=True)
    para = Column(JSON, nullable=False, default=list)  # lower-cased addresses
    cc = Column(JSON, nullable=False, default=list)
    # Sent mail only: its hidden recipients (CCO), out of the Bcc header only the Sent copy carries. None: none known.
    bcc = Column(JSON, nullable=True)
    # The other party: the sender of a received mail, the first recipient of a sent one. What links it (E4).
    contraparte = Column(String(320), nullable=True, index=True)
    asunto = Column(String(998), nullable=True)
    fecha = Column(DateTime(timezone=True), nullable=True)
    texto = Column(Text, nullable=True)
    html = Column(Text, nullable=True)  # raw: sanitized by the frontend (DOMPurify) before it is shown
    tiene_adjuntos = Column(Boolean, nullable=False, default=False)
    # Read: the server's \Seen, both ways. Opened in Pricing it is read at once and `leido_pendiente` until the next
    # `mail.sync` pass flags it \Seen on the server (a failed write stays pending and is retried). Sent mail is read.
    leido = Column(Boolean, nullable=False, default=False, server_default="false")
    leido_pendiente = Column(Boolean, nullable=False, default=False, server_default="false")
    cliente_cust_id = Column(Integer, nullable=True, index=True)
    proveedor_id = Column(Integer, ForeignKey("proveedores.id", ondelete="SET NULL"), nullable=True, index=True)
    vinculo_por = Column(String(16), nullable=True)  # direccion | dominio | manual
    # A mail moved in Pricing waits in its destination under `sync.UIDVALIDITY_MOVIENDO` until it has its new UID: the
    # server's COPYUID, else the destination's sync takes it over by Message-ID, or without one by this hash of From,
    # To, Cc, Date, Subject and size. `movido_desde` = where it was ({carpeta, uidvalidity, uid, at}) while it waits:
    # if the server never moved it, the sync sends it back.
    huella = Column(String(64), nullable=True)
    movido_desde = Column(JSON, nullable=True)
    movido_at = Column(DateTime(timezone=True), nullable=True)  # the moving request's claim, refreshed per server call
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("buzon_id", "carpeta", "uidvalidity", "uid", name="uq_mail_mensajes_uid"),
        Index("ix_mail_mensajes_buzon_fecha", "buzon_id", "fecha"),
        Index("ix_mail_mensajes_buzon_message_id", "buzon_id", "carpeta", "message_id"),
        Index("ix_mail_mensajes_buzon_huella", "buzon_id", "carpeta", "huella"),
        Index("ix_mail_mensajes_no_leidos", "buzon_id", postgresql_where=text("entrante AND NOT leido")),
    )


class MailAdjunto(Base):
    __tablename__ = "mail_adjuntos"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    mensaje_id = Column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("mail_mensajes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    indice = Column(Integer, nullable=False)  # its position among the message's attachments
    nombre = Column(String(255), nullable=True)
    tipo = Column(String(255), nullable=True)
    tamano = Column(Integer, nullable=True)


class MailPreferencia(Base):
    """What a user chose for their own Mail screen. No row: the defaults."""

    __tablename__ = "mail_preferencias"

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    agrupar = Column(Boolean, nullable=False, default=False, server_default="false")  # "Agrupar por conversación"
