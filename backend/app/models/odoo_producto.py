"""The map between a Pricing product and its Odoo product (odoo-roadmap track C, slice P3).

Owner, 18/12: "sino hagamos una tabla de relación": Odoo assigns its own ids and this table links them. Same shape as
`odoo_clientes`: the key is Pricing's own product number. While GBP exists it is GBP's `item_id` (`gbp_item_id` holds
the same number); a product born after GBP is retired has no `gbp_item_id`.

- One row per Pricing product, per GBP item, per Odoo variant (`odoo_product_id`) and per Odoo template. The two Odoo
  ids are set together or not at all, and `sincronizado` always has them.
- `hash_enviado` is the hash of the values Odoo last accepted: an equal hash means there is nothing to send.
- `observado`: the product cannot be sent until a person fixes its data (`ultimo_error` holds the reason).

No foreign key to the ERP mirror tables: they go away with GBP. Written only by `services/odoo/productos.py`.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base

PENDIENTE = "pendiente"
SINCRONIZADO = "sincronizado"
OBSERVADO = "observado"
ESTADOS = (PENDIENTE, SINCRONIZADO, OBSERVADO)


class OdooProducto(Base):
    __tablename__ = "odoo_productos"

    pricing_item_id = Column(Integer, primary_key=True, autoincrement=False)
    gbp_item_id = Column(Integer, nullable=True)
    odoo_product_id = Column(Integer, nullable=True)
    odoo_template_id = Column(Integer, nullable=True)

    estado = Column(String(12), nullable=False, server_default=PENDIENTE, default=PENDIENTE)
    hash_enviado = Column(String(64), nullable=True)
    intentos = Column(Integer, nullable=False, server_default="0", default=0)
    # The error's type and Odoo operation, or the reason of an `observado`: never an Odoo message.
    ultimo_error = Column(String(300), nullable=True)
    ultimo_intento_el = Column(DateTime(timezone=True), nullable=True)
    sincronizado_el = Column(DateTime(timezone=True), nullable=True)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("gbp_item_id", name="odoo_productos_gbp_item_id_key"),
        UniqueConstraint("odoo_product_id", name="odoo_productos_odoo_product_id_key"),
        UniqueConstraint("odoo_template_id", name="odoo_productos_odoo_template_id_key"),
        CheckConstraint("pricing_item_id > 0", name="ck_odoo_productos_pricing_item_id_positivo"),
        CheckConstraint("gbp_item_id IS NULL OR gbp_item_id > 0", name="ck_odoo_productos_gbp_item_id_positivo"),
        CheckConstraint(
            "(odoo_product_id IS NULL AND odoo_template_id IS NULL) "
            "OR (odoo_product_id IS NOT NULL AND odoo_template_id IS NOT NULL "
            "AND odoo_product_id > 0 AND odoo_template_id > 0)",
            name="ck_odoo_productos_ids_odoo",
        ),
        CheckConstraint("estado IN (" + ", ".join(f"'{e}'" for e in ESTADOS) + ")", name="ck_odoo_productos_estado"),
        CheckConstraint(
            f"estado <> '{SINCRONIZADO}' OR (odoo_product_id IS NOT NULL AND hash_enviado IS NOT NULL)",
            name="ck_odoo_productos_sincronizado",
        ),
        Index("ix_odoo_productos_estado", "estado"),
    )

    def __repr__(self) -> str:
        return (
            f"<OdooProducto(pricing_item_id={self.pricing_item_id}, odoo_product_id={self.odoo_product_id}, "
            f"estado={self.estado})>"
        )
