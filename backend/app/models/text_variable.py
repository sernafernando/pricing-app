"""The users' own variables (owner 30/12: "variables custom también, creadas por el user"): a name and a fixed text,
used as `{name}` when writing. Also the values changed while writing: for a WhatsApp chat, and each user's own name.
Not tied to WhatsApp: Mail uses the same variables. Rules: `app.services.text_variables`."""

from sqlalchemy import Column, DateTime, ForeignKey, BigInteger, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.sql import func

from app.core.database import Base
from app.models.shared_text import one_recipient_args


class TextVariable(Base):
    __tablename__ = "text_variables"

    id = Column(Integer, primary_key=True)
    name = Column(String(50), nullable=False)
    name_key = Column(String(200), nullable=False)  # `text_variables.key_of`: once per person
    value = Column(Text, nullable=False)
    created_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("created_by", "name_key", name="uq_text_variables_name"),)

    def __repr__(self) -> str:
        return f"<TextVariable(id={self.id}, name={self.name!r}, created_by={self.created_by})>"


class TextVariableAssignment(Base):
    __tablename__ = "text_variable_assignments"

    id = Column(Integer, primary_key=True)
    variable_id = Column(Integer, ForeignKey("text_variables.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True, index=True)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=True, index=True)

    __table_args__ = one_recipient_args(__tablename__, "variable_id")


class TextVariableChatValue(Base):
    """The value a variable has in one WhatsApp chat, for whoever replies there. Without `variable_id`: `{nombre}`."""

    __tablename__ = "text_variable_chat_values"

    id = Column(Integer, primary_key=True)
    chat_id = Column(BigInteger, ForeignKey("whatsapp_chats.id", ondelete="CASCADE"), nullable=False)
    variable_id = Column(Integer, ForeignKey("text_variables.id", ondelete="CASCADE"), nullable=True, index=True)
    value = Column(Text, nullable=False)
    changed_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    changed_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index(
            "uq_text_variable_chat_values_variable",
            "chat_id",
            "variable_id",
            unique=True,
            postgresql_where=text("variable_id IS NOT NULL"),
            sqlite_where=text("variable_id IS NOT NULL"),
        ),
        Index(
            "uq_text_variable_chat_values_name",
            "chat_id",
            unique=True,
            postgresql_where=text("variable_id IS NULL"),
            sqlite_where=text("variable_id IS NULL"),
        ),
    )


class TextVariableMailValue(Base):
    """The value a variable has in the mails to one address, for whoever writes there. Without `variable_id`: `{nombre}`."""

    __tablename__ = "text_variable_mail_values"

    id = Column(Integer, primary_key=True)
    address = Column(String(320), nullable=False)  # lower case
    variable_id = Column(Integer, ForeignKey("text_variables.id", ondelete="CASCADE"), nullable=True, index=True)
    value = Column(Text, nullable=False)
    changed_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    changed_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index(
            "uq_text_variable_mail_values_variable",
            "address",
            "variable_id",
            unique=True,
            postgresql_where=text("variable_id IS NOT NULL"),
            sqlite_where=text("variable_id IS NOT NULL"),
        ),
        Index(
            "uq_text_variable_mail_values_name",
            "address",
            unique=True,
            postgresql_where=text("variable_id IS NULL"),
            sqlite_where=text("variable_id IS NULL"),
        ),
    )


class TextUserName(Base):
    """What `{mi_nombre}` puts for a user who changed it."""

    __tablename__ = "text_user_names"

    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    value = Column(Text, nullable=False)
