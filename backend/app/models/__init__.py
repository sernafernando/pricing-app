from app.models.publicacion_ml import PublicacionML
from app.models.producto import ProductoERP, ProductoPricing, HistorialPrecio
from app.models.producto_precio_origen import ProductoPrecioOrigen
from app.models.promo_sync_watermark import PromoSyncWatermark
from app.models.promo_price_recompute_queue import PromoPriceRecomputeQueue
from app.models.usuario import Usuario
from app.models.tipo_cambio import TipoCambio
from app.models.subcategoria import Subcategoria
from app.models.comision_config import GrupoComision, SubcategoriaGrupo, ComisionListaGrupo
from app.models.auditoria_precio import AuditoriaPrecio
from app.models.precio_ml import PrecioML
from app.models.auditoria import Auditoria
from app.models.marca_pm import MarcaPM
from app.models.marca_sub_pm import MarcaSubPM
from app.models.ml_pxq_tier import MlPxqTier
from app.models.ml_write_log import MlWriteLog
from app.models.mla_banlist import MLABanlist
from app.models.item_sin_mla_banlist import ItemSinMLABanlist
from app.models.tn_reconcile_banlist import TnReconcileBanlist
from app.models.tn_reconcile_excepcion import TnReconcileExcepcion
from app.models.comparacion_listas_banlist import ComparacionListasBanlist
from app.models.calculo_pricing import CalculoPricing
from app.models.mercadolibre_item_publicado import MercadoLibreItemPublicado
from app.models.ml_publication_snapshot import MLPublicationSnapshot
from app.models.publicacion_repair import PublicacionRepairEvent, PublicacionRepairRun
from app.models.ml_publication_link import MlPublicationLink
from app.models.clasica_auto_delete import ClasicaAutoDeleteOverride, ClasicaAutoDeleteSettings, ClasicaPriceDeletion
from app.models.ml_publicaciones_preset import MlPublicacionesLayout, MlPublicacionesPreset
from app.models.usuario_menu_preferencias import UsuarioMenuPreferencias

