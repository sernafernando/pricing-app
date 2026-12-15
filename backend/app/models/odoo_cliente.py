"""The customer record Pricing owns, and its map to the GBP and Odoo ids (cargador-clientes S5).

Today customers live in GBP; later they will live in Odoo (owner: "Hoy en día es con pedido de gbp, pero después va
a ser con odoo, cuidado con el diseño"). So the key is Pricing's own `pricing_cust_id`, the same number Odoo stores in
`pricing_cust_id` on res.partner, tasks and events (module `pricing_bridge_links`):

- A customer GBP knows keeps its GBP `cust_id` as `pricing_cust_id` (`desde_gbp`). Every existing link in Pricing and
  Odoo already uses that number, so it keeps its meaning.
- A customer GBP does not have gets an id Pricing mints itself, from `RANGO_PROPIO_DESDE` up (a Postgres identity).
  The real max GBP id was 427,773 on 15/12; the own range starts more than 10x above it.
- A GBP id inside the own range would collide with a minted one: it fails loudly (`IdGbpEnRangoPropio`), here and
  in a database CHECK, and is never stored.

Every new customer gets the SAME number in GBP and in Odoo (S7, owner: "el creador de clientes va a crear en gbp y
en odoo, tendrían que tener el mismo número igual"): GBP first (its cust_id), then the Odoo res.partner with
`ref` = `pricing_cust_id` = that number. If Odoo fails after GBP succeeded, the row stays `odoo_estado` =
`pendiente` and a retry creates only the Odoo partner, never a second GBP customer. `creado` always comes with its
`odoo_partner_id` (database CHECK).

The document is required (S3: "siempre con documento") and kept as digits only, on write and on search. It is NOT
unique: GBP has customers that share a document. New customers are checked against it before they are created
(the create flow, cargador-clientes PR3).
"""

from __future__ import annotations

import re

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    select,
    text,
)
from sqlalchemy.orm import Session, validates
from sqlalchemy.sql import func

from app.core.database import Base

# First id Pricing mints itself. Keep in step with the migration 20270141_odoo_clientes.
RANGO_PROPIO_DESDE = 10_000_000

TIPOS_DOCUMENTO = ("DNI", "CUIT", "CUIL")
# alta: created from Pricing; backfill: loaded from GBP (S4).
ORIGENES = ("alta", "backfill")
# pendiente: the Odoo partner is still to be made (retried with backoff); creado: odoo_partner_id is set.
ODOO_PENDIENTE = "pendiente"
ODOO_CREADO = "creado"
ESTADOS_ODOO = (ODOO_PENDIENTE, ODOO_CREADO)

_NO_DIGITOS = re.compile(r"\D")


class DocumentoInvalido(ValueError):
    """A document with no digits: a customer is never stored or searched without one."""


class IdGbpEnRangoPropio(ValueError):
    """A GBP id inside the range Pricing mints from: storing it would collide with a Pricing-made customer."""


def normalizar_documento(documento: str | None) -> str:
    """Digits only ("20-12345678-9" -> "20123456789"); raises `DocumentoInvalido` when none is left."""
    digitos = _NO_DIGITOS.sub("", documento or "")
    if not digitos:
        raise DocumentoInvalido("El documento tiene que tener números.")
    return digitos


def _id_gbp(valor: int | None, campo: str) -> int | None:
    if valor is None:
        return None
    if valor <= 0:
        raise ValueError(f"{campo} tiene que ser un id de GBP positivo, no {valor}.")
    if valor >= RANGO_PROPIO_DESDE:
        raise IdGbpEnRangoPropio(
            f"{campo}={valor} cae en el rango de ids propios de Pricing (desde {RANGO_PROPIO_DESDE})."
        )
    return valor


