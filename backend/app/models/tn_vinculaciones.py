"""Per-variant links between Tienda Nube and our items (tn-vinculaciones, migration `20270149_tn_vinculaciones`).

- `TnVinculoVariante`: one row per TN variant. Imported from GBP's `scriptTiendaNubeItems` every hour; a manual
  correction (`origen='manual'`) is never overwritten by the import. `estado` is recomputed on each import
  (`app.services.tn_vinculaciones.estados`).
- `TnSyncCampo`: the per-field baseline (S6): TN's value and ours when a link is set or a row joins the pilot.
- `TnPushLog`: every push to TN, shadow ("would push") or real (S7).
- `TnPushPendiente`: the push outbox (migration `20270155_tn_push_pendiente`): one row per item whose TN values must be
  computed again. Every change that moves one enqueues it with a NEW token (`encolar.encolar_tn`); the minute drain
  deletes the row only if the token is still the one it read, and stamps it on the variants as `token_empujado`.

Separate from `tienda_nube_productos.item_id` and `producto_tn_vinculos`, which this feature never writes (L3, L4).
`updated_by` / `usuario_id` are `usuarios.id`; `updated_by` carries the foreign key (ON DELETE SET NULL).
"""

from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, func

from app.core.database import Base

ORIGENES = ("gbp", "manual")
ESTADOS = ("ok", "duda", "falla_gbp", "sin_vincular", "no_vincular")


class TnVinculoVariante(Base):
    __tablename__ = "tn_vinculos_variante"

    tn_variant_id = Column(BigInteger, primary_key=True, autoincrement=False)
    tn_product_id = Column(BigInteger, nullable=False, index=True)
    item_id = Column(Integer, nullable=True)  # the chosen link; NULL with estado no_vincular or sin_vincular
    origen = Column(String(16), nullable=False)  # ORIGENES
    estado = Column(String(16), nullable=False, index=True)  # ESTADOS
    motivo_estado = Column(String(40), nullable=True)  # machine reason, e.g. 'ean_ambiguo'
    # GBP's link and the last values GBP pushed to TN (tbTiendaNube_ItemsRelations), as read on `gbp_leido_el`.
    gbp_item_id = Column(Integer, nullable=True)
    gbp_relation_id = Column(BigInteger, nullable=True)
    gbp_last_price = Column(Numeric(18, 2), nullable=True)
    gbp_last_promo = Column(Numeric(18, 2), nullable=True)
    gbp_last_stock = Column(Numeric(18, 4), nullable=True)
    gbp_last_update = Column(DateTime, nullable=True)
    gbp_disabled = Column(Boolean, nullable=False, server_default="false", default=False)
    gbp_leido_el = Column(DateTime(timezone=True), nullable=True)
    en_piloto = Column(Boolean, nullable=False, server_default="false", default=False)
    motivo = Column(Text, nullable=True)  # human reason of the last correction
    updated_by = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now())
    token_empujado = Column(String(36), nullable=True)  # the outbox token whose values were last evaluated


class TnSyncCampo(Base):
    __tablename__ = "tn_sync_campos"

    tn_variant_id = Column(BigInteger, primary_key=True, autoincrement=False)
    campo = Column(String(32), primary_key=True)
    valor_tn = Column(Text, nullable=True)
    valor_nuestro_base = Column(Text, nullable=True)
    base_el = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    empujado_el = Column(DateTime(timezone=True), nullable=True)
    empujado_valor = Column(Text, nullable=True)


class TnPushLog(Base):
    __tablename__ = "tn_push_log"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    tn_variant_id = Column(BigInteger, nullable=False, index=True)
    campo = Column(String(32), nullable=False)
    valor_tn = Column(Text, nullable=True)
    valor_nuevo = Column(Text, nullable=True)
    modo = Column(String(8), nullable=False)  # 'sombra' | 'real'
    ok = Column(Boolean, nullable=True)
    status_code = Column(Integer, nullable=True)
    detalle = Column(Text, nullable=True)
    usuario_id = Column(Integer, nullable=True)
    creado_el = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_tn_push_log_creado_el", "creado_el"),)


class TnPushPendiente(Base):
    __tablename__ = "tn_push_pendiente"

    item_id = Column(Integer, primary_key=True, autoincrement=False)
    token = Column(String(36), nullable=False)  # a uuid4, new on every enqueue
    motivo = Column(String(40), nullable=False)  # what enqueued it, e.g. 'porcentaje_tarjeta_tn'
    encolado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    intentos = Column(Integer, nullable=False, server_default="0", default=0)
    proximo_intento_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    ultimo_error = Column(Text, nullable=True)
    # 'pendiente' (the drain takes it when due) or 'error' (`empuje.MAX_INTENTOS` failures in a row: shown in the
    # window, never taken nor reset by an enqueue; only "Empujar ahora" re-opens it)
    estado = Column(String(16), nullable=False, server_default="pendiente", default="pendiente")