from app.models.producto_propio import ProductoPropio
from app.models.miniatura import MiniaturaFoto, MiniaturaLogo
from app.models.producto_spec import ProductoSpec, ProductoSpecValor
from app.models.producto_categoria import ProductoCategoria, ProductoSubcategoria
from app.models.producto_marca import ProductoMarca
from app.models.producto_tn_vinculo import ProductoTnVinculo
from app.models.tienda_nube_producto_texto import TiendaNubeProductoTexto
from app.models.tn_order import TnOrder, TnOrderEvent, TnOrderFulfillment, TnOrderItem
from app.models.cliente_dato_tn import ClienteDatoTn
from app.models.producto_envio_eleccion import ProductoEnvioEleccion
from app.models.ml_item_override import MlItemOverride
from app.models.ml_hay_mejores_criterios import MlHayMejoresCriterios
from app.models.ml_hay_mejores_audit import MlHayMejoresAudit
from app.models.gestion_full_override import GestionFullOverride
from app.models.gestion_full_envio import GestionFullEnvio, GestionFullInboundReceptionOp
from app.models.gestion_full_package import (
    GestionFullPackage,
    GestionFullPackageLine,
    GestionFullQtyExportAudit,
)
from app.models.gestion_full_pm_ready import GestionFullPmReady
from app.models.gestion_full_unidades_caja import GestionFullUnidadesCaja
from app.models.ml_fulfillment_last_inbound import MlFulfillmentLastInbound
from app.models.ml_item_relation import MlItemRelation
from app.models.tb_item_serials import TbItemSerial
from app.models.tb_item_transaction_serials import TbItemTransactionSerial
from app.models.notificacion import Notificacion
from app.models.notificacion_suscripcion import NotificacionSuscripcion
from app.models.tb_customer import TBCustomer
from app.models.tb_branch import TBBranch
from app.models.tb_salesman import TBSalesman
from app.models.tb_document_file import TBDocumentFile
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_tax_number_type import TBTaxNumberType
from app.models.tb_state import TBState
from app.models.tb_item_association import TbItemAssociation
from app.models.tb_price_list_items import TbPriceListItems
from app.models.tb_item_storage import TbItemStorage
from app.models.stock_por_deposito import StockPorDeposito
from app.models.offset_ganancia import OffsetGanancia
from app.models.offset_grupo import OffsetGrupo
from app.models.offset_grupo_filtro import OffsetGrupoFiltro
from app.models.offset_grupo_consumo import OffsetGrupoConsumo, OffsetGrupoResumen
from app.models.offset_individual_consumo import OffsetIndividualConsumo, OffsetIndividualResumen
from app.models.offset_migracion_pendiente import OffsetMigracionPendiente
from app.models.markup_tienda import MarkupTiendaBrand
from app.models.permiso import Permiso, RolPermisoBase, UsuarioPermisoOverride
from app.models.rol import Rol
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.models.pedido_preparacion_cache import PedidoPreparacionCache
from app.models.export_87_snapshot import Export87Snapshot
from app.models.produccion_banlist import ProduccionBanlist, ProduccionPrearmado
from app.models.prearmado import Prearmado, PrearmadoSerial
from app.models.motoquero import Motoquero
from app.models.zona_reparto import ZonaReparto
from app.models.asignacion_turbo import AsignacionTurbo
from app.models.geocoding_cache import GeocodingCache
from app.models.alerta import Alerta, AlertaUsuarioDestinatario, AlertaUsuarioEstado, ConfiguracionAlerta
from app.models.asignacion import Asignacion
from app.models.cuenta_corriente_proveedor import CuentaCorrienteProveedor
from app.models.cuenta_corriente_cliente import CuentaCorrienteCliente
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.logistica import Logistica
from app.models.transporte import Transporte
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_audit import EtiquetaEnvioAudit
from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial
from app.models.operador import Operador
from app.models.operador_config_tab import OperadorConfigTab
from app.models.operador_actividad import OperadorActividad
from app.models.logistica_costo_cordon import LogisticaCostoCordon
from app.models.logistica_cp_apagado import LogisticaCpApagado, LogisticaZonaCambio
from app.models.mercadolibre_user_data import MercadoLibreUserData
from app.models.tb_sale_order_serial import TbSaleOrderSerial
from app.models.tb_storage import TbStorage
from app.models.tb_rma_detail import TbRMADetail
from app.models.tb_rma_header import TbRMAHeader
from app.models.tb_rma_add_items import TbRMAAddItems
from app.models.tb_rma_detail_attrib_history import TbRMADetailAttribHistory
from app.models.tb_rma_supplier_cn_pending import TbRMASupplierCNPending
from app.models.rma_seguimiento_opcion import RmaSeguimientoOpcion
from app.models.rma_caso import RmaCaso
from app.models.rma_caso_item import RmaCasoItem
from app.models.rma_caso_historial import RmaCasoHistorial
from app.models.rma_control_deposito_item import ControlDepoItem
from app.models.rma_claim_ml import RmaClaimML
from app.models.rma_claim_ml_message import RmaClaimMLMessage
from app.models.colecta import Colecta
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfig, PreparacionEtiquetasConfigHistorial
from app.models.preparacion_impresion_lote import PreparacionImpresionLote
from app.models.preparacion_impresion import PreparacionImpresion, PreparacionImpresionEnvio
from app.models.etiqueta_pdf import EtiquetaPdf
from app.models.preparacion_etiqueta_copia import PreparacionEtiquetaCopia
from app.models.weather_history import WeatherHistory

