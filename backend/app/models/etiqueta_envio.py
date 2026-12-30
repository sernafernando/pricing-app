from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from app.core.database import Base


class EtiquetaEnvio(Base):
    """
    Etiquetas de envío — tanto las importadas desde ZPL de MercadoEnvíos
    como las creadas manualmente para envíos fuera de ML.

    Envíos ML:
      shipping_id viene del QR de la etiqueta y se cruza con
      tb_mercadolibre_orders_shipping.mlshippingid para obtener
      datos del envío (destinatario, dirección, CP, etc.)

    Envíos manuales (es_manual=True):
      shipping_id se genera como "MAN_{timestamp}_{seq}". Los datos de
      dirección, receptor y estado se guardan en los campos manual_*.
      No tienen registro en tb_mercadolibre_orders_shipping.

    Las queries del listado usan COALESCE(manual_*, ml_shipping_*)
    para que ambos tipos de etiqueta se muestren igual.

    El campo fecha_envio es la fecha programada del envío y es EDITABLE
    por si se reprograma (ej: "lo llevamos mañana en vez de hoy").

    Pistoleado: operador escanea QR de etiqueta → se graban pistoleado_at,
    pistoleado_caja y pistoleado_operador_id. Validaciones de duplicado y logística.
    """

    __tablename__ = "etiquetas_envio"

    id = Column(Integer, primary_key=True, index=True)
    shipping_id = Column(String(50), unique=True, nullable=False, index=True)
    sender_id = Column(BigInteger, nullable=True)
    hash_code = Column(Text, nullable=True)
    nombre_archivo = Column(String(255), nullable=True)  # De qué archivo .zip/.txt vino
    upload_batch_id = Column(UUID(as_uuid=True), nullable=True, index=True)

    fecha_envio = Column(Date, nullable=False)  # Fecha programada del envío (editable)
    logistica_id = Column(Integer, ForeignKey("logisticas.id"), nullable=True)
    transporte_id = Column(Integer, ForeignKey("transportes.id"), nullable=True)

    # Costo manual — override del costo calculado por logistica_costo_cordon.
    # Si no es NULL, prevalece sobre el costo automático.
    costo_override = Column(Numeric(12, 2), nullable=True)

    # ── Envío manual (sin ML) ────────────────────────────────────
    # Cuando es_manual=True, los datos de dirección/receptor/estado
    # viven acá en vez de en tb_mercadolibre_orders_shipping.
    es_manual = Column(Boolean, server_default="false", nullable=False)
    manual_receiver_name = Column(String(500), nullable=True)  # Destinatario
    manual_street_name = Column(String(500), nullable=True)  # Calle
    manual_street_number = Column(String(50), nullable=True)  # Número
    manual_zip_code = Column(String(50), nullable=True)  # Código postal
    manual_city_name = Column(String(500), nullable=True)  # Ciudad
    manual_status = Column(String(50), nullable=True)  # ready_to_ship, shipped, delivered
    manual_cust_id = Column(Integer, nullable=True)  # Cliente del ERP (tb_customer.cust_id)
    manual_bra_id = Column(Integer, nullable=True)  # Sucursal (tb_branch.bra_id)
    manual_soh_id = Column(BigInteger, nullable=True)  # N° pedido ERP (PK con comp_id+bra_id)
    manual_comment = Column(Text, nullable=True)  # Observaciones
    manual_phone = Column(String(100), nullable=True)  # Teléfono del destinatario
    manual_deposito_mensaje = Column(Text, nullable=True)  # Nota interna para depósito (NO se imprime en la etiqueta)

    # The venta por fuera of Pricing it was loaded from (`services/sale_shipments`).
    sale_order_id = Column(Integer, ForeignKey("ventas_pedidos.id", ondelete="RESTRICT"), nullable=True)

    # Datos enriquecidos del ML webhook (background enrichment post-upload)
    latitud = Column(Float, nullable=True)
    longitud = Column(Float, nullable=True)
    direccion_completa = Column(String(500), nullable=True)
    direccion_comentario = Column(String(500), nullable=True)  # "Puerta negra", "Timbre 3B", etc.
    es_outlet = Column(Boolean, server_default="false", nullable=False)  # Título de item contiene "outlet"
    es_turbo = Column(Boolean, server_default="false", nullable=False)  # mlshipping_method_id == "515282"
    es_lluvia = Column(Boolean, server_default="false", nullable=False)  # Lluvia offset — aplica recargo sobre turbo
    ml_date_delivered = Column(
        DateTime(timezone=True), nullable=True
    )  # Fecha real de entrega (de ml_previews.extra_data)

    # Creado por usuario del sistema (cuando se crea desde Pedidos Pendientes)
    creado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)

    # ── Flag de envío (mal pasado, cancelado, etc.) ──────────────
    # Cuando flag_envio IS NOT NULL, el envío se muestra con badge
    # visual y se excluye del conteo operativo por defecto.
    # Valores posibles: "mal_pasado", "envio_cancelado", "duplicado", "otro"
    flag_envio = Column(String(50), nullable=True, index=True)
    flag_envio_motivo = Column(Text, nullable=True)  # Observación libre (tooltip)
    flag_envio_at = Column(DateTime(timezone=True), nullable=True)
    flag_envio_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)

    # ── Retornado (paquete devuelto físicamente a la oficina) ────
    # Independiente de flags: un envío puede estar flaggeado Y retornado.
    # Se marca desde Seguimiento Envíos (EnviosVistaFlag) con operación bulk.
    retornado = Column(Boolean, nullable=True, index=True)
    retornado_at = Column(DateTime(timezone=True), nullable=True)
    retornado_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)

    # ── Cancelled Flex sale: did they go to the buyer's home? ────
    # What a PERSON decided. NULL = nobody did, and ML's own visit rules
    # (`services/ml_ventas_desglose/flex_cancelado.py`); never a copy of it.
    visita_cobrada = Column(Boolean, nullable=True)
    visita_cobrada_at = Column(DateTime(timezone=True), nullable=True)
    visita_cobrada_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)

    # Bultos — para tracking de pistoleado por bulto
    total_bultos = Column(Integer, nullable=True)  # Cantidad de bultos del envío
    pistoleado_bultos = Column(
        Text, nullable=True
    )  # JSON array: [{"bulto":1,"at":"...","caja":"...","operador_id":7}, ...]

    # Pistoleado — escaneo de paquetes con asignación a cajas
    pistoleado_at = Column(DateTime(timezone=True), nullable=True)
    pistoleado_caja = Column(String(50), nullable=True)
    pistoleado_operador_id = Column(Integer, ForeignKey("operadores.id"), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Módulo compras v1 - retiro proveedor
    tipo_envio = Column(
        String(24),
        nullable=False,
        default="cliente",
        server_default="cliente",
    )
    proveedor_id = Column(
        Integer,
        ForeignKey("proveedores.id", ondelete="RESTRICT"),
        nullable=True,
    )
    proveedor_direccion_id = Column(
        Integer,
        ForeignKey("proveedor_direcciones.id", ondelete="RESTRICT"),
        nullable=True,
    )
    pedido_compra_id = Column(
        BigInteger,
        ForeignKey("pedidos_compra.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # Relationships
    logistica = relationship("Logistica", lazy="joined")
    transporte = relationship("Transporte", lazy="joined")
    pistoleado_operador = relationship("Operador", lazy="joined")
    creado_por_usuario = relationship("Usuario", foreign_keys=[creado_por_usuario_id], lazy="joined")
    flag_envio_usuario = relationship("Usuario", foreign_keys=[flag_envio_usuario_id], lazy="joined")
    proveedor = relationship("Proveedor", foreign_keys=[proveedor_id])
    proveedor_direccion = relationship("ProveedorDireccion", foreign_keys=[proveedor_direccion_id])
    pedido_compra = relationship("PedidoCompra", foreign_keys=[pedido_compra_id])

    __table_args__ = (
        Index("idx_etiquetas_envio_fecha", "fecha_envio"),
        Index("idx_etiquetas_envio_logistica", "logistica_id"),
        Index("idx_etiquetas_envio_transporte", "transporte_id"),
        Index("idx_etiquetas_pistoleado_operador", "pistoleado_operador_id"),
        Index("idx_etiquetas_envio_es_manual", "es_manual"),
        Index("idx_etiquetas_envio_flag", "flag_envio"),
        Index(
            "ix_etiquetas_envio_pedido",
            "pedido_compra_id",
            postgresql_where="pedido_compra_id IS NOT NULL",
        ),
        Index(
            "ix_etiquetas_envio_sale_order_id",
            "sale_order_id",
            postgresql_where="sale_order_id IS NOT NULL",
        ),
        CheckConstraint(
            "tipo_envio IN ('cliente','retiro_proveedor')",
            name="ck_etiqueta_envio_tipo_envio",
        ),
        CheckConstraint(
            "(tipo_envio = 'cliente' "
            "AND proveedor_id IS NULL "
            "AND proveedor_direccion_id IS NULL "
            "AND pedido_compra_id IS NULL) "
            "OR (tipo_envio = 'retiro_proveedor' "
            "AND proveedor_id IS NOT NULL "
            "AND pedido_compra_id IS NOT NULL)",
            name="chk_etiqueta_envio_tipo_coherencia",
        ),
    )

    def __repr__(self) -> str:
        return f"<EtiquetaEnvio(shipping_id={self.shipping_id}, fecha={self.fecha_envio}, manual={self.es_manual})>"