class OdooCliente(Base):
    """One customer Pricing owns. `gbp_cust_id` / `odoo_partner_id` are set once it exists there."""

    __tablename__ = "odoo_clientes"

    pricing_cust_id = Column(Integer, Identity(start=RANGO_PROPIO_DESDE), primary_key=True)
    gbp_cust_id = Column(Integer, nullable=True, unique=True)
    odoo_partner_id = Column(Integer, nullable=True, unique=True)

    nombre = Column(String(500), nullable=False)
    documento_tipo = Column(String(4), nullable=False)
    documento = Column(String(20), nullable=False, index=True)

    # Optional (S2): the address only matters for shipping; phone and email link the customer.
    email = Column(String(255), nullable=True)
    telefono = Column(String(100), nullable=True)
    direccion = Column(String(500), nullable=True)
    localidad = Column(String(255), nullable=True)
    codigo_postal = Column(String(20), nullable=True)
    provincia = Column(String(100), nullable=True)
    condicion_fiscal = Column(String(30), nullable=True)

    # The pending-to-Odoo retry (S7). The index keeps the worker's "what is due" scan small.
    odoo_estado = Column(String(10), nullable=False, server_default=ODOO_PENDIENTE, default=ODOO_PENDIENTE)
    odoo_intentos = Column(SmallInteger, nullable=False, server_default="0", default=0)
    odoo_proximo_intento_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    odoo_ultimo_error = Column(String(300), nullable=True)

    origen = Column(String(10), nullable=False)
    creado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            f"gbp_cust_id IS NULL OR (gbp_cust_id > 0 AND gbp_cust_id < {RANGO_PROPIO_DESDE})",
            name="ck_odoo_clientes_gbp_fuera_rango_propio",
        ),
        # Postgres regex; SQLite (unit tests) has no `~`, and the validator below normalizes anyway.
        CheckConstraint("documento ~ '^[0-9]+$'", name="ck_odoo_clientes_documento_digitos").ddl_if(
            dialect="postgresql"
        ),
        CheckConstraint(
            "documento_tipo IN (" + ", ".join(f"'{t}'" for t in TIPOS_DOCUMENTO) + ")",
            name="ck_odoo_clientes_documento_tipo",
        ),
        CheckConstraint("origen IN (" + ", ".join(f"'{o}'" for o in ORIGENES) + ")", name="ck_odoo_clientes_origen"),
        CheckConstraint(
            f"(odoo_estado = '{ODOO_PENDIENTE}' AND odoo_partner_id IS NULL) "
            f"OR (odoo_estado = '{ODOO_CREADO}' AND odoo_partner_id IS NOT NULL)",
            name="ck_odoo_clientes_odoo_estado",
        ),
        Index(
            "ix_odoo_clientes_odoo_pendientes",
            "odoo_proximo_intento_el",
            postgresql_where=text(f"odoo_estado = '{ODOO_PENDIENTE}'"),
        ),
    )

    @validates("documento")
    def _normaliza_documento(self, _key: str, valor: str | None) -> str:
        return normalizar_documento(valor)

    @validates("gbp_cust_id")
    def _gbp_fuera_del_rango_propio(self, key: str, valor: int | None) -> int | None:
        return _id_gbp(valor, key)

    @validates("pricing_cust_id")
    def _id_explicito_es_de_gbp(self, key: str, valor: int | None) -> int | None:
        """Only the identity mints ids in the own range: an id given by hand is a GBP one."""
        return _id_gbp(valor, key)

    @classmethod
    def desde_gbp(cls, gbp_cust_id: int, **campos) -> "OdooCliente":
        """A customer GBP knows: its GBP id is its Pricing id."""
        _id_gbp(gbp_cust_id, "gbp_cust_id")
        return cls(pricing_cust_id=gbp_cust_id, gbp_cust_id=gbp_cust_id, **campos)

    def marcar_odoo_creado(self, odoo_partner_id: int) -> None:
        """The Odoo partner exists: store it and leave the pending-to-Odoo retry."""
        if not odoo_partner_id or odoo_partner_id <= 0:
            raise ValueError(f"odoo_partner_id tiene que ser un id de Odoo positivo, no {odoo_partner_id}.")
        self.odoo_partner_id = odoo_partner_id
        self.odoo_estado = ODOO_CREADO
        self.odoo_ultimo_error = None

    @classmethod
    def buscar_por_documento(cls, db: Session, documento: str) -> list["OdooCliente"]:
        """Every customer with this document, oldest id first (GBP has duplicates)."""
        normalizado = normalizar_documento(documento)
        return list(db.scalars(select(cls).where(cls.documento == normalizado).order_by(cls.pricing_cust_id)))

    def __repr__(self) -> str:
        return (
            f"<OdooCliente(pricing_cust_id={self.pricing_cust_id}, gbp_cust_id={self.gbp_cust_id}, "
            f"odoo_partner_id={self.odoo_partner_id}, odoo_estado={self.odoo_estado}, origen={self.origen})>"
        )