# RRHH — Recursos Humanos
from app.models.empresa import Empresa
from app.models.ml_tienda_oficial import MlTiendaOficial
from app.models.marca_visible_excepcion import MarcaVisibleExcepcion
from app.models.rrhh_empleado import RRHHEmpleado, RRHHEmpleadoInterno, EstadoEmpleado
from app.models.rrhh_schema_legajo import RRHHSchemaLegajo
from app.models.rrhh_tipo_documento import RRHHTipoDocumento
from app.models.rrhh_documento import RRHHDocumento
from app.models.rrhh_legajo_historial import RRHHLegajoHistorial
from app.models.rrhh_presentismo import RRHHPresentismoDiario, EstadoPresentismo
from app.models.rrhh_art_caso import RRHHArtCaso, EstadoArt
from app.models.rrhh_art_documento import RRHHArtDocumento
from app.models.rrhh_sancion import RRHHTipoSancion, RRHHSancion
from app.models.rrhh_vacaciones import (
    RRHHVacacionesPeriodo,
    RRHHVacacionesSolicitud,
    EstadoSolicitudVacaciones,
)
from app.models.rrhh_herramienta import RRHHAsignacionHerramienta
from app.models.rrhh_cuenta_corriente import (
    RRHHCuentaCorriente,
    RRHHCuentaCorrienteMovimiento,
    TipoMovimientoCC,
)
from app.models.rrhh_fichada import RRHHFichada, OrigenFichada, TipoFichada
from app.models.rrhh_horario import RRHHHorarioConfig, RRHHHorarioExcepcion
from app.models.rrhh_empleado_horario import RRHHEmpleadoHorario
from app.models.rrhh_hikvision_user import RRHHHikvisionUser
from app.models.rrhh_motivo_ausencia import RRHHMotivoAusencia
from app.models.rrhh_motivo_baja import RRHHMotivoBaja
from app.models.rrhh_horas_extras import (
    RRHHHorasExtras,
    RRHHHorasExtrasConfig,
    RRHHHorasExtrasHistorial,
    RRHHHorasExtrasAlerta,
    EstadoHE,
    TipoDiaHE,
    GeneradaPorHE,
    ErrorTipoHE,
)

# Documentos — Templates PDF
from app.models.document_template import DocumentTemplate

# Proveedores — Módulo Administración
from app.models.rma_proveedor import RmaProveedor  # must be before Proveedor (relationship target)
from app.models.proveedor_direccion import ProveedorDireccion
from app.models.proveedor_banco import ProveedorBanco
from app.models.proveedor_contacto import ProveedorContacto
from app.models.proveedor import Proveedor, OrigenProveedor
from app.models.proveedor_datos_fiscales import ProveedorDatosFiscales

# Bancos — Módulo Administración
from app.models.banco_empresa import BancoEmpresa
from app.models.banco_movimiento import BancoMovimiento

# Impuestos — Módulo Administración
from app.models.impuesto_empresa import ImpuestoEmpresa

# Caja — Módulo Administración
from app.models.caja import (
    Caja,
    CajaMovimiento,
    CajaCategoria,
    CajaTipoDocumento,
    CajaDocumento,
    CajaDocumentoMovimiento,
    CajaArchivo,
    CajaTag,
    CajaMovimientoTag,
)

# Compras — Módulo Administración (v1)
from app.models.numeracion_contador import NumeracionContador
from app.models.tb_sale_document import SaleDocument
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.pedido_compra_factura import PedidoCompraFactura
from app.models.pedido_factura_documento import PedidoFacturaDocumento
from app.models.compra_evento import CompraEvento
from app.models.orden_pago import OrdenPago
from app.models.imputacion import Imputacion
from app.models.cc_proveedor_movimiento import CCProveedorMovimiento
from app.models.cc_reconciliacion_log import CCReconciliacionLog
from app.models.compras_papelera import ComprasPapelera
from app.models.compra_adjunto import CompraAdjunto
from app.models.oc_match_job import OcMatchJob, OcMatchRenglon
from app.models.tn_image_normalizer import (
    TnImageArtifact,
    TnImageNormalizationItem,
    TnImageNormalizationRun,
)
from app.models.ml_publications import (
    MlChangeLog,
    MlItem,
    MlItemDescription,
    MlItemEvent,
    MlItemPrices,
    MlItemSalePrice,
    MlItemSellerPromotions,
    MlItemVariation,
    MlPubIntakeCursor,
    MlPubJobRun,
    MlPubRefreshQueue,
    MlPubScanState,
    MlPubSetting,
    MlUserProduct,
    MlUserProductFamily,
    MlUserProductStock,
)
from app.models.costo_si import (
    CostoSiBackup,
    CostoSiCompraSospechosa,
    CostoSiDirty,
    CostoSiFacturaTc,
    CostoSiOverride,
    CostoSiPaso,
    CostoSiStockDiario,
)
from app.models.ml_costo_si import MlCostoSiDirty, MlOrderItemCostoBackup
from app.models.web_transferencia import WebTransferenciaCambio, WebTransferenciaEstado
from app.models.mercadopago import MpInforme, MpTransferencia
from app.models.mercadopago_releases import MpReleaseDay, MpReleasePayment
from app.models.nubimetrics import NubimetricsCache, NubimetricsCupo
from app.models.shipping_price import SaleShippingCharge, ShippingPrice
from app.models.whatsapp import (
    WhatsappAccesoCliente,
    WhatsappChat,
    WhatsappDerivacion,
    WhatsappEnvio,
    WhatsappFamiliar,
    WhatsappMessage,
    WhatsappNumeroInterno,
    WhatsappPhone,
)
from app.models.whatsapp_carpetas import (
    WhatsappCarpeta,
    WhatsappChatCarpeta,
    WhatsappChatEtiqueta,
    WhatsappEtiqueta,
)
from app.models.whatsapp_unread import WhatsappChatRead, WhatsappUnreadStart
from app.models.whatsapp_quick_reply import WhatsappQuickReply, WhatsappQuickReplyAssignment, WhatsappQuickReplyVariable
from app.models.text_variable import (
    TextUserName,
    TextVariable,
    TextVariableAssignment,
    TextVariableChatValue,
    TextVariableMailValue,
)
from app.models.sell_in import (
    SellInBonoConsumo,
    SellInBonoDirty,
    SellInBonoMarca,
    SellInCompra,
    SellInCompraItem,
    SellInCompraPedido,
    SellInConsumo,
    SellInModoProducto,
)
from app.models.sell_out import (
    SellOutCampana,
    SellOutCampanaGrupo,
    SellOutCampanaItem,
    SellOutConsumo,
    SellOutDirty,
    SellOutPrograma,
)
from app.models.tactical import (
    Tactical,
    TacticalCobranza,
    TacticalCobranzaAdjunto,
    TacticalFacturaPendiente,
    TacticalLineaFactura,
    TacticalMarca,
    TacticalTienda,
)
from app.models.sell_dirty import SellDirty
from app.models.costo_d_dirty import CostoDDirty, CostoDGrupoDirty
from app.models.combo_componente import ComboComponente, ComboComponenteHistorial

