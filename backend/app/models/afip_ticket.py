"""ARCA's access tickets (WSAA "TA"), shared by every process that asks ARCA (`app.services.afip_tickets`).

WSAA refuses a second login for the same certificate and service while a ticket is valid (about 12 hours), so the API's
workers and the background worker must use the same one. A ticket is a credential: `ticket_encrypted` is a Fernet token
(`app.core.secretos.cifrador_afip`), no plaintext is stored anywhere and the repr leaves it out.
"""

from sqlalchemy import Column, DateTime, LargeBinary, String
from sqlalchemy.sql import func

from app.core.database import Base


class AfipAccessTicket(Base):
    __tablename__ = "afip_access_tickets"

    environment = Column(String(20), primary_key=True)
    wsid = Column(String(64), primary_key=True)
    cert_sha256 = Column(String(64), primary_key=True)
    ticket_encrypted = Column(LargeBinary, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    def __repr__(self) -> str:
        return f"<AfipAccessTicket(environment={self.environment!r}, wsid={self.wsid!r}, expires_at={self.expires_at})>"
