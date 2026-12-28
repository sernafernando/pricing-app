"""What the notebook images are drawn from (abm-variantes-e-imagenes): one photo per base notebook, with its screen
marked, and one logo per processor line. The files live in `MINIATURAS_UPLOADS_DIR`; the images are never stored.
No foreign key to `productos_erp`: the ERP sync owns that table and must never be blocked by a row here.
"""

from sqlalchemy import CheckConstraint, Column, DateTime, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base


class MiniaturaFoto(Base):
    __tablename__ = "miniaturas_fotos"
    __table_args__ = (CheckConstraint("pantalla IN ('negra', 'windows')", name="ck_miniaturas_fotos_pantalla"),)

    item_id = Column(Integer, primary_key=True, autoincrement=False)
    archivo = Column(String(80), nullable=False)
    ancho = Column(Integer, nullable=False)
    alto = Column(Integer, nullable=False)
    # The screen's corners in pixels of the photo: top left, top right, bottom right, bottom left. NULL: not marked yet.
    esquinas = Column(JSONB(none_as_null=True))
    pantalla = Column(String(10), nullable=False, server_default="negra")  # what the photo's screen shows
    updated_by = Column(Integer)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MiniaturaLogo(Base):
    __tablename__ = "miniaturas_logos"

    clave = Column(String(120), primary_key=True)  # `campos.clave` of the line
    linea = Column(String(120), nullable=False)
    archivo = Column(String(80), nullable=False)
    updated_by = Column(Integer)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