# Compras v2 — NCs locales
from app.models.nota_credito_local import NotaCreditoLocal

# Compras v2 — Dinero a cuenta (PR2 / PR3)
from app.models.dinero_a_cuenta import DineroACuenta

# Compras — Órdenes de compra ERP (mirror local)
from app.models.purchase_order_header import PurchaseOrderHeader
from app.models.purchase_order_detail import PurchaseOrderDetail

# Compras — Recepción de mercadería por depósito (Slice A)
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_sobrante import PedidoCompraSobrante
from app.models.pedido_compra_linea_facturada import PedidoCompraLineaFacturada
from app.models.pedido_compra_linea_facturada_ct import PedidoCompraLineaFacturadaCt

# Tesorería — Módulo de Cheques (Slice 1)
from app.models.cheque import Chequera, Cheque, OrdenPagoCheque, ChequeEvento
from app.models.tplink_venta_metrica import TplinkVentaMetrica

# ML questions bot (ml-questions-ai Slice A)
from app.models.ml_bot_question import MlBotQuestion
from app.models.ml_bot_config import MlBotConfig
from app.models.ml_bot_answer_example import MlBotAnswerExample
from app.models.equipo import Equipo, EquipoMiembro, ProductoColor, PublicacionColor, RolEquipo

# Catalog competition snapshots. Must stay registered here: alembic/env.py
# builds target_metadata from `from app.models import *`, so a model missing
# from this package is absent from Base.metadata and the next
# `alembic revision --autogenerate` emits drop_table for its table.
from app.models.ml_catalog_competition import MLCatalogCompetition
from app.models.catalog_competition_refresh_pending import CatalogCompetitionRefreshPending

# Per-sale discounts (ml-ads-cupones-display T3a); registered for the same reason.
from app.models.ml_order_discounts import MlOrderDiscountLine, MlOrderDiscounts, MlOrderDiscountsState
from app.models.ml_coupon_campaign import MlCouponAssignment, MlCouponCampaign

# MCP server OAuth storage (app/mcp); registered for the same reason.
from app.models.mcp_oauth import McpConnection, McpOAuthRequest, McpToken, McpToolCall
from app.models.mcp_write import McpWriteAction, McpWritePlan

from app.models.cliente_contacto import ClienteContacto, ClienteVendedor

