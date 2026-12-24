"""The customer record Pricing owns, and its map to the GBP and Odoo ids (cargador-clientes S5).

Today customers live in GBP; later they will live in Odoo (owner: "Hoy en día es con pedido de gbp, pero después va
a ser con odoo, cuidado con el diseño"). So the key is Pricing's own `pricing_cust_id`, the same number Odoo stores in
`pricing_cust_id` on res.partner, tasks and events (module `pricing_bridge_links`):

One continuous numbering (owner, 15/12):
- While GBP exists, GBP mints the number and Pricing never does. A customer GBP knows keeps its GBP `cust_id` as
  `pricing_cust_id` (`desde_gbp`); every existing link in Pricing and Odoo already uses that number.
- The day GBP is retired, the cutover (`activar_numeracion_propia`) turns Pricing's own sequence on, starting right
  after the highest number already known. Until then `nuevo_pricing_cust_id` fails loudly
  (`NumeracionPropiaInactiva`), and the column has no default, so nothing mints a number by accident.
- Every number is unique (primary key); so are the GBP id and the Odoo partner.

Every new customer gets the SAME number in GBP and in Odoo (S7, owner: "el creador de clientes va a crear en gbp y
en odoo, tendrían que tener el mismo número igual"): GBP first (its cust_id), then the Odoo res.partner with
`ref` = `pricing_cust_id` = that number. If Odoo fails after GBP succeeded, the row stays `odoo_estado` =
`pendiente` and a retry creates only the Odoo partner, never a second GBP customer. `creado` always comes with its
`odoo_partner_id` (database CHECK).

The document is required for a customer created here (S3: "siempre con documento"); one loaded from GBP may have none
or a wrong one, which stays out of this table, with its `block_reason`. It is kept as digits only, on write and on
search. It is NOT unique: GBP has customers that share a document. New customers are checked against it before they are created
(the create flow, cargador-clientes PR3).
"""

from __future__ import annotations

import re

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    SmallInteger,
    String,
    UniqueConstraint,
    select,
    text,
)
from sqlalchemy.orm import Session, validates
from sqlalchemy.sql import func

from app.core.database import Base

# Pricing's own numbering, off until GBP is retired. The sequence name matches the migration 20270141_odoo_clientes.
SECUENCIA_PROPIA = "odoo_clientes_pricing_cust_id_seq"
CLAVE_NUMERACION_PROPIA = "clientes.numeracion_propia"
NUMERACION_PROPIA_ACTIVA = "activa"

TIPOS_DOCUMENTO = ("DNI", "CUIT", "CUIL")
# alta: created from Pricing; backfill: loaded from GBP (S4).
ORIGENES = ("alta", "backfill")
# pendiente: the Odoo partner is still to be made (retried with backoff); creado: odoo_partner_id is set.
ODOO_PENDIENTE = "pendiente"
ODOO_CREADO = "creado"
ESTADOS_ODOO = (ODOO_PENDIENTE, ODOO_CREADO)
# A create from Pricing that holds its document (S11, S12): en_curso while the request runs; incierto when GBP's
# answer was lost and the `odoo.clientes` worker has to confirm it with a live GBP read.
ALTA_EN_CURSO = "en_curso"
ALTA_INCIERTA = "incierto"
ESTADOS_ALTA = (ALTA_EN_CURSO, ALTA_INCIERTA)

_NO_DIGITOS = re.compile(r"\D")


class DocumentoInvalido(ValueError):
    """A document with no digits: a customer is never stored or searched without one."""


class NumeracionPropiaInactiva(RuntimeError):
    """Pricing was asked for a number of its own while GBP is still the ERP: GBP gives the number (S7)."""


class NumeracionPropiaYaActiva(RuntimeError):
    """The cutover already ran: restarting the sequence again could hand out a number twice."""


def normalizar_documento(documento: str | None) -> str:
    """Digits only ("20-12345678-9" -> "20123456789"); raises `DocumentoInvalido` when none is left."""
    digitos = _NO_DIGITOS.sub("", documento or "")
    if not digitos:
        raise DocumentoInvalido("El documento tiene que tener números.")
    return digitos


def _id_positivo(valor: int | None, campo: str) -> int | None:
    # GBP answers -4 when Customers_setNEWCustomer cannot create: an error code, never a customer number.
    if valor is not None and valor <= 0:
        raise ValueError(f"{campo} tiene que ser un número positivo, no {valor}.")
    return valor


