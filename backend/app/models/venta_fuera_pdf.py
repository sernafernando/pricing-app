"""Ventas por fuera loaded from GBP's PDF reports.

The detailed report ("Reporte de Ventas Detalladas") creates the operations: one row per document in
`ventas_fuera_operaciones` and one per line in `ventas_fuera_operacion_lineas`. Metrics, offsets and sell in / sell
out of ventas por fuera read only these tables, never the GBP sync (`ventas_fuera_ml_metricas`). Each upload is kept
in `ventas_fuera_pdf_cargas`; the last upload of a company, salesperson and date range replaces what was loaded for
them.
"""

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func, text

from app.core.database import Base

MONTO = Numeric(18, 2)


class VentaFueraPdfCarga(Base):
    """One upload: the header of the detailed PDF (company, salesperson filter, range) and its cross-check warnings."""

    __tablename__ = "ventas_fuera_pdf_cargas"

    id = Column(Integer, primary_key=True)
    empresa = Column(String(200), nullable=False)
    # The PDF's "Vendedor" parameter; NULL when the report covers every salesperson ("Todos").
    vendedor = Column(String(200), nullable=True)
    desde = Column(Date, nullable=False)
    hasta = Column(Date, nullable=False)
    # NULL when only the summary was uploaded.
    archivo_detallado = Column(String(255), nullable=True)
    archivo_resumen = Column(String(255), nullable=True)
    documentos = Column(Integer, nullable=False)
    reemplazados = Column(Integer, nullable=False)
    avisos = Column(JSON, nullable=False, default=list)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    # The upload's result for the history (migration 20261119_ventas_fuera_pdf_cargas_detalle): NULL on uploads made
    # before it. `vendedores` = the salespeople imported (owner L22: the user picks them).
    vendedores = Column(JSON, nullable=True)
    lineas = Column(Integer, nullable=True)
    unidades = Column(MONTO, nullable=True)
    total_lineas = Column(MONTO, nullable=True)
    # DEPRECATED: a snapshot taken at upload time that goes stale once a line is fixed by hand or by a mapping.
    # Nothing reads them: Sin producto is computed live from `ventas_fuera_operacion_lineas.item_id`
    # (`carga.listar_cargas`, `carga._sin_producto`, `ml_daily_metrics.fuera`). Kept only to avoid a migration.
    sin_producto_lineas = Column(Integer, nullable=True)
    sin_producto_monto = Column(MONTO, nullable=True)
    recargo_financiero = Column(MONTO, nullable=True)
    # [{"tipo": "Fc", "letra": "A", "cantidad": 3}]
    documentos_por_tipo = Column(JSON, nullable=True)
    # The summary cross-check as the upload left it (`carga.Control`) and its status: ok | avisos | sin_resumen |
    # sin_detallada.
    control = Column(JSON, nullable=True)
    control_estado = Column(String(20), nullable=True)
    # When the newest upload whose documents this one replaced was made (NULL: it replaced none).
    carga_anterior_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_ventas_fuera_pdf_cargas_empresa_desde", "empresa", "desde"),)


class VentaFueraPdfAlcance(Base):
    """A load scope: company + salesperson filter (NULL = "Todos") + exact date range. It records the last upload of
    each report and what of it no report of the other kind covers yet, so the view can mark "falta el resumen" or
    "falta el detallado" (owner, L8) only for those salespeople and dates (owner, L11: "que cubra por partes"). A
    summary uploaded alone is kept here as control and creates no operations."""

    __tablename__ = "ventas_fuera_pdf_alcances"

    id = Column(Integer, primary_key=True)
    empresa = Column(String(200), nullable=False)
    vendedor = Column(String(200), nullable=True)
    desde = Column(Date, nullable=False)
    hasta = Column(Date, nullable=False)
    detallada_carga_id = Column(Integer, ForeignKey("ventas_fuera_pdf_cargas.id"), nullable=True)
    resumen_carga_id = Column(Integer, ForeignKey("ventas_fuera_pdf_cargas.id"), nullable=True)
    resumen_con_impuestos = Column(Boolean, nullable=True)
    # [{"reporte": "detallada" | "resumen", "vendedor": str | None, "desde": "YYYY-MM-DD", "hasta": "YYYY-MM-DD"}]
    faltantes = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    avisos = Column(JSON, nullable=False, default=list)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    documentos_resumen = relationship(
        "VentaFueraPdfResumenDocumento", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        # One scope per company, salesperson and range; "Todos" (NULL) is a salesperson value of its own.
        Index(
            "uq_ventas_fuera_pdf_alcances_scope",
            "empresa",
            func.coalesce(vendedor, ""),
            "desde",
            "hasta",
            unique=True,
        ),
    )

    @property
    def falta_detallada(self) -> bool:
        return any(f["reporte"] == "detallada" for f in self.faltantes or [])

    @property
    def falta_resumen(self) -> bool:
        return any(f["reporte"] == "resumen" for f in self.faltantes or [])


