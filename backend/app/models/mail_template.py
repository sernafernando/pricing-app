"""Mail templates (owner 17/12): a subject and a plain text with `{placeholders}`, as the RRHH sanctions' texts.

Private to who created it until it has assignments: then the users and roles in `mail_template_assignments` (one of
the two per row) use it too. Who may see and change what: `app.services.shared_texts`.
"""

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.sql import func

from app.core.database import Base


class MailTemplate(Base):
    __tablename__ = "mail_templates"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    subject = Column(String(500), nullable=False, server_default="")
    body = Column(Text, nullable=False)
    created_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    def __repr__(self) -> str:
        return f"<MailTemplate(id={self.id}, name={self.name!r}, created_by={self.created_by})>"


class MailTemplateAssignment(Base):
    __tablename__ = "mail_template_assignments"

    id = Column(Integer, primary_key=True)
    template_id = Column(Integer, ForeignKey("mail_templates.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=True, index=True)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=True, index=True)

    __table_args__ = (
        CheckConstraint("(user_id IS NULL) <> (role_id IS NULL)", name="ck_mail_template_assignments_one"),
        Index(
            "uq_mail_template_assignments_user",
            "template_id",
            "user_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
            sqlite_where=text("user_id IS NOT NULL"),
        ),
        Index(
            "uq_mail_template_assignments_role",
            "template_id",
            "role_id",
            unique=True,
            postgresql_where=text("role_id IS NOT NULL"),
            sqlite_where=text("role_id IS NOT NULL"),
        ),
    )


class MailTemplateVariable(Base):
    """What the owner of a private variable answered: whether who receives their shared template gets its value. No row:
    not asked yet, and they don't."""

    __tablename__ = "mail_template_variables"

    template_id = Column(Integer, ForeignKey("mail_templates.id", ondelete="CASCADE"), primary_key=True)
    variable_id = Column(Integer, ForeignKey("text_variables.id", ondelete="CASCADE"), primary_key=True, index=True)
    shared = Column(Boolean, nullable=False)
    answered_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
