"""CRM D4b pipeline (handoffs/crm-d4-plan.md §8), replacing Daniela's CRM_PIPELINE sheet.

The stages are the admin's configuration (name, funnel order, default probability, result), so the owner's answer on
which stages they use is data, not code. An opportunity takes its stage's default probability when it enters it, and
the seller may overwrite it. Weighted amount and estado are derived, never stored."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Boolean,
    func,
    text,
)

from app.core.database import Base

RESULTADOS = ("abierta", "ganada", "perdida")
SEGMENTOS = ("CF", "CORPO")
LARGO_ETAPA = 40
LARGO_CATEGORIA = 60
LARGO_EMPRESA = 120


class CrmEtapa(Base):
    __tablename__ = "crm_etapas"

    id = Column(Integer, primary_key=True)
    nombre = Column(String(LARGO_ETAPA), nullable=False)
    orden = Column(Integer, nullable=False, default=0, server_default="0")
    probabilidad = Column(Integer, nullable=False)
    resultado = Column(String(10), nullable=False)
    activa = Column(Boolean, nullable=False, default=True, server_default=text("true"))

    __table_args__ = (
        Index("uq_crm_etapas_nombre", func.lower(nombre), unique=True),
        CheckConstraint("probabilidad BETWEEN 0 AND 100", name="ck_crm_etapas_probabilidad"),
        CheckConstraint("resultado IN ('abierta', 'ganada', 'perdida')", name="ck_crm_etapas_resultado"),
    )


class CrmOportunidad(Base):
    __tablename__ = "crm_oportunidades"

    id = Column(Integer, primary_key=True)
    # RESTRICT: a seller's pipeline outlives them; users are deactivated, not deleted.
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False, index=True)
    cust_id = Column(Integer, nullable=True, index=True)  # GBP customer (company 1); None = a prospect in `empresa`
    empresa = Column(String(LARGO_EMPRESA), nullable=True)
    segmento = Column(String(10), nullable=False)
    categoria = Column(String(LARGO_CATEGORIA), nullable=True)
    monto_estimado = Column(Numeric(16, 2), nullable=False)
    probabilidad = Column(Integer, nullable=False)
    etapa_id = Column(Integer, ForeignKey("crm_etapas.id", ondelete="RESTRICT"), nullable=False, index=True)
    proxima_accion = Column(Text, nullable=True)
    fecha_proxima_accion = Column(Date, nullable=True)
    observaciones = Column(Text, nullable=True)
    # The WhatsApp chat it was created from ("Crear oportunidad" in the inbox); set once, kept if the chat goes.
    whatsapp_chat_id = Column(
        BigInteger, ForeignKey("whatsapp_chats.id", ondelete="SET NULL"), nullable=True, index=True
    )
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    actualizado_por = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        CheckConstraint("cust_id IS NOT NULL OR empresa IS NOT NULL", name="ck_crm_oportunidades_cliente"),
        CheckConstraint("segmento IN ('CF', 'CORPO')", name="ck_crm_oportunidades_segmento"),
        CheckConstraint("monto_estimado >= 0", name="ck_crm_oportunidades_monto"),
        CheckConstraint("probabilidad BETWEEN 0 AND 100", name="ck_crm_oportunidades_probabilidad"),
    )


class CrmOportunidadHistorial(Base):
    """The values after each change of any edited field (and on create), with who and when."""

    __tablename__ = "crm_oportunidad_historial"

    id = Column(Integer, primary_key=True)
    oportunidad_id = Column(Integer, ForeignKey("crm_oportunidades.id", ondelete="CASCADE"), nullable=False, index=True)
    etapa_id = Column(Integer, ForeignKey("crm_etapas.id", ondelete="RESTRICT"), nullable=False)
    probabilidad = Column(Integer, nullable=False)
    monto_estimado = Column(Numeric(16, 2), nullable=False)
    proxima_accion = Column(Text, nullable=True)
    fecha_proxima_accion = Column(Date, nullable=True)
    # The seller and customer after the change too, so a reassignment shows (ecc2 pre-review).
    vendedor_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    cust_id = Column(Integer, nullable=True)
    empresa = Column(String(LARGO_EMPRESA), nullable=True)
    segmento = Column(String(10), nullable=True)
    categoria = Column(String(LARGO_CATEGORIA), nullable=True)
    observaciones = Column(Text, nullable=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)  # who changed it
    creado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