class VentaFueraPdfResumenDocumento(Base):
    """A document of the last summary report of a scope, kept to cross-check a detailed report uploaded later."""

    __tablename__ = "ventas_fuera_pdf_resumen_documentos"

    id = Column(Integer, primary_key=True)
    alcance_id = Column(
        Integer, ForeignKey("ventas_fuera_pdf_alcances.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cliente_codigo = Column(String(50), nullable=True)
    cliente = Column(String(255), nullable=False)
    tipo = Column(String(2), nullable=False)
    letra = Column(String(1), nullable=False)
    punto_venta = Column(Integer, nullable=False)
    numero = Column(Integer, nullable=False)
    fecha = Column(Date, nullable=False)
    fecha_vencimiento = Column(Date, nullable=True)
    vendedor = Column(String(100), nullable=False)
    condicion_venta = Column(String(100), nullable=False)
    importe = Column(MONTO, nullable=False)
    saldo = Column(MONTO, nullable=False)

    @property
    def clave(self) -> tuple[str, str, int, int]:
        return (self.tipo, self.letra, self.punto_venta, self.numero)


class VentaFueraOperacion(Base):
    """A por fuera document. Amounts keep GBP's sign: credit notes (Nc) are negative.

    `origen` 'pdf': created by a detailed report upload (`carga_id`). `origen` 'gbp': loaded live from the GBP mirror
    (`ct_transaction`, `app.services.ventas_fuera_gbp.operaciones`, live-GBP study §10 slice 3), with no upload; a PDF
    upload never replaces nor duplicates one (`app.services.ventas_fuera_gbp.vigencia`). `origen` 'pricing': issued from
    a sale loaded in Pricing (`app.services.sale_operations`)."""

    __tablename__ = "ventas_fuera_operaciones"

    id = Column(Integer, primary_key=True)
    carga_id = Column(Integer, ForeignKey("ventas_fuera_pdf_cargas.id"), nullable=True, index=True)
    origen = Column(String(10), nullable=False, default="pdf", server_default="pdf")
    ct_transaction = Column(BigInteger, nullable=True)
    # A label, never part of the document's identity (incident 11/12: the same invoices under two labels counted
    # twice). The identity is (tipo, letra, punto_venta, numero); one operation per origin holds it.
    empresa = Column(String(200), nullable=False)
    # As printed on the document (GBP cuts it to 12 characters, e.g. "Carla Ejempl").
    vendedor = Column(String(100), nullable=False)
    # GBP's seller (`tb_salesman.sm_id`) of a GBP operation; NULL on PDF ones. Métricas and the list group sellers by
    # it (`ventas_fuera_gbp.vendedores`), so a PDF's cut name and GBP's full one are one seller.
    sm_id = Column(Integer, nullable=True, index=True)
    cliente = Column(String(255), nullable=False)
    cliente_codigo = Column(String(50), nullable=True)
    tipo = Column(String(2), nullable=False)
    letra = Column(String(1), nullable=False)
    punto_venta = Column(Integer, nullable=False)
    numero = Column(Integer, nullable=False)
    fecha = Column(Date, nullable=False)
    fecha_vencimiento = Column(Date, nullable=True)
    condicion_venta = Column(String(100), nullable=True)
    # Header "Importe" of the detailed report: lines plus VAT (plus the cheque surcharge).
    importe = Column(MONTO, nullable=False)
    saldo = Column(MONTO, nullable=False)
    # Sum of the lines' "Precio" (without VAT): the sale.
    total_lineas = Column(MONTO, nullable=False)
    # "Importe" of the summary report (without VAT, cheque surcharge included); NULL without a summary.
    importe_resumen = Column(MONTO, nullable=True)
    # 4% financing surcharge of "CHEQUE 30 D" documents: not a sale, kept apart.
    recargo_financiero = Column(MONTO, nullable=False, default=0)
    # An invoice that repeats a Mercado Libre sale already invoiced and credited (`ventas_fuera_gbp.ml_reinvoices`):
    # {"orders": [order ids], "invoice": ct, "note": ct, "doubt": why a person has to decide, or null}.
    ml_reinvoice = Column(JSONB(none_as_null=True), nullable=True)
    # Mercado Libre counts that sale now: this invoice does not add, in any reader (`vigencia.cuenta_en_metricas`).
    counted_in_ml = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    lineas = relationship(
        "VentaFueraOperacionLinea",
        back_populates="operacion",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="VentaFueraOperacionLinea.renglon",
    )

    __table_args__ = (
        # Migration 20270125_ventas_fuera_doc_identidad: no empresa in the key; a PDF control operation and the GBP one
        # of the same document coexist (owner: PDFs are a control source).
        UniqueConstraint("origen", "tipo", "letra", "punto_venta", "numero", name="uq_ventas_fuera_operaciones_doc"),
        Index("ix_ventas_fuera_operaciones_empresa_fecha", "empresa", "fecha"),
        Index(
            "uq_ventas_fuera_operaciones_ct",
            "ct_transaction",
            unique=True,
            postgresql_where=text("ct_transaction IS NOT NULL"),
        ),
    )


class VentaFueraOperacionLinea(Base):
    """A line of a document. `precio`, `precio_costo` and `precio_costo_pp` are line totals without VAT.

    `precio_costo` is the Precio Costo the screens use (Costo D = x the factor at the date on top): the ERP cost list of the line's
    product on the sale date (`app.services.ventas_fuera_pdf.costo_erp`, vpf-costo-d-erp L3) or a manual cost; NOT
    the PDF's "Precio Costo" (kept in `precio_costo_pdf`). Rows loaded before vpf-costo-d-erp keep the PDF's until
    recomputed."""

    __tablename__ = "ventas_fuera_operacion_lineas"

    id = Column(Integer, primary_key=True)
    operacion_id = Column(
        Integer, ForeignKey("ventas_fuera_operaciones.id", ondelete="CASCADE"), nullable=False, index=True
    )
    renglon = Column(Integer, nullable=False)
    # EAN = productos_erp.codigo; NULL on manual lines ("Servicio Tecnico (Manual)").
    codigo = Column(String(100), nullable=True, index=True)
    # The line's product, set on load by `app.services.ventas_fuera_pdf.resolucion` (code, prefix, remembered mapping)
    # or by a manual fix; NULL "sin producto": such a line never enters offsets, sell in or sell out
    # (`app.services.ventas_fuera_pdf.ventas`).
    item_id = Column(Integer, nullable=True, index=True)
    articulo = Column(String(255), nullable=False)
    cantidad = Column(MONTO, nullable=False)
    moneda = Column(String(3), nullable=False)
    precio = Column(MONTO, nullable=False)
    precio_costo = Column(MONTO, nullable=False)
    precio_costo_pp = Column(MONTO, nullable=False)
    # The PDF's "Precio Costo", only as a reference: `precio_costo` comes from the ERP cost list or a manual cost
    # (`VentaFueraLineaOverride.costo_unitario`); this keeps what the PDF said (migration
    # 20261120_vpf_operaciones_overrides; NULL only on rows loaded before it and not backfilled).
    precio_costo_pdf = Column(MONTO, nullable=True)
    # How `item_id` was found: 'codigo' | 'prefijo' | 'mapeo' | 'manual' (`app.services.ventas_fuera_pdf.resolucion`;
    # a GBP line's own item counts as 'codigo'); NULL = sin producto.
    item_origen = Column(String(20), nullable=True)
    # The manual fix of this line: NULL (none), 'aplicado' (applied) or 'revisar' (the PDF line changed since it was
    # made: not applied, waiting for review).
    override_estado = Column(String(20), nullable=True)
    # The GBP line of a GBP-origin operation (for a combo, the combo's own line); NULL on PDF lines.
    it_transaction = Column(BigInteger, nullable=True)

    operacion = relationship("VentaFueraOperacion", back_populates="lineas")

    __table_args__ = (
        Index(
            "uq_ventas_fuera_operacion_lineas_it",
            "it_transaction",
            unique=True,
            postgresql_where=text("it_transaction IS NOT NULL"),
        ),
    )


class VentaFueraLineaOverride(Base):
    """A manual fix of a PDF line (owner L2: "hay que hacerle que se persista la data si cargan de nuevo un pdf que
    sobreescriba la venta"). Keyed by the document's natural key + `renglon`, apart from the replaceable PDF rows, so a
    re-upload never deletes it: when the new line's snapshot (codigo, articulo, cantidad, precio) is the same it is
    applied again, otherwise it is kept with `estado` 'revisar' and not applied."""

    __tablename__ = "ventas_fuera_linea_overrides"

    id = Column(Integer, primary_key=True)
    # The operation of the document the fix belongs to: 'pdf' or 'gbp' (migration 20270125_ventas_fuera_doc_identidad).
    # The live load carries a PDF line's fix to its GBP line by re-keying it ('gbp', the GBP empresa and renglon).
    origen = Column(String(10), nullable=False, default="pdf", server_default="pdf")
    empresa = Column(String(200), nullable=False)
    tipo = Column(String(2), nullable=False)
    letra = Column(String(1), nullable=False)
    punto_venta = Column(Integer, nullable=False)
    numero = Column(Integer, nullable=False)
    renglon = Column(Integer, nullable=False)
    # The product assigned by hand (NULL: automatic resolution).
    item_id = Column(Integer, nullable=True)
    # ARS per unit as ModalEditarCosto sends it (typed x (1 + the optional %), owner L4); the line's precio_costo
    # becomes costo_unitario x cantidad and Costo D (x the factor at the date, `app.services.costo_d`) applies on top. NULL: the PDF's cost.
    # Six decimals: the modal's unit cost (total / cantidad x (1 + %)) must re-apply to the same line cost after a
    # re-upload; two decimals drift by up to 0.005 per unit.
    costo_unitario = Column(Numeric(18, 6), nullable=True)
    # The line as it was when the fix was made.
    codigo = Column(String(100), nullable=True)
    articulo = Column(String(255), nullable=False)
    cantidad = Column(MONTO, nullable=False)
    precio = Column(MONTO, nullable=False)
    estado = Column(String(20), nullable=False, default="aplicado")
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "origen",
            "empresa",
            "tipo",
            "letra",
            "punto_venta",
            "numero",
            "renglon",
            name="uq_ventas_fuera_linea_overrides_linea",
        ),
    )