# Anura call history (anura-etapa1); registered for the same reason.
from app.models.anura import (
    AnuraControlDiario,
    AnuraCredencial,
    AnuraCuenta,
    AnuraLlamada,
    AnuraRenovacion,
    AnuraSyncEstado,
)
from app.models.odoo_credencial import OdooCredencial, OdooSyncPendiente
from app.models.odoo_cliente import OdooCliente
from app.models.odoo_customer_edit import OdooCustomerEdit
from app.models.odoo_producto import OdooProducto
from app.models.cliente_condicion_iva import ClienteCondicionIva, ClienteCondicionIvaHistorial
from app.models.cliente_correccion import ClienteCorreccion
from app.models.afip_ticket import AfipAccessTicket
from app.models.partner_tax_status import PartnerTaxConfig, PartnerTaxReview, PartnerTaxStatus
from app.models.odoo_aviso import OdooAvisoEnviado, OdooAvisoRegistro, OdooAvisoUsuario

# CRM daily activity per seller (crm-d4 D4a); registered for the same reason.
from app.models.crm_actividad import CrmActividadDiaria
from app.models.crm_clasificacion import CrmClasificacion

# CRM pipeline: stages, opportunities and their history (crm-d4 D4b); registered for the same reason.
from app.models.crm_oportunidades import CrmEtapa, CrmOportunidad, CrmOportunidadHistorial

# Company mailboxes (mail-imap E1); registered for the same reason.
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailPreferencia, MailSyncEstado
from app.models.mail_envio import MailBorrador, MailEnvio
from app.models.mail_borrado import MailBorrado
from app.models.mail_dominio import MailDominio
from app.models.mail_firma import MailFirma
from app.models.mail_template import MailTemplate, MailTemplateAssignment, MailTemplateVariable

# Each seller's GBP web-service user (gbp-ws-vendedores); registered for the same reason.
from app.models.gbp_ws_vendedor import GbpWsVendedor

# Per-variant TN links, baseline and push log (tn-vinculaciones T1); registered for the same reason.
from app.models.tn_vinculaciones import TnPushLog, TnPushPendiente, TnSyncCampo, TnVinculoVariante

# The shadow of "Pricing creates each TN order in GBP" (tn-pedidos-sombra); registered for the same reason.
from app.models.tn_order_gbp import TnOrderGbp

# The internal chat and the history of a document
from app.models.document_message import DocumentMessage, DocumentMessageAttachment
from app.models.document_message_copy import DocumentMessageCopy

# The manual shipment of a venta por fuera that charges none, and its real cost
from app.models.venta_fuera_envio import VentaFueraEnvio

# Sales Pricing invoices in Odoo, and their documents (odoo-migracion-plan P4)
from app.models.trial_product import TrialProduct, TrialProductPart
from app.models.serial_unit import SerialUnit
from app.models.supplier_order import (
    SupplierOrder,
    SupplierOrderAttachment,
    SupplierOrderEvent,
    SupplierOrderLine,
    SupplierOrderReceipt,
    SupplierOrderTrash,
    TrialSupplier,
)
from app.models.cancelled_parcel_mark import CancelledParcelMark
from app.models.sale_unit import SaleUnit
from app.models.venta_pedido import VentaDocumento, VentaDocumentoLinea, VentaPedido, VentaPedidoLinea

