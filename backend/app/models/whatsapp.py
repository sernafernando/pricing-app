"""WhatsApp messages read from WAHA (handoffs/waha-etapa1-diseno.md, section a). Read-only toward WhatsApp."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base


class WhatsappPhone(Base):
    """One WAHA session = one phone. `sm_id` NULL = a shared phone (e.g. Ventas_General)."""

    __tablename__ = "whatsapp_phones"

    id = Column(Integer, primary_key=True)
    session = Column(String(100), nullable=False, unique=True)
    label = Column(String(100), nullable=False)
    sm_id = Column(Integer, nullable=True)
    # The line's owner (whatsapp-familiar-plan §1): the only user who sees its familiar chats. NULL = no owner.
    owner_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    # Who last set the owner: an owner who appointed himself cannot adopt the marks he inherited. Written and read by
    # the line endpoints (whatsapp-familiar-plan F3, PR after this one); kept in this table's own migration so the
    # chain gets no second familiar migration.
    owner_asignado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    active = Column(Boolean, nullable=False, server_default="true")
    reconciled_until = Column(DateTime(timezone=True), nullable=True)
    # An unfinished reconcile pass: where it stopped and the newest message it had seen (NULL = none running).
    pass_offset = Column(Integer, nullable=True)
    pass_newest = Column(DateTime(timezone=True), nullable=True)
    last_reconciled_at = Column(DateTime(timezone=True), nullable=True)
    webhook_last_at = Column(DateTime(timezone=True), nullable=True)
    # The line's own number (549…), the only phone whose chats are stored (`whatsapp.numero`). NULL = not known yet.
    numero = Column(String(20), nullable=True)
    # Who is linking the line's phone, since when, and when the last QR was shown and to whom
    # (`whatsapp.vinculacion`).
    vinculando_usuario_id = Column(
        Integer, ForeignKey("usuarios.id", name="fk_whatsapp_phones_vinculando_usuario", ondelete="SET NULL")
    )
    vinculando_desde = Column(DateTime(timezone=True), nullable=True)
    vinculando_qr_at = Column(DateTime(timezone=True), nullable=True)
    vinculando_qr_usuario_id = Column(
        Integer, ForeignKey("usuarios.id", name="fk_whatsapp_phones_vinculando_qr_usuario", ondelete="SET NULL")
    )
    status = Column(String(30), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WhatsappChat(Base):
    """A conversation on one phone, keyed by the other side's phone (via WAHA's LID map) or by the group."""

    __tablename__ = "whatsapp_chats"

    id = Column(BigInteger, primary_key=True)
    phone_id = Column(Integer, ForeignKey("whatsapp_phones.id"), nullable=False)
    chat_key = Column(String(100), nullable=False)
    jid = Column(String(100), nullable=False)
    peer_phone = Column(String(20), nullable=True)
    contact_name = Column(String(255), nullable=True)  # WhatsApp contact name (saved or profile), for staff search
    is_group = Column(Boolean, nullable=False)
    last_message_at = Column(DateTime(timezone=True), nullable=True)
    last_inbound_at = Column(DateTime(timezone=True), nullable=True)
    last_outbound_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # The GBP customer (company 1) it is linked to, how and by whom (PR3, owner L13).
    cust_id = Column(Integer, nullable=True, index=True)
    link_source = Column(String(10), nullable=True)  # phone | cuit | dni | manual
    linked_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    linked_at = Column(DateTime(timezone=True), nullable=True)
    # pendiente | vinculado | prospecto | no_cliente; `interno` is derived from WhatsappNumeroInterno (owner L15, L18).
    link_status = Column(String(16), nullable=False, server_default="pendiente", index=True)
    link_status_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    link_status_at = Column(DateTime(timezone=True), nullable=True)
    link_status_note = Column(String(200), nullable=True)

    __table_args__ = (
        UniqueConstraint("phone_id", "chat_key", name="uq_whatsapp_chats_phone_key"),
        Index("ix_whatsapp_chats_peer_phone", "peer_phone"),
        CheckConstraint(
            "link_status IN ('pendiente', 'vinculado', 'prospecto', 'no_cliente')", name="ck_whatsapp_chats_link_status"
        ),
        CheckConstraint(
            "link_source IS NULL OR link_source IN ('phone', 'cuit', 'dni', 'manual')",
            name="ck_whatsapp_chats_link_source",
        ),
        CheckConstraint(
            "(link_status = 'vinculado') = (cust_id IS NOT NULL)", name="ck_whatsapp_chats_vinculado_cliente"
        ),
    )


class WhatsappMessage(Base):
    """One message, stored once per WAHA id. Media: metadata only, the file is fetched on demand."""

    __tablename__ = "whatsapp_messages"

    id = Column(BigInteger, primary_key=True)
    waha_id = Column(String(255), nullable=False, unique=True)
    phone_id = Column(Integer, ForeignKey("whatsapp_phones.id"), nullable=False)
    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id"), nullable=False)
    from_me = Column(Boolean, nullable=False)
    sender_jid = Column(String(100), nullable=True)
    ts = Column(DateTime(timezone=True), nullable=False)
    kind = Column(String(50), nullable=True)
    body = Column(Text, nullable=True)
    reply_to_waha_id = Column(String(255), nullable=True)
    # The quoted text WhatsApp sends with a reply (`replyTo.body`): shown when the quoted message is not stored.
    reply_to_body = Column(Text, nullable=True)
    ack = Column(SmallInteger, nullable=True)
    # When the customer's phone received and read it (ours only; WAHA's `message.ack`, the first time each). NULL =
    # not yet, or not known: an older message, or a tick only the poll saw (it brings no time).
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    has_media = Column(Boolean, nullable=False, server_default="false")
    media_mimetype = Column(String(100), nullable=True)
    media_size = Column(BigInteger, nullable=True)
    edited_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    edit_history = Column(JSONB, nullable=True)
    # A contact card: `[{"nombre", "telefonos"}]` (services/whatsapp/tarjetas.py); NULL for any other message.
    contactos = Column(JSONB(none_as_null=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("ix_whatsapp_messages_chat_ts", "chat_id", "ts"),
        Index("ix_whatsapp_messages_phone_ts", "phone_id", "ts"),
        Index("ix_whatsapp_messages_chat_id_id", "chat_id", "id"),  # the unread count (services/whatsapp/unread.py)
    )


class WhatsappNumeroInterno(Base):
    """A phone of our own staff or areas (owner L18/L19): its chats are `interno`, never linked to a customer nor
    counted in customer metrics. Edited from Pricing (`whatsapp.config`); seeded from a local file, never from git."""

    __tablename__ = "whatsapp_numeros_internos"

    id = Column(Integer, primary_key=True)
    # WhatsApp's full digits (549 + area code + number): a chat is internal when its peer_phone is exactly this.
    phone = Column(String(20), nullable=False, unique=True)
    label = Column(String(100), nullable=False)
    active = Column(Boolean, nullable=False, default=True, server_default=true())
    created_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WhatsappAccesoCliente(Base):
    """A loan, to cover a colleague: between `desde` and `hasta` (None = until revoked), `usuario_id` reads on line
    `phone_id`, a seller's own, the chats linked to customer `cust_id`, or the whole line when it is NULL (owner 30/12).
    `puede_responder`: they answer too, from that line or by `responder_phone_id`; the rows from before are read-only.
    Lent by the line's owner, `whatsapp.prestar` or `whatsapp.config`; lending and taking away are audited."""

    __tablename__ = "whatsapp_accesos_cliente"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    cust_id = Column(Integer, nullable=True)
    phone_id = Column(Integer, ForeignKey("whatsapp_phones.id", ondelete="CASCADE"), nullable=False)
    puede_responder = Column(Boolean, nullable=False, default=False, server_default=false())
    # The line the answers leave by, when it is not the lent one; checked again on every send.
    responder_phone_id = Column(Integer, ForeignKey("whatsapp_phones.id"), nullable=True)
    motivo = Column(String(200), nullable=True)
    otorgado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    desde = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    hasta = Column(DateTime(timezone=True), nullable=True)
    revocado_at = Column(DateTime(timezone=True), nullable=True)
    revocado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        # One live grant per user, customer and line; revoked ones stay as history.
        Index(
            "uq_whatsapp_accesos_cliente_vigente",
            "usuario_id",
            "cust_id",
            "phone_id",
            unique=True,
            postgresql_where=text("revocado_at IS NULL"),
            sqlite_where=text("revocado_at IS NULL"),
        ),
        Index(  # the same for a whole line: NULL customers never collide in the index above
            "uq_whatsapp_accesos_linea_vigente",
            "usuario_id",
            "phone_id",
            unique=True,
            postgresql_where=text("cust_id IS NULL AND revocado_at IS NULL"),
            sqlite_where=text("cust_id IS NULL AND revocado_at IS NULL"),
        ),
        Index("ix_whatsapp_accesos_cliente_cust_phone", "cust_id", "phone_id"),
    )