class VentaFueraCodigoMapeo(Base):
    """A product remembered for a PDF code (or, for a line without code, its article text): every later upload
    resolves lines with that key to `item_id` (S3: "remember the mapping so the next uploads of that code resolve
    automatically"). `clave` = 'c:' + upper(btrim(codigo)) or 'a:' + upper(btrim(articulo))."""

    __tablename__ = "ventas_fuera_codigo_mapeos"

    id = Column(Integer, primary_key=True)
    clave = Column(String(300), nullable=False, unique=True)
    item_id = Column(Integer, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class VentaFueraGbpRespaldo(Base):
    """A backup `app/scripts/cargar_ventas_fuera_gbp.py --aplicar` stores before loading GBP over the PDF operations:
    the PDF operations of the range, their lines and the manual fixes of their documents (`datos`), written in the
    apply's own transaction. An applied backup nobody restored is also the marker that lets the live load take over a
    PDF operation (`operaciones.tomar_pdf_habilitado`); `--restaurar` puts it back and sets `restaurado_at`."""

    __tablename__ = "ventas_fuera_gbp_respaldos"

    id = Column(Integer, primary_key=True)
    desde = Column(Date, nullable=False)
    hasta = Column(Date, nullable=False)
    datos = Column(JSONB, nullable=False)
    creado_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    aplicado_at = Column(DateTime(timezone=True), nullable=True)
    restaurado_at = Column(DateTime(timezone=True), nullable=True)
