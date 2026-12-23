"""WhatsApp folders and flags (handoffs/whatsapp-carpetas-plan.md, owner L6-L8). Folders are personal and a chat sits
in at most one of each user's folders (no row = the inbox). Flags are personal (`usuario_id` set: only its owner sees
it) or global (`usuario_id` NULL: everyone sees it and where it is put). Names are unique ignoring case: per user for
folders and personal flags, across the globals for global flags."""

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, func, text

from app.core.database import Base

COLORES = ("rojo", "naranja", "amarillo", "verde", "azul", "violeta", "gris")
LARGO_NOMBRE = 40


class WhatsappCarpeta(Base):
    __tablename__ = "whatsapp_carpetas"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    nombre = Column(String(LARGO_NOMBRE), nullable=False)
    orden = Column(Integer, nullable=False, server_default="0", default=0)
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (Index("uq_whatsapp_carpetas_usuario_nombre", "usuario_id", func.lower(nombre), unique=True),)


class WhatsappChatCarpeta(Base):
    """The folder a chat is in, for one user: the primary key makes it one folder per chat per user."""

    __tablename__ = "whatsapp_chat_carpeta"

    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), primary_key=True)
    carpeta_id = Column(Integer, ForeignKey("whatsapp_carpetas.id", ondelete="CASCADE"), nullable=False, index=True)
    movido_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WhatsappEtiqueta(Base):
    __tablename__ = "whatsapp_etiquetas"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True)  # NULL = global
    nombre = Column(String(LARGO_NOMBRE), nullable=False)
    color = Column(String(10), nullable=False)
    creado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"color IN {COLORES}", name="ck_whatsapp_etiquetas_color"),
        Index(
            "uq_whatsapp_etiquetas_global_nombre",
            func.lower(nombre),
            unique=True,
            postgresql_where=text("usuario_id IS NULL"),
            sqlite_where=text("usuario_id IS NULL"),
        ),
        Index(
            "uq_whatsapp_etiquetas_personal_nombre",
            "usuario_id",
            func.lower(nombre),
            unique=True,
            postgresql_where=text("usuario_id IS NOT NULL"),
            sqlite_where=text("usuario_id IS NOT NULL"),
        ),
    )


class WhatsappChatEtiqueta(Base):
    """A flag put on a chat; a global one is seen by everyone who reads the chat, a personal one only by its owner."""

    __tablename__ = "whatsapp_chat_etiquetas"

    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), primary_key=True)
    etiqueta_id = Column(Integer, ForeignKey("whatsapp_etiquetas.id", ondelete="CASCADE"), primary_key=True, index=True)
    puesto_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    puesto_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
