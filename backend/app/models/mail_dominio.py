"""A mail domain's servers (handoffs/mail-dominios-servidor-tarea.md): a new mailbox of the domain is filled from it.

It is a template, not a link: a mailbox keeps its own copy of the servers, so editing or deleting a domain never
touches the mailboxes already loaded. Security is the port's (IMAP 993 SSL; SMTP 465 SSL or 587 STARTTLS)."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, func, text

from app.core.database import Base


class MailDominio(Base):
    __tablename__ = "mail_dominios"
    __table_args__ = (UniqueConstraint("dominio", name="uq_mail_dominios_dominio"),)

    id = Column(Integer, primary_key=True)
    dominio = Column(String(255), nullable=False)  # lower-cased, no "@"; unique (uq_mail_dominios_dominio)
    imap_host = Column(String(255), nullable=False)
    imap_puerto = Column(Integer, nullable=False)
    smtp_host = Column(String(255), nullable=False)
    smtp_puerto = Column(Integer, nullable=False)
    usuario_es_direccion = Column(Boolean, nullable=False, server_default=text("false"))
    actualizado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