__all__ = [
    "VentaFueraEnvio",
    "DocumentMessageCopy",
    "TnOrderGbp",
    "ClasicaAutoDeleteOverride",
    "ClasicaAutoDeleteSettings",
    "ClasicaPriceDeletion",
    "ProductoERP",
    "ProductoPricing",
    "ProductoPrecioOrigen",
    "PromoSyncWatermark",
    "PromoPriceRecomputeQueue",
    "HistorialPrecio",
    "Usuario",
    "TipoCambio",
    "Subcategoria",
    "GrupoComision",
    "SubcategoriaGrupo",
    "ComisionListaGrupo",
    "PublicacionML",
    "AuditoriaPrecio",
    "PrecioML",
    "Auditoria",
    "MarcaPM",
    "MarcaSubPM",
    "MLABanlist",
    "ItemSinMLABanlist",
    "TnReconcileBanlist",
    "TnReconcileExcepcion",
    "ComparacionListasBanlist",
    "CalculoPricing",
    "MercadoLibreItemPublicado",
    "MLPublicationSnapshot",
    "PublicacionRepairRun",
    "PublicacionRepairEvent",
    "TbItemSerial",
    "TbItemTransactionSerial",
    "SerialUnit",
    "CancelledParcelMark",
    "SaleUnit",
    "Notificacion",
    "NotificacionSuscripcion",
    "TBCustomer",
    "TBBranch",
    "TBSalesman",
    "TBDocumentFile",
    "TBFiscalClass",
    "TBTaxNumberType",
    "TBState",
    "TbItemAssociation",
    "TbPriceListItems",
    "TbItemStorage",
    "StockPorDeposito",
    "OffsetGanancia",
    "OffsetGrupo",
    "OffsetGrupoFiltro",
    "OffsetGrupoConsumo",
    "OffsetGrupoResumen",
    "OffsetIndividualConsumo",
    "OffsetIndividualResumen",
    "OffsetMigracionPendiente",
    "MarkupTiendaBrand",
    "Permiso",
    "RolPermisoBase",
    "UsuarioPermisoOverride",
    "Rol",
    "UsuarioRolAdicional",
    "PedidoPreparacionCache",
    "Export87Snapshot",
    "ProduccionBanlist",
    "ProduccionPrearmado",
    "Prearmado",
    "PrearmadoSerial",
    "Motoquero",
    "ZonaReparto",
    "AsignacionTurbo",
    "GeocodingCache",
    "Alerta",
    "AlertaUsuarioDestinatario",
    "AlertaUsuarioEstado",
    "ConfiguracionAlerta",
    "Asignacion",
    "CuentaCorrienteProveedor",
    "CuentaCorrienteCliente",
    "CodigoPostalCordon",
    "Logistica",
    "Transporte",
    "EtiquetaEnvio",
    "EtiquetaEnvioAudit",
    "EtiquetaEnvioLogisticaHistorial",
    "Operador",
    "OperadorConfigTab",
    "OperadorActividad",
    "LogisticaCostoCordon",
    "LogisticaCpApagado",
    "LogisticaZonaCambio",
    "MercadoLibreUserData",
    "TbSaleOrderSerial",
    "TbStorage",
    "TbRMADetail",
    "TbRMAHeader",
    "TbRMAAddItems",
    "TbRMADetailAttribHistory",
    "TbRMASupplierCNPending",
    "RmaSeguimientoOpcion",
    "RmaCaso",
    "RmaCasoItem",
    "RmaCasoHistorial",
    "ControlDepoItem",
    "RmaClaimML",
    "RmaClaimMLMessage",
    "Colecta",
    "EtiquetaColecta",
    "WeatherHistory",
    # RRHH
    "RRHHEmpleado",
    "RRHHEmpleadoInterno",
    "EstadoEmpleado",
    "RRHHSchemaLegajo",
    "RRHHTipoDocumento",
    "RRHHDocumento",
    "RRHHLegajoHistorial",
    # RRHH — Presentismo + ART
    "RRHHPresentismoDiario",
    "EstadoPresentismo",
    "RRHHArtCaso",
    "EstadoArt",
    "Empresa",
    "MlTiendaOficial",
    "MarcaVisibleExcepcion",
    "RRHHArtDocumento",
    # RRHH — Sanciones
    "RRHHTipoSancion",
    "RRHHSancion",
    # RRHH — Vacaciones
    "RRHHVacacionesPeriodo",
    "RRHHVacacionesSolicitud",
    "EstadoSolicitudVacaciones",
    # RRHH — Cuenta Corriente + Herramientas
    "RRHHAsignacionHerramienta",
    "RRHHCuentaCorriente",
    "RRHHCuentaCorrienteMovimiento",
    "TipoMovimientoCC",
    # RRHH — Horarios + Fichadas
    "RRHHFichada",
    "OrigenFichada",
    "TipoFichada",
    "RRHHHorarioConfig",
    "RRHHHorarioExcepcion",
    "RRHHEmpleadoHorario",
    "RRHHHikvisionUser",
    "RRHHMotivoAusencia",
    "RRHHMotivoBaja",
    # RRHH — Horas Extras
    "RRHHHorasExtras",
    "RRHHHorasExtrasConfig",
    "RRHHHorasExtrasHistorial",
    "RRHHHorasExtrasAlerta",
    "EstadoHE",
    "TipoDiaHE",
    "GeneradaPorHE",
    "ErrorTipoHE",
    # Documentos
    "DocumentTemplate",
    # Proveedores — Módulo Administración
    "RmaProveedor",
    "ProveedorDireccion",
    "ProveedorBanco",
    "ProveedorContacto",
    "Proveedor",
    "OrigenProveedor",
    "ProveedorDatosFiscales",
    # Bancos — Módulo Administración
    "BancoEmpresa",
    "BancoMovimiento",
    # Impuestos — Módulo Administración
    "ImpuestoEmpresa",
    # Caja — Módulo Administración
    "Caja",
    "CajaMovimiento",
    "CajaCategoria",
    "CajaTipoDocumento",
    "CajaDocumento",
    "CajaDocumentoMovimiento",
    "CajaArchivo",
    "CajaTag",
    "CajaMovimientoTag",
    # Compras — Módulo Administración (v1)
    "NumeracionContador",
    "SaleDocument",
    "PedidoCompra",
    "PedidoCompraOc",
    "PedidoCompraFactura",
    "PedidoFacturaDocumento",
    "CompraEvento",
    "OrdenPago",
    "Imputacion",
    "CCProveedorMovimiento",
    "CCReconciliacionLog",
    "ComprasPapelera",
    "CompraAdjunto",
    "OcMatchJob",
    "OcMatchRenglon",
    "NotaCreditoLocal",
    "DineroACuenta",
    # Compras — Órdenes de compra ERP (mirror local)
    "PurchaseOrderHeader",
    "PurchaseOrderDetail",
    # Compras — Recepción de mercadería por depósito
    "PedidoCompraIngreso",
    "PedidoCompraArriboProgreso",
    "PedidoCompraSobrante",
    "PedidoCompraLineaFacturada",
    "PedidoCompraLineaFacturadaCt",
    # Tesorería — Módulo de Cheques
    "Chequera",
    "Cheque",
    "OrdenPagoCheque",
    "ChequeEvento",
    # TP-Link metrics
    "TplinkVentaMetrica",
    "MlBotQuestion",
    "MlBotConfig",
    "MlBotAnswerExample",
    "Equipo",
    "EquipoMiembro",
    "ProductoColor",
    "PublicacionColor",
    "RolEquipo",
    "MlPublicationLink",
    "MlPublicacionesLayout",
    "UsuarioMenuPreferencias",
    "MlPublicacionesPreset",
    "MlItemRelation",
    "MLCatalogCompetition",
    "CatalogCompetitionRefreshPending",
    "MlPxqTier",
    "MlWriteLog",
    "TnImageNormalizationRun",
    "TnImageArtifact",
    "TnImageNormalizationItem",
    "MlItem",
    "MlItemVariation",
    "MlChangeLog",
    "MlItemEvent",
    "MlPubSetting",
    "MlPubRefreshQueue",
    "MlPubIntakeCursor",
    "MlPubScanState",
    "MlPubJobRun",
    "MlItemDescription",
    "MlItemPrices",
    "MlItemSalePrice",
    "MlItemSellerPromotions",
    "MlUserProduct",
    "MlUserProductStock",
    "MlUserProductFamily",
    "SellInBonoConsumo",
    "SellInBonoDirty",
    "SellInBonoMarca",
    "SellInCompra",
    "SellInCompraItem",
    "SellInCompraPedido",
    "SellInConsumo",
    "SellInModoProducto",
    "SellOutCampana",
    "SellOutCampanaGrupo",
    "SellOutCampanaItem",
    "SellOutConsumo",
    "SellOutDirty",
    "SellOutPrograma",
    "Tactical",
    "TacticalMarca",
    "TacticalCobranza",
    "TacticalCobranzaAdjunto",
    "TacticalFacturaPendiente",
    "TacticalLineaFactura",
    "TacticalTienda",
    "SellDirty",
    "CostoDDirty",
    "CostoDGrupoDirty",
    "ComboComponente",
    "ComboComponenteHistorial",
    "ProductoPropio",
    "ProductoSpec",
    "MiniaturaFoto",
    "MiniaturaLogo",
    "ProductoSpecValor",
    "ProductoCategoria",
    "ProductoSubcategoria",
    "ProductoMarca",
    "ProductoTnVinculo",
    "TiendaNubeProductoTexto",
    "TnOrder",
    "ClienteDatoTn",
    "TnOrderEvent",
    "TnOrderFulfillment",
    "TnOrderItem",
    "ProductoEnvioEleccion",
    "MlItemOverride",
    "MlHayMejoresCriterios",
    "MlHayMejoresAudit",
    "GestionFullOverride",
    "GestionFullEnvio",
    "GestionFullInboundReceptionOp",
    "GestionFullPackage",
    "GestionFullPackageLine",
    "GestionFullPmReady",
    "GestionFullQtyExportAudit",
    "GestionFullUnidadesCaja",
    "MlFulfillmentLastInbound",
    "MlOrderDiscounts",
    "MlCouponCampaign",
    "MlCouponAssignment",
    "MlOrderDiscountLine",
    "MlOrderDiscountsState",
    "McpConnection",
    "McpOAuthRequest",
    "McpToken",
    "McpToolCall",
    "CostoSiBackup",
    "CostoSiDirty",
    "MlCostoSiDirty",
    "MlOrderItemCostoBackup",
    "CostoSiFacturaTc",
    "CostoSiCompraSospechosa",
    "CostoSiOverride",
    "ClienteContacto",
    "ClienteVendedor",
    "CostoSiPaso",
    "CostoSiStockDiario",
    "McpWriteAction",
    "McpWritePlan",
    "WebTransferenciaCambio",
    "WebTransferenciaEstado",
    "WhatsappChat",
    "WhatsappDerivacion",
    "WhatsappEnvio",
    "WhatsappFamiliar",
    "WhatsappMessage",
    "WhatsappNumeroInterno",
    "WhatsappPhone",
    "WhatsappCarpeta",
    "WhatsappChatCarpeta",
    "WhatsappChatEtiqueta",
    "WhatsappChatRead",
    "WhatsappQuickReply",
    "WhatsappQuickReplyAssignment",
    "WhatsappQuickReplyVariable",
    "TextUserName",
    "TextVariable",
    "TextVariableAssignment",
    "TextVariableChatValue",
    "TextVariableMailValue",
    "WhatsappUnreadStart",
    "WhatsappEtiqueta",
    "NubimetricsCache",
    "NubimetricsCupo",
    "SaleShippingCharge",
    "ShippingPrice",
    "MpInforme",
    "MpReleaseDay",
    "MpReleasePayment",
    "MpTransferencia",
    "WhatsappAccesoCliente",
    "AnuraCredencial",
    "AnuraControlDiario",
    "AnuraCuenta",
    "AnuraLlamada",
    "AnuraRenovacion",
    "AnuraSyncEstado",
    "CrmEtapa",
    "CrmOportunidad",
    "CrmOportunidadHistorial",
    "GbpWsVendedor",
    "MailBuzon",
    "MailBuzonAsignacion",
    "MailAdjunto",
    "MailMensaje",
    "MailPreferencia",
    "MailSyncEstado",
    "MailBorrador",
    "MailEnvio",
    "MailBorrado",
    "MailDominio",
    "MailFirma",
    "MailTemplate",
    "MailTemplateAssignment",
    "MailTemplateVariable",
    "TnVinculoVariante",
    "TnSyncCampo",
    "TnPushLog",
    "TnPushPendiente",
    "CrmActividadDiaria",
    "CrmClasificacion",
    "OdooCredencial",
    "OdooCliente",
    "OdooCustomerEdit",
    "OdooProducto",
    "TrialProduct",
    "TrialProductPart",
    "TrialSupplier",
    "SupplierOrder",
    "SupplierOrderAttachment",
    "SupplierOrderLine",
    "SupplierOrderEvent",
    "SupplierOrderReceipt",
    "SupplierOrderTrash",
    "DocumentMessage",
    "DocumentMessageAttachment",
    "VentaDocumento",
    "VentaDocumentoLinea",
    "VentaPedido",
    "VentaPedidoLinea",
    "ClienteCondicionIva",
    "ClienteCondicionIvaHistorial",
    "ClienteCorreccion",
    "AfipAccessTicket",
    "PartnerTaxConfig",
    "PartnerTaxReview",
    "PartnerTaxStatus",
    "OdooSyncPendiente",
    "OdooAvisoUsuario",
    "OdooAvisoRegistro",
    "OdooAvisoEnviado",
    "PreparacionEtiquetasConfig",
    "PreparacionEtiquetasConfigHistorial",
    "PreparacionImpresionLote",
    "PreparacionImpresion",
    "PreparacionImpresionEnvio",
    "EtiquetaPdf",
    "PreparacionEtiquetaCopia",
]
