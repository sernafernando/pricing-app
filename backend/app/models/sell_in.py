"""Sell in: a purchase discount that lowers the cost of the units it covers.

A sell-in purchase (`SellInCompra`) carries the discount total, its currency
and the formula used to split it across its items (`SellInCompraItem`). Every
sold unit that uses up part of an item's discount is recorded as a consumption
(`SellInConsumo`), so the discount applies only to that purchase's units.

A brand bonus (`SellInBonoMarca`) pays an amount per invoiced unit of one
brand over a supplier-invoice date range. It is not a purchase itself: the
`sell_in.bono` worker generates and maintains one `SellInCompra` per (bonus,
Compras operation) from the operation's invoiced lines (`origen =
'bono_marca'`, `bono_id`, `bono_pedido_id`); manual purchases have `origen =
'manual'` and are never touched by it. `SellInBonoDirty` is its work queue.

`SellInConsumo.venta_ref` has NO foreign key on purpose: `ml_sale_lines` is
deleted and reinserted on every store, so a physical FK would either block the
store or cascade the consumptions away. The allocator owns that reference.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func, text

from app.core.database import Base
from app.models.tactical import ESTADO_LINEA, TACTICAL_LINEA


class SellInBonoMarca(Base):
    """X per invoiced unit (or a % of the invoiced net) of the products in the bonus's scope, for the
    Compras operations whose supplier invoice date (`pedidos_compra.fecha_factura`) falls in
    [`fecha_desde`, `fecha_hasta`]. Never deleted: voided.

    The scope (`alcance`) is a brand (`marca`), a category (`categoria`), some models
    (`SellInBonoItem` rows) or one invoice (`pedido_id`); each carries only its own field. The table
    keeps its brand-bonus name. The reconcile (`app.services.sell_in.bonos`) and the API read every
    scope and kind (T3e-2, T3e-3), and its shared cap (T24)."""

    __tablename__ = "sell_in_bonos_marca"
    __table_args__ = (
        CheckConstraint("moneda IN ('ARS', 'USD')", name="ck_sell_in_bonos_marca_moneda"),
        CheckConstraint("fecha_desde <= fecha_hasta", name="ck_sell_in_bonos_marca_rango"),
        CheckConstraint(ESTADO_LINEA, name="ck_sell_in_bonos_marca_estado"),
        CheckConstraint(
            "alcance IN ('marca', 'categoria', 'modelos', 'factura')", name="ck_sell_in_bonos_marca_alcance"
        ),
        CheckConstraint(
            "(alcance = 'marca' AND marca IS NOT NULL AND pedido_id IS NULL) "
            "OR (alcance = 'categoria' AND categoria IS NOT NULL AND marca IS NULL AND pedido_id IS NULL) "
            "OR (alcance = 'modelos' AND marca IS NULL AND categoria IS NULL AND pedido_id IS NULL) "
            "OR (alcance = 'factura' AND marca IS NULL AND categoria IS NULL)",
            name="ck_sell_in_bonos_marca_campos_segun_alcance",
        ),
        CheckConstraint("tipo IN ('por_unidad', 'porcentaje', 'monto_total')", name="ck_sell_in_bonos_marca_tipo"),
        CheckConstraint(
            "(tipo = 'por_unidad' AND porcentaje IS NULL "
            "AND ((monto_unit IS NOT NULL AND monto_unit > 0) OR (monto_unit IS NULL AND alcance = 'factura'))) "
            "OR (tipo = 'porcentaje' AND porcentaje IS NOT NULL AND porcentaje > 0 AND porcentaje <= 100 "
            "AND monto_unit IS NULL) OR (tipo = 'monto_total' AND monto_unit IS NULL AND porcentaje IS NULL)",
            name="ck_sell_in_bonos_marca_monto_segun_tipo",
        ),
        CheckConstraint(
            "(tipo = 'monto_total' AND monto_total IS NOT NULL AND monto_total > 0 "
            "AND reparto_criterio IS NOT NULL AND reparto_criterio IN ('iguales', 'unidades', 'costo') "
            "AND base = 'costo_venta' "
            "AND tope_unidades IS NULL AND tope_monto IS NULL) "
            "OR (tipo <> 'monto_total' AND monto_total IS NULL AND reparto_criterio IS NULL)",
            name="ck_sell_in_bonos_marca_monto_total",
        ),
        CheckConstraint("tope_unidades IS NULL OR tope_unidades > 0", name="ck_sell_in_bonos_marca_tope_unidades"),
        CheckConstraint("tope_monto IS NULL OR tope_monto > 0", name="ck_sell_in_bonos_marca_tope_monto"),
        CheckConstraint("base IN ('factura', 'costo_venta')", name="ck_sell_in_bonos_marca_base"),
        CheckConstraint(
            "(base = 'factura' AND NOT incluye_iva) "
            "OR (base = 'costo_venta' AND alcance IN ('marca', 'categoria', 'modelos') AND (moneda = 'ARS' "
            "OR (moneda = 'USD' AND (tactical_id IS NOT NULL OR estado = 'anulada') AND tipo <> 'monto_total')))",
            name="ck_sell_in_bonos_marca_costo_venta",
        ),
        UniqueConstraint("offset_origen_id", name="uq_sell_in_bonos_marca_offset_origen_id"),
        Index("ix_sell_in_bonos_marca_tactical_id", "tactical_id"),
        CheckConstraint(TACTICAL_LINEA, name="ck_sell_in_bonos_marca_tactical_linea"),
    )

    id = Column(BigInteger, primary_key=True)
    alcance = Column(String(16), nullable=False, default="marca", server_default="marca")
    marca = Column(String(100), nullable=True, index=True)  # productos_erp.marca, exact ('marca' scope)
    # productos_erp.categoria, exact: the 'categoria' scope, or on a 'marca' scope only that brand's category (S3)
    categoria = Column(String(100), nullable=True)
    # The operation of a 'factura' bonus. Deleting it keeps the bonus (NULL); the worker voids what it generated.
    pedido_id = Column(
        BigInteger,
        ForeignKey("pedidos_compra.id", ondelete="SET NULL", name="fk_sell_in_bonos_marca_pedido_id"),
        nullable=True,
        index=True,
    )
    # 'por_unidad' (`monto_unit` per invoiced unit) or 'porcentaje' (`porcentaje` of the invoiced net).
    tipo = Column(String(16), nullable=False, default="por_unidad", server_default="por_unidad")
    # Per invoiced unit, in `moneda`. NULL on a per-unit invoice bonus: each listed item has its own, and one with none
    # gets nothing (owner 2026-12-29).
    monto_unit = Column(Numeric(18, 2), nullable=True)
    porcentaje = Column(Numeric(7, 4), nullable=True)
    # Tactical monto total (S4): 'monto_total', a cost bonus whose ARS total is split across its products by
    # `reparto_criterio` (sell out's 'iguales' | 'unidades' | 'costo'); 'iguales' / 'costo' keep their fixed shares in
    # `SellInBonoReparto`. Never negative (`sell_in_bono_consumos.descuento_ars >= 0`) and never capped.
    monto_total = Column(Numeric(18, 2), nullable=True)
    reparto_criterio = Column(String(16), nullable=True)
    moneda = Column(String(3), nullable=False)
    fecha_desde = Column(Date, nullable=False)  # supplier invoice date, inclusive
    fecha_hasta = Column(Date, nullable=False)  # inclusive
    # One cap shared by every product and operation the bonus reaches (T24): invoiced units and/or money in
    # `moneda`; NULL: no cap. Allocated like sell out's cap (`sell_out.tope`) by the reconcile, which reads it from T24b.
    tope_unidades = Column(Integer, nullable=True)
    tope_monto = Column(Numeric(18, 2), nullable=True)
    # T25: 'factura' (the invoiced purchases, by invoice date) or 'costo_venta' (a % of the cost recorded on each sale
    # in [fecha_desde, fecha_hasta], or since tacticals T1 a fixed ARS amount per sold unit, never above that cost; no
    # purchase or invoice; ARS, brand/category/models only). Its sales' discounts live in `SellInBonoConsumo`.
    base = Column(String(16), nullable=False, default="factura", server_default="factura")
    # S33: the loaded % (or amount per unit) includes VAT and is divided by (1 + each product's VAT rate); only on a
    # 'costo_venta' bonus.
    incluye_iva = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    # S36: same meaning as `SellOutCampana.acumulable`: bonuses on the same product and dates stack unless one of them
    # is not acumulable. Every bonus before T27 is acumulable; the reconcile reads it from T27b.
    acumulable = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    # The legacy offset (`offsets_ganancia.id`) this bonus was migrated from, one bonus per offset. Provenance only,
    # no FK: the sell-in tables do not depend on the legacy offsets table.
    offset_origen_id = Column(Integer, nullable=True)
    descripcion = Column(Text, nullable=True)
    estado = Column(String(16), nullable=False, default="activa", server_default="activa")
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    # The tactical whose line it is (tacticals T1, `app.models.tactical`); NULL for one loaded on its own.
    tactical_id = Column(
        BigInteger,
        ForeignKey("tacticals.id", ondelete="RESTRICT", name="fk_sell_in_bonos_marca_tactical_id"),
        nullable=True,
    )
    tactical_linea = Column(SmallInteger, nullable=True)  # its 1-based line in the tactical; NULL without one
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # Also kept current by the `sell_in_bonos_marca_updated_at` trigger.
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class SellInBonoGrupo(Base):
    """A named group of an invoice bonus's items with its own value (sell in factura items, design §3): a %
    (`porcentaje`), an amount per invoiced unit (`monto_unit`, in the bonus's currency) or a total (`monto_total`, in
    the bonus's currency) split among the group's invoiced items by `reparto_criterio` (sell out's criteria; 'unidades'
    = invoiced units). Its items are the `SellInBonoItem` rows that name it."""

    __tablename__ = "sell_in_bono_grupos"
    __table_args__ = (
        UniqueConstraint("bono_id", "nombre", name="uq_sell_in_bono_grupos_bono_nombre"),
        # The target of the items' composite FK: an item's group belongs to the item's own bonus.
        UniqueConstraint("id", "bono_id", name="uq_sell_in_bono_grupos_id_bono"),
        CheckConstraint("tipo IN ('porcentaje', 'por_unidad', 'monto_total')", name="ck_sell_in_bono_grupos_tipo"),
        CheckConstraint(
            "(tipo = 'porcentaje' AND porcentaje IS NOT NULL AND porcentaje > 0 AND porcentaje <= 100 "
            "AND monto_unit IS NULL AND monto_total IS NULL) "
            "OR (tipo = 'por_unidad' AND monto_unit IS NOT NULL AND monto_unit > 0 "
            "AND porcentaje IS NULL AND monto_total IS NULL) "
            "OR (tipo = 'monto_total' AND monto_total IS NOT NULL AND monto_total > 0 "
            "AND porcentaje IS NULL AND monto_unit IS NULL)",
            name="ck_sell_in_bono_grupos_valor_segun_tipo",
        ),
        CheckConstraint(
            "(tipo = 'monto_total' AND reparto_criterio IS NOT NULL "
            "AND reparto_criterio IN ('iguales', 'unidades', 'costo')) "
            "OR (tipo <> 'monto_total' AND reparto_criterio IS NULL)",
            name="ck_sell_in_bono_grupos_reparto",
        ),
    )

    id = Column(BigInteger, primary_key=True)
    bono_id = Column(BigInteger, ForeignKey("sell_in_bonos_marca.id", ondelete="CASCADE"), nullable=False)
    nombre = Column(String(60), nullable=False)
    tipo = Column(String(16), nullable=False)
    porcentaje = Column(Numeric(7, 4), nullable=True)
    monto_unit = Column(Numeric(18, 2), nullable=True)
    monto_total = Column(Numeric(18, 2), nullable=True)
    reparto_criterio = Column(String(16), nullable=True)


class SellInBonoItem(Base):
    """A model (`item_id`) reached by a 'modelos' bonus, or an item of an invoice bonus's list. No FK to
    `productos_erp`: the ERP may hold an item the catalog sync has not brought yet (like
    `pedido_compra_lineas_facturadas`).

    A model may carry its own value (T23a, legacy grouped offsets): `monto_unit` on a 'por_unidad' bonus or
    `porcentaje` on a 'porcentaje' one replaces the bonus's for that model; NULL takes the bonus's.

    On an invoice bonus (sell in factura items) the rows ARE its item list: an invoiced item with no row gets nothing
    (Q4: "Ítem nuevo sin cargar"); a bonus with no rows reaches its whole invoice, as before. Each row is at most one
    of: its own `porcentaje` or `monto_unit` (either kind, whatever the bonus's), a member of a group (`grupo_id`), or
    `sin_descuento`; none of them takes the bonus's value, or nothing when the bonus has none."""

    __tablename__ = "sell_in_bono_items"
    __table_args__ = (
        UniqueConstraint("bono_id", "item_id", name="uq_sell_in_bono_items_bono_item"),
        CheckConstraint("monto_unit IS NULL OR monto_unit > 0", name="ck_sell_in_bono_items_monto_positivo"),
        CheckConstraint(
            "porcentaje IS NULL OR (porcentaje > 0 AND porcentaje <= 100)",
            name="ck_sell_in_bono_items_porcentaje_rango",
        ),
        CheckConstraint(
            "(CASE WHEN monto_unit IS NULL THEN 0 ELSE 1 END) + (CASE WHEN porcentaje IS NULL THEN 0 ELSE 1 END) "
            "+ (CASE WHEN grupo_id IS NULL THEN 0 ELSE 1 END) + (CASE WHEN sin_descuento THEN 1 ELSE 0 END) <= 1",
            name="ck_sell_in_bono_items_un_valor",
        ),
        CheckConstraint("cuota IS NULL OR (grupo_id IS NOT NULL AND cuota >= 0)", name="ck_sell_in_bono_items_cuota"),
        ForeignKeyConstraint(
            ["grupo_id", "bono_id"],
            ["sell_in_bono_grupos.id", "sell_in_bono_grupos.bono_id"],
            ondelete="CASCADE",
            name="fk_sell_in_bono_items_grupo",
        ),
    )

    id = Column(BigInteger, primary_key=True)
    bono_id = Column(BigInteger, ForeignKey("sell_in_bonos_marca.id", ondelete="CASCADE"), nullable=False)
    item_id = Column(Integer, nullable=False, index=True)
    monto_unit = Column(Numeric(18, 2), nullable=True)  # like SellInBonoMarca.monto_unit
    porcentaje = Column(Numeric(7, 4), nullable=True)  # like SellInBonoMarca.porcentaje
    grupo_id = Column(BigInteger, nullable=True, index=True)  # an invoice bonus's group (`SellInBonoGrupo`)
    sin_descuento = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    # A member's fixed share of an `iguales` / `costo` group total, in the bonus's currency, written when the list is
    # saved (`bonos_crud.fijar_cuotas`, today's rule for a total over several products): the reconcile reads it.
    cuota = Column(Numeric(18, 2), nullable=True)


class SellInBonoReparto(Base):
    """A product's fixed share of a `monto_total` bonus split `iguales` or `costo` (tactical monto total S4), ARS,
    written when the bonus is loaded or edited (`bonos_crud`); the shares add up to the total. Its own table, not
    `sell_in_bono_items`: those rows ARE a 'modelos' bonus's scope. No FK to `productos_erp`, like the items."""

    __tablename__ = "sell_in_bono_repartos"
    __table_args__ = (
        UniqueConstraint("bono_id", "item_id", name="uq_sell_in_bono_repartos_bono_item"),
        CheckConstraint("monto > 0", name="ck_sell_in_bono_repartos_monto_positivo"),
    )

    id = Column(BigInteger, primary_key=True)
    bono_id = Column(BigInteger, ForeignKey("sell_in_bonos_marca.id", ondelete="CASCADE"), nullable=False)
    item_id = Column(Integer, nullable=False)
    monto = Column(Numeric(18, 2), nullable=False)


class SellInBonoDirty(Base):
    """What the `sell_in.bono` worker must reconcile: a bonus (`tipo = 'bono'`, `ref` = its id) or a
    Compras operation (`tipo = 'pedido'`, `ref` = `pedidos_compra.id`). Filled by row triggers
    (`app.services.sell_in.bono_queue`); a new change re-queues a row in place (attempts reset)."""

    __tablename__ = "sell_in_bono_dirty"
    __table_args__ = (CheckConstraint("tipo IN ('bono', 'pedido')", name="ck_sell_in_bono_dirty_tipo"),)

    tipo = Column(String(8), primary_key=True)
    ref = Column(BigInteger, primary_key=True, autoincrement=False)
    enqueued_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    attempts = Column(Integer, nullable=False, server_default=text("0"))
    last_error = Column(Text, nullable=True)


class SellInCompra(Base):
    __tablename__ = "sell_in_compras"
    __table_args__ = (
        CheckConstraint("origen IN ('manual', 'bono_marca')", name="ck_sell_in_compras_origen"),
        CheckConstraint(
            "(origen = 'manual' AND bono_id IS NULL AND bono_pedido_id IS NULL) "
            "OR (origen = 'bono_marca' AND bono_id IS NOT NULL)",
            name="ck_sell_in_compras_origen_bono",
        ),
        # One generated purchase per (bonus, operation). An operation deleted later leaves
        # `bono_pedido_id` NULL (the worker voids that orphan), so NULLs never collide.
        Index(
            "uq_sell_in_compras_bono_pedido",
            "bono_id",
            "bono_pedido_id",
            unique=True,
            postgresql_where=text("bono_id IS NOT NULL"),
            sqlite_where=text("bono_id IS NOT NULL"),
        ),
        CheckConstraint("cuenta_desde IN ('compra', 'ingreso')", name="ck_sell_in_compras_cuenta_desde"),
        CheckConstraint(
            "cuenta_desde <> 'ingreso' OR fecha_ingreso IS NOT NULL", name="ck_sell_in_compras_ingreso_con_fecha"
        ),
        CheckConstraint("moneda IN ('ARS', 'USD')", name="ck_sell_in_compras_moneda"),
        CheckConstraint("monto_total > 0", name="ck_sell_in_compras_monto_positivo"),
        CheckConstraint("moneda <> 'USD' OR tipo_cambio IS NOT NULL", name="ck_sell_in_compras_usd_con_tc"),
        CheckConstraint("tipo_cambio IS NULL OR tipo_cambio > 0", name="ck_sell_in_compras_tc_positivo"),
        CheckConstraint("formula IN ('proporcional', 'por_unidad', 'manual')", name="ck_sell_in_compras_formula"),
        CheckConstraint(ESTADO_LINEA, name="ck_sell_in_compras_estado"),
        CheckConstraint("tipo IN ('monto', 'porcentaje')", name="ck_sell_in_compras_tipo"),
        CheckConstraint(
            "(tipo = 'monto' AND porcentaje IS NULL) "
            "OR (tipo = 'porcentaje' AND porcentaje IS NOT NULL AND porcentaje > 0 AND porcentaje <= 100)",
            name="ck_sell_in_compras_porcentaje_segun_tipo",
        ),
        Index("ix_sell_in_compras_tactical_id", "tactical_id"),
        CheckConstraint(TACTICAL_LINEA, name="ck_sell_in_compras_tactical_linea"),
    )

    id = Column(BigInteger, primary_key=True)
    proveedor_id = Column(Integer, ForeignKey("proveedores.id", ondelete="RESTRICT"), nullable=True, index=True)
    fecha_compra = Column(Date, nullable=False)
    fecha_ingreso = Column(Date, nullable=True)
    # Which date starts counting units: the purchase date (default) or the goods receipt.
    cuenta_desde = Column(String(16), nullable=False, default="compra", server_default="compra")
    moneda = Column(String(3), nullable=False)
    monto_total = Column(Numeric(18, 2), nullable=False)
    # 'monto' (a fixed amount) or 'porcentaje' (a % of the invoiced net); `monto_total` is set either way.
    tipo = Column(String(16), nullable=False, default="monto", server_default="monto")
    porcentaje = Column(Numeric(7, 4), nullable=True)
    tipo_cambio = Column(Numeric(18, 6), nullable=True)
    formula = Column(String(16), nullable=False, default="proporcional", server_default="proporcional")
    estado = Column(String(16), nullable=False, default="activa", server_default="activa")
    descripcion = Column(Text, nullable=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    # 'manual' (loaded by an operator) or 'bono_marca' (generated by the `sell_in.bono` worker).
    origen = Column(String(16), nullable=False, default="manual", server_default="manual")
    bono_id = Column(BigInteger, ForeignKey("sell_in_bonos_marca.id", ondelete="RESTRICT"), nullable=True)
    # The operation a generated purchase belongs to (also linked in `sell_in_compra_pedidos`).
    bono_pedido_id = Column(BigInteger, ForeignKey("pedidos_compra.id", ondelete="SET NULL"), nullable=True)
    # The tactical whose line it is (tacticals T1: an invoice's fixed total); NULL for one loaded on its own.
    tactical_id = Column(
        BigInteger,
        ForeignKey("tacticals.id", ondelete="RESTRICT", name="fk_sell_in_compras_tactical_id"),
        nullable=True,
    )
    tactical_linea = Column(SmallInteger, nullable=True)  # its 1-based line in the tactical; NULL without one
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # Also kept current by the `sell_in_compras_updated_at` trigger, so raw SQL updates refresh it too.
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class SellInCompraPedido(Base):
    """Links a sell-in purchase to one Compras operation (`pedidos_compra`).

    A purchase can link several operations (same supplier and currency, checked
    by the service), and one operation can serve several purchases, so there is
    no unique on `pedido_compra_id` alone. It is the only source of a purchase's
    operations: the old `sell_in_compras.pedido_compra_id` column was dropped
    (20261217). Deleting an
    operation removes its link only; the purchase keeps its items.
    """

    __tablename__ = "sell_in_compra_pedidos"
    __table_args__ = (
        UniqueConstraint("compra_id", "pedido_compra_id", name="uq_sell_in_compra_pedidos_compra_pedido"),
        Index("ix_sell_in_compra_pedidos_pedido_compra_id", "pedido_compra_id"),
    )

    id = Column(BigInteger, primary_key=True)
    compra_id = Column(BigInteger, ForeignKey("sell_in_compras.id", ondelete="CASCADE"), nullable=False)
    pedido_compra_id = Column(BigInteger, ForeignKey("pedidos_compra.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SellInCompraItem(Base):
    __tablename__ = "sell_in_compra_items"
    __table_args__ = (
        UniqueConstraint("compra_id", "item_id", name="uq_sell_in_compra_items_compra_item"),
        CheckConstraint("cantidad > 0", name="ck_sell_in_compra_items_cantidad_positiva"),
        CheckConstraint("monto_asignado >= 0", name="ck_sell_in_compra_items_monto_no_negativo"),
        CheckConstraint("costo_base_unit >= 0", name="ck_sell_in_compra_items_costo_no_negativo"),
        CheckConstraint("porcentaje IS NULL OR porcentaje >= 0", name="ck_sell_in_compra_items_porcentaje"),
    )

    id = Column(BigInteger, primary_key=True)
    compra_id = Column(BigInteger, ForeignKey("sell_in_compras.id", ondelete="CASCADE"), nullable=False)
    item_id = Column(Integer, ForeignKey("productos_erp.item_id"), nullable=False, index=True)
    cantidad = Column(Integer, nullable=False)
    # Plain unit cost frozen when the purchase is loaded, in the purchase currency.
    costo_base_unit = Column(Numeric(18, 6), nullable=False)
    monto_asignado = Column(Numeric(18, 2), nullable=False)
    # The item's effective % of its invoiced net, written by the `sell_in.bono` worker on every line it generates (sell
    # in factura items): its own % for a % item, else `monto_asignado / (cantidad x costo_base_unit) x 100`. Costo SI
    # reads it first (`costo_si.fuentes.sell_ins_compras`); NULL (manual purchases, rows written before) keeps the
    # purchase-level reading.
    porcentaje = Column(Numeric(7, 4), nullable=True)


class SellInConsumo(Base):
    """Units of one sale that took part of a sell in. The source is a purchase line (`compra_item_id`) or, for a
    manual block, its cost-mode row (`modo_id`): exactly one. A consumption may be negative only on a product with a
    manual cost mode (a typed cost above the product's frozen cost raises the sale's cost, and a later pool hands that
    on to purchase lines): the `trg_sell_in_consumos_signo` migration trigger refuses it elsewhere. Another migration
    trigger refuses a `modo_id` that is not a `manual` row of the same product."""

    __tablename__ = "sell_in_consumos"
    __table_args__ = (
        UniqueConstraint("canal", "venta_ref", "compra_item_id", name="uq_sell_in_consumos_canal_venta_item"),
        CheckConstraint("canal IN ('ml', 'fuera', 'tn')", name="ck_sell_in_consumos_canal"),
        CheckConstraint("unidades > 0", name="ck_sell_in_consumos_unidades_positivas"),
        CheckConstraint("(compra_item_id IS NULL) <> (modo_id IS NULL)", name="ck_sell_in_consumos_origen"),
        Index("ix_sell_in_consumos_item_fecha", "item_id", "fecha_venta"),
        Index("ix_sell_in_consumos_compra_item_id", "compra_item_id"),
        Index("ix_sell_in_consumos_modo_id", "modo_id"),
        Index(
            "uq_sell_in_consumos_canal_venta_modo",
            "canal",
            "venta_ref",
            "modo_id",
            unique=True,
            postgresql_where=text("modo_id IS NOT NULL"),
        ),
    )

    id = Column(BigInteger, primary_key=True)
    compra_item_id = Column(BigInteger, ForeignKey("sell_in_compra_items.id", ondelete="CASCADE"), nullable=True)
    modo_id = Column(BigInteger, ForeignKey("sell_in_modos_producto.id", ondelete="RESTRICT"), nullable=True)
    canal = Column(String(8), nullable=False)
    venta_ref = Column(BigInteger, nullable=False)  # no FK: see module docstring
    item_id = Column(Integer, nullable=False)  # copy of the line's item, for lookups by product
    fecha_venta = Column(Date, nullable=False)
    unidades = Column(Integer, nullable=False)
    descuento_ars = Column(Numeric(18, 2), nullable=False)


class SellInModoProducto(Base):
    """One change of a product's sell-in cost mode, from `desde` on (append-only: migration triggers refuse
    UPDATE, DELETE and TRUNCATE). No row means FIFO. The governing row of a sale is the latest with
    `desde <= sale date` (ties: the higher `id`). A `manual` row carries the typed quantity and unit cost and the
    product's cost frozen when it was saved; the other modes carry none. `origen = 'carga'`: made from a sell-in
    load, which `compra_id` names."""

    __tablename__ = "sell_in_modos_producto"
    __table_args__ = (
        CheckConstraint("modo IN ('fifo', 'ponderado', 'ultimo', 'manual')", name="ck_sell_in_modos_producto_modo"),
        CheckConstraint("origen IN ('visor', 'carga')", name="ck_sell_in_modos_producto_origen"),
        CheckConstraint(
            "(modo = 'manual' AND COALESCE(cantidad > 0 AND costo_unit > 0 AND costo_base_unit >= 0, false)) "
            "OR (modo <> 'manual' AND cantidad IS NULL AND costo_unit IS NULL AND costo_base_unit IS NULL)",
            name="ck_sell_in_modos_producto_manual",
        ),
        CheckConstraint("(origen = 'carga') = (compra_id IS NOT NULL)", name="ck_sell_in_modos_producto_compra"),
        Index("ix_sell_in_modos_producto_item_desde", "item_id", "desde", "id"),
        Index("ix_sell_in_modos_producto_compra_id", "compra_id", postgresql_where=text("compra_id IS NOT NULL")),
        Index("ix_sell_in_modos_producto_usuario_id", "usuario_id"),
    )

    id = Column(BigInteger, primary_key=True)
    item_id = Column(Integer, ForeignKey("productos_erp.item_id"), nullable=False)
    modo = Column(String(10), nullable=False)
    desde = Column(Date, nullable=False)
    cantidad = Column(Integer, nullable=True)
    costo_unit = Column(Numeric(18, 6), nullable=True)
    costo_base_unit = Column(Numeric(18, 6), nullable=True)
    origen = Column(String(8), nullable=False, server_default=text("'visor'"))
    compra_id = Column(BigInteger, ForeignKey("sell_in_compras.id", ondelete="RESTRICT"), nullable=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SellInBonoConsumo(Base):
    """The ARS discount one sale got from a 'costo_venta' bonus (T25): a % of the cost recorded on the sale, with no
    purchase line, so it cannot live in `sell_in_consumos`. One row per (bonus, channel, sale); `venta_ref` is the
    same sale reference as `SellInConsumo` (no FK)."""

    __tablename__ = "sell_in_bono_consumos"
    __table_args__ = (
        UniqueConstraint(
            "bono_id", "canal", "venta_ref", "item_id", name="uq_sell_in_bono_consumos_bono_canal_venta_item"
        ),
        CheckConstraint("canal IN ('ml', 'fuera', 'tn')", name="ck_sell_in_bono_consumos_canal"),
        CheckConstraint("unidades > 0", name="ck_sell_in_bono_consumos_unidades_positivas"),
        CheckConstraint("descuento_ars >= 0", name="ck_sell_in_bono_consumos_descuento_no_negativo"),
        # A USD bonus's row keeps its USD amount and the rate it converts at; an ARS bonus's has neither.
        CheckConstraint("(monto_usd IS NULL) = (tc_venta IS NULL)", name="ck_sell_in_bono_consumos_usd"),
        CheckConstraint("tc_venta IS NULL OR tc_venta > 0", name="ck_sell_in_bono_consumos_tc_positivo"),
        Index("ix_sell_in_bono_consumos_canal_venta", "canal", "venta_ref"),
        Index("ix_sell_in_bono_consumos_item_fecha", "item_id", "fecha_venta"),
    )

    id = Column(BigInteger, primary_key=True)
    bono_id = Column(
        BigInteger,
        ForeignKey("sell_in_bonos_marca.id", ondelete="CASCADE", name="fk_sell_in_bono_consumos_bono_id"),
        nullable=False,
    )
    canal = Column(String(8), nullable=False)
    venta_ref = Column(BigInteger, nullable=False)  # no FK: see `SellInConsumo`
    item_id = Column(Integer, nullable=False)
    fecha_venta = Column(Date, nullable=False)
    unidades = Column(Integer, nullable=False)
    descuento_ars = Column(Numeric(18, 2), nullable=False)
    # USD bonus only (tactical sell in USD): the row's USD amount and the rate (ARS per USD) it converts at now;
    # `descuento_ars` is `monto_usd * tc_venta` rounded to cents, like sell out's rows.
    monto_usd = Column(Numeric(18, 2), nullable=True)
    tc_venta = Column(Numeric(18, 6), nullable=True)