class WhatsappEnvio(Base):
    """One send from the inbox (W1), keyed by the browser's `client_id`: a retry with the same id returns the first
    result and never sends twice. `estado`: pendiente (WAHA called), enviado, error (WAHA refused: a retry may send
    again) or incierto (no answer, it may have gone out: never resent by itself).
    `waha_id` is the sent message's id: the 5-minute reconcile dedups the stored message on it."""

    __tablename__ = "whatsapp_envios"

    id = Column(BigInteger, primary_key=True)
    client_id = Column(String(64), nullable=False, unique=True)
    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id"), nullable=False, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    texto = Column(Text, nullable=False)
    estado = Column(String(10), nullable=False)
    waha_id = Column(String(255), nullable=True, index=True)
    mensaje_id = Column(BigInteger, ForeignKey("whatsapp_messages.id", ondelete="SET NULL"), nullable=True, index=True)
    error = Column(String(200), nullable=True)
    # The quoted message (`cita_id`), as WAHA's `reply_to`: a replay must quote the same one.
    reply_to_waha_id = Column(String(255), nullable=True)
    # Another seller's customer on the shared line: who confirmed writing anyway (owner L3).
    cliente_ajeno_confirmado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    # A file send (attach or forward of media): its SHA-256, type and name; a replay must carry the same file.
    media_sha256 = Column(String(64), nullable=True)
    media_mimetype = Column(String(100), nullable=True)
    media_nombre = Column(String(255), nullable=True)
    # A forward: the message re-sent.
    reenvio_de_mensaje_id = Column(
        BigInteger, ForeignKey("whatsapp_messages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The line it left by when it was not `chat_id`'s own (a lent chat answered by another line): the message is stored
    # in that line's chat with the same number, and the lent chat shows it too.
    via_phone_id = Column(Integer, ForeignKey("whatsapp_phones.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("estado IN ('pendiente', 'enviado', 'error', 'incierto')", name="ck_whatsapp_envios_estado"),
        Index(
            "ix_whatsapp_envios_via",
            "chat_id",
            postgresql_where=text("via_phone_id IS NOT NULL"),
            sqlite_where=text("via_phone_id IS NOT NULL"),
        ),
    )


class WhatsappFamiliar(Base):
    """A familiar number on one line (owner L10, L12): its chat there is seen only by the line's owner, nowhere else.
    Keyed by (line, number), not by chat, so numbers can be loaded before the line ingests anything. `numero` is
    stored exactly like `whatsapp_chats.peer_phone`. Ingest is unchanged: only reads are filtered."""

    __tablename__ = "whatsapp_familiares"

    id = Column(Integer, primary_key=True)
    phone_id = Column(Integer, ForeignKey("whatsapp_phones.id", ondelete="CASCADE"), nullable=False)
    numero = Column(String(20), nullable=False)
    # The line owner this mark is bound to: only he, while he owns the line, sees its chat. NULL or another user =
    # inherited, hidden from everyone (the current owner included) until he adopts or releases it.
    duenio_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (UniqueConstraint("phone_id", "numero", name="uq_whatsapp_familiares_phone_numero"),)


class WhatsappDerivacion(Base):
    """A chat handed off to a seller's own WhatsApp (W4, owner L1: "si aprieta un botón le avise al cliente y le hable
    con su whatsapp"): written only once the hand-off text was sent (`envio_id`, one per send). The latest one per
    chat makes it that seller's ("Míos")."""

    __tablename__ = "whatsapp_derivaciones"

    id = Column(BigInteger, primary_key=True)
    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id"), nullable=False, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    empleado_id = Column(Integer, ForeignKey("rrhh_empleados.id", ondelete="SET NULL"), nullable=True)
    numero_destino = Column(String(20), nullable=False)
    # The seller's number as a WhatsApp line of ours (W6, option a); NULL = a hand-off only.
    phone_destino_id = Column(Integer, ForeignKey("whatsapp_phones.id"), nullable=True)
    envio_id = Column(BigInteger, ForeignKey("whatsapp_envios.id"), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