def numeracion_propia_activa(db: Session) -> bool:
    """True only after the cutover: until then GBP gives every new customer its number."""
    valor = db.execute(
        text("SELECT valor FROM configuracion WHERE clave = :clave"), {"clave": CLAVE_NUMERACION_PROPIA}
    ).scalar()
    return valor == NUMERACION_PROPIA_ACTIVA


def nuevo_pricing_cust_id(db: Session) -> int:
    """A number Pricing mints itself. Fails loudly while GBP is the ERP."""
    if not numeracion_propia_activa(db):
        raise NumeracionPropiaInactiva(
            "GBP sigue siendo el ERP: el número del cliente lo da GBP, Pricing no numera hasta el corte."
        )
    return db.execute(text(f"SELECT nextval('{SECUENCIA_PROPIA}')")).scalar_one()


def activar_numeracion_propia(db: Session) -> int:
    """The cutover, the day GBP is retired: start the own sequence after the highest number known, and turn it on.

    The start is max(pricing_cust_id) + 1, or past the highest GBP customer still in `tb_customer` if that one is
    higher (a GBP customer outside the initial load keeps its number). Locks the table so no number lands meanwhile.
    Returns the first number Pricing will mint. The caller commits.
    """
    if numeracion_propia_activa(db):
        raise NumeracionPropiaYaActiva("La numeración propia de clientes ya está activa.")
    db.execute(text("LOCK TABLE odoo_clientes IN EXCLUSIVE MODE"))
    maximo = db.execute(text("SELECT COALESCE(max(pricing_cust_id), 0) FROM odoo_clientes")).scalar_one()
    if db.execute(text("SELECT to_regclass('tb_customer')")).scalar() is not None:
        maximo = max(maximo, db.execute(text("SELECT COALESCE(max(cust_id), 0) FROM tb_customer")).scalar_one())
    inicio = int(maximo) + 1
    db.execute(text(f"ALTER SEQUENCE {SECUENCIA_PROPIA} RESTART WITH {inicio}"))
    db.execute(
        text(
            "INSERT INTO configuracion (clave, valor, descripcion, tipo) VALUES (:clave, :valor, :descripcion, 'string') "
            "ON CONFLICT (clave) DO UPDATE SET valor = EXCLUDED.valor"
        ),
        {
            "clave": CLAVE_NUMERACION_PROPIA,
            "valor": NUMERACION_PROPIA_ACTIVA,
            "descripcion": "Pricing numera los clientes nuevos (GBP retirado). Lo enciende el corte; no editar a mano.",
        },
    )
    return inicio


