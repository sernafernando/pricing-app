"""The GBP web-service user of each seller (handoffs/odd/tasks/gbp-ws-vendedores.md), loaded by `gbp.ws_vendedores`.

GBP gives each new customer the seller of the cliente base configured for the WS user that creates it, so Pricing
creates a customer with the WS user of the seller chosen for it: one WS user per seller, and one seller per WS user.
Temporary until customers move to Odoo.

`password_cifrada` is a Fernet token (`app.core.secretos.cifrador_gbp_ws`): no plaintext, hash or prefix of the
password is stored anywhere else, no schema exposes it and the repr leaves it out. Only `app.services.gbp` decrypts
it, right before logging into GBP. `sm_id` is a company-1 `tb_salesman.sm_id` (that table is synced from GBP, so no
foreign key: the service checks the seller exists).

A row with `canal` (tn-pedidos-gbp S6) is a sales CHANNEL's WS user instead of a seller's: `canal = 'tiendanube'` is the
user Pricing creates Tienda Nube orders with, and its `sm_id` is the channel's seller (the one a new TN customer gets in
Pricing). A seller is unique among seller rows (canal NULL); each channel has one row.
"""

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, LargeBinary, String, text
from sqlalchemy.sql import func

from app.core.database import Base

CANAL_TIENDANUBE = "tiendanube"
CANALES = (CANAL_TIENDANUBE,)


class GbpWsVendedor(Base):
    __tablename__ = "gbp_ws_vendedores"
    __table_args__ = (
        CheckConstraint(
            "canal IS NULL OR canal IN (" + ", ".join(f"'{c}'" for c in CANALES) + ")",
            name="ck_gbp_ws_vendedores_canal",
        ),
        Index(
            "ux_gbp_ws_vendedores_sm_id_vendedor",
            "sm_id",
            unique=True,
            postgresql_where=text("canal IS NULL"),
            sqlite_where=text("canal IS NULL"),
        ),
        Index(
            "ux_gbp_ws_vendedores_canal",
            "canal",
            unique=True,
            postgresql_where=text("canal IS NOT NULL"),
            sqlite_where=text("canal IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True)
    sm_id = Column(Integer, nullable=False)
    usuario = Column(String(100), nullable=False, unique=True)
    canal = Column(String(32), nullable=True)  # CANALES; NULL = a seller's WS user
    password_cifrada = Column(LargeBinary, nullable=False)
    activo = Column(Boolean, nullable=False, server_default=text("true"))
    # The last "Probar conexión": when, and its error (None = it logged in).
    probado_el = Column(DateTime(timezone=True), nullable=True)
    ultimo_error = Column(String(300), nullable=True)
    creado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    def __repr__(self) -> str:
        return f"<GbpWsVendedor(id={self.id}, sm_id={self.sm_id}, canal={self.canal!r}, usuario={self.usuario!r}, activo={self.activo})>"