class OdooCliente(Base):
    """One customer Pricing owns. `gbp_cust_id` / `odoo_partner_id` are set once it exists there."""

    __tablename__ = "odoo_clientes"

    # No default: the number always comes from GBP, or after the cutover from `nuevo_pricing_cust_id`.
    pricing_cust_id = Column(Integer, primary_key=True, autoincrement=False)
    gbp_cust_id = Column(Integer, nullable=True)
    odoo_partner_id = Column(Integer, nullable=True)

    nombre = Column(String(500), nullable=False)
    documento_tipo = Column(String(4), nullable=True)
    documento = Column(String(20), nullable=True, index=True)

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
    # Disabled in GBP: archived in Odoo.
    active = Column(Boolean, nullable=False, server_default="true", default=True)
    # Why it cannot be invoiced (`services/odoo/clientes_reglas.BLOCKS`), NULL when it can.
    block_reason = Column(String(20), nullable=True)
    # What Odoo last accepted (`services/odoo/clientes_carga`), and when.
    sent_hash = Column(String(64), nullable=True)
    synced_at = Column(DateTime(timezone=True), nullable=True)
    # The run of the load that linked it to its Odoo contact, and whether that run created the contact.
    load_run = Column(DateTime(timezone=True), nullable=True)
    created_by_load = Column(Boolean, nullable=False, server_default="false", default=False)
    creado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("gbp_cust_id", name="odoo_clientes_gbp_cust_id_key"),
        UniqueConstraint("odoo_partner_id", name="odoo_clientes_odoo_partner_id_key"),
        CheckConstraint("pricing_cust_id > 0", name="ck_odoo_clientes_pricing_cust_id_positivo"),
        CheckConstraint("gbp_cust_id IS NULL OR gbp_cust_id > 0", name="ck_odoo_clientes_gbp_cust_id_positivo"),
        CheckConstraint(
            "odoo_partner_id IS NULL OR odoo_partner_id > 0", name="ck_odoo_clientes_odoo_partner_id_positivo"
        ),
        # Postgres regex; SQLite (unit tests) has no `~`, and the validator below normalizes anyway.
        CheckConstraint("documento ~ '^[0-9]+$'", name="ck_odoo_clientes_documento_digitos").ddl_if(
            dialect="postgresql"
        ),
        CheckConstraint(
            "documento_tipo IN (" + ", ".join(f"'{t}'" for t in TIPOS_DOCUMENTO) + ")",
            name="ck_odoo_clientes_documento_tipo",
        ),
        CheckConstraint("(documento IS NULL) = (documento_tipo IS NULL)", name="ck_odoo_clientes_documento_completo"),
        CheckConstraint("origen <> 'alta' OR documento IS NOT NULL", name="ck_odoo_clientes_alta_con_documento"),
        CheckConstraint(
            "block_reason IS NULL OR block_reason IN "
            "('no_name', 'no_document', 'bad_document', 'no_condition', 'needs_cuit')",
            name="ck_odoo_clientes_block_reason",
        ),
        CheckConstraint("origen IN (" + ", ".join(f"'{o}'" for o in ORIGENES) + ")", name="ck_odoo_clientes_origen"),
        CheckConstraint(
            f"(odoo_estado = '{ODOO_PENDIENTE}' AND odoo_partner_id IS NULL) "
            f"OR (odoo_estado = '{ODOO_CREADO}' AND odoo_partner_id IS NOT NULL)",
            name="ck_odoo_clientes_odoo_estado",
        ),
        Index("ix_odoo_clientes_block_reason", "block_reason", postgresql_where=text("block_reason IS NOT NULL")),
        Index("ix_odoo_clientes_load_run", "load_run", postgresql_where=text("load_run IS NOT NULL")),
        Index(
            "ix_odoo_clientes_odoo_pendientes",
            "odoo_proximo_intento_el",
            postgresql_where=text(f"odoo_estado = '{ODOO_PENDIENTE}'"),
        ),
    )

    @validates("documento")
    def _normaliza_documento(self, _key: str, valor: str | None) -> str | None:
        # None: a loaded customer without a usable one. An empty text is still refused.
        return None if valor is None else normalizar_documento(valor)

    @validates("gbp_cust_id", "pricing_cust_id")
    def _numero_positivo(self, key: str, valor: int | None) -> int | None:
        return _id_positivo(valor, key)

    @classmethod
    def desde_gbp(cls, gbp_cust_id: int, **campos) -> "OdooCliente":
        """A customer GBP knows: its GBP id is its Pricing id."""
        if gbp_cust_id is None:
            raise ValueError("gbp_cust_id es obligatorio para un cliente de GBP.")
        _id_positivo(gbp_cust_id, "gbp_cust_id")
        return cls(pricing_cust_id=gbp_cust_id, gbp_cust_id=gbp_cust_id, **campos)

    def marcar_odoo_creado(self, odoo_partner_id: int) -> None:
        """The Odoo partner exists: store it and leave the pending-to-Odoo retry."""
        if isinstance(odoo_partner_id, bool) or not isinstance(odoo_partner_id, int) or odoo_partner_id <= 0:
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


class AltaClienteEnCurso(Base):
    """The claim of a document by a create in progress (S11, S12): one row per document (primary key), so a second
    create of the same document stops at the insert, without holding a lock or a connection through the GBP call.

    The row is deleted together with the saved customer, or when GBP refused. When GBP's answer was lost it stays
    `incierto` with the validated fields in `datos`, and new creates of that document are refused until the
    `odoo.clientes` worker confirms by a live GBP read whether the customer was made (it then saves it) or not.
    """

    __tablename__ = "clientes_altas_en_curso"

    documento = Column(String(20), primary_key=True)
    estado = Column(String(10), nullable=False, server_default=ALTA_EN_CURSO, default=ALTA_EN_CURSO)
    # The validated create (`services/clientes_alta.AltaValida`), to save the customer once GBP confirms it.
    datos = Column(JSON, nullable=False)
    creado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    creado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    actualizado_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    intentos = Column(Integer, nullable=False, server_default="0", default=0)
    # NULL: not retried (several GBP matches wait for a person).
    proximo_intento_el = Column(DateTime(timezone=True), nullable=True, index=True)
    ultimo_error = Column(String(300), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "estado IN (" + ", ".join(f"'{e}'" for e in ESTADOS_ALTA) + ")", name="ck_clientes_altas_en_curso_estado"
        ),
    )

    @validates("documento")
    def _normaliza_documento(self, _key: str, valor: str | None) -> str:
        return normalizar_documento(valor)

    def __repr__(self) -> str:
        return f"<AltaClienteEnCurso(estado={self.estado}, intentos={self.intentos})>"
