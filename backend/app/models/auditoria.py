from sqlalchemy import BigInteger, Boolean, Column, Integer, String, DateTime, JSON, ForeignKey, Index, Enum as SQLEnum
from sqlalchemy import and_, or_
from sqlalchemy.orm import relationship
from datetime import datetime
import enum
from typing import Optional
from app.core.database import Base


class TipoAccion(str, enum.Enum):
    MODIFICAR_PRECIO_CLASICA = "modificar_precio_clasica"
    MODIFICAR_PRECIO_WEB = "modificar_precio_web"
    ACTIVAR_REBATE = "activar_rebate"
    DESACTIVAR_REBATE = "desactivar_rebate"
    MODIFICAR_PORCENTAJE_REBATE = "modificar_porcentaje_rebate"
    MARCAR_OUT_OF_CARDS = "marcar_out_of_cards"
    DESMARCAR_OUT_OF_CARDS = "desmarcar_out_of_cards"
    ACTIVAR_WEB_TRANSFERENCIA = "activar_web_transferencia"
    DESACTIVAR_WEB_TRANSFERENCIA = "desactivar_web_transferencia"
    MODIFICACION_MASIVA = "modificacion_masiva"
    TN_DESPUBLICAR = "tn_despublicar"
    TN_PUBLICAR = "tn_publicar"
    # slice C of `pxq-markup-antes-de-publicar`: one row per PxQ price
    # confirmed by MercadoLibre. `tipo_accion` is `VARCHAR(50)` in Postgres
    # (no native enum type backs it), so this is a pure Python-enum addition
    # -- no migration, no DDL.
    PXQ_PRECIO_PUBLICADO = "pxq_precio_publicado"
    # ml-publicaciones-store, manual product links: one row per operator decision on a publication
    # unit (link by hand / explicitly no product / back to the automatic SKU rule). Same VARCHAR(50)
    # column as above: a pure Python-enum addition, no DDL.
    ML_VINCULO_MANUAL = "ml_vinculo_manual"
    ML_VINCULO_SIN_PRODUCTO = "ml_vinculo_sin_producto"
    ML_VINCULO_AUTOMATICO = "ml_vinculo_automatico"
    # sell in: one row per line of a sell-in purchase when it is loaded or voided (`item_id` is the
    # line's product, `compra_id` travels in the values). Same VARCHAR(50) column: no DDL.
    SELL_IN_COMPRA_CREADA = "sell_in_compra_creada"
    SELL_IN_COMPRA_ANULADA = "sell_in_compra_anulada"
    # a tactical's invoice total re-split in place when another invoice of its operation links (one row per new line).
    SELL_IN_COMPRA_REPARTIDA = "sell_in_compra_repartida"
    # brand bonus: one row per bonus load, edit or void (`item_id` NULL, `bono_id` in the values), and one
    # row per change the worker makes to a purchase it generated (`item_id` NULL, lines before/after).
    SELL_IN_BONO_CREADO = "sell_in_bono_creado"
    SELL_IN_BONO_EDITADO = "sell_in_bono_editado"
    SELL_IN_BONO_ANULADO = "sell_in_bono_anulado"
    SELL_IN_COMPRA_BONO_ACTUALIZADA = "sell_in_compra_bono_actualizada"
    # cost mode: one row per mode row saved (`item_id` is the product; the row, its date and what the preview showed
    # travel in the values).
    SELL_IN_MODO_CREADO = "sell_in_modo_creado"
    # the cost-mode selector's default: one row per admin change (`item_id` NULL; the mode before and after).
    SELL_IN_MODO_POR_DEFECTO = "sell_in_modo_por_defecto"
    # sell out: one row per campaign load, edit or void (`item_id` is NULL, `campana_id` travels in the values).
    SELL_OUT_CAMPANA_CREADA = "sell_out_campana_creada"
    SELL_OUT_CAMPANA_EDITADA = "sell_out_campana_editada"
    SELL_OUT_CAMPANA_ANULADA = "sell_out_campana_anulada"
    SELL_OUT_CAMPANA_TC_DEFINIDO = "sell_out_campana_tc_definido"
    # sell out: one row per campaign whose program changed (campaign system S1; `item_id` NULL, `campana_id` and the
    # program before/after travel in the values). Same VARCHAR(50) column: no DDL.
    SELL_OUT_CAMPANA_PROGRAMA = "sell_out_campana_programa"
    # tacticals (T1): one row per tactical created or voided (`item_id` NULL, `tactical_id` and its lines' children in
    # the values); each child writes its own engine's row too. Same VARCHAR(50) column: no DDL.
    TACTICAL_CREADO = "tactical_creado"
    TACTICAL_ANULADO = "tactical_anulado"
    TACTICAL_EDITADO = "tactical_editado"
    # tacticals approval: a tactical (or a standalone line) approved, or sent back to pending by a money edit. Same
    # VARCHAR(50) column: no DDL.
    TACTICAL_APROBADO = "tactical_aprobado"
    TACTICAL_A_PENDIENTE = "tactical_a_pendiente"
    # siso-pago-verificado S1: a tactical's payment checked or unchecked as verified (`item_id` NULL; the tactical and
    # the verification before/after travel in the values). Same VARCHAR(50) column: no DDL.
    TACTICAL_COBRANZA_VERIFICADA = "tactical_cobranza_verificada"
    TACTICAL_COBRANZA_DESVERIFICADA = "tactical_cobranza_desverificada"
    # ML Ads brand aportes (ml-ads-aportes-robust S5): one row per load, edit or delete (`item_id` NULL; the aporte,
    # its id included, travels in the values: before/after). Same VARCHAR(50) column: no DDL.
    ML_ADS_APORTE_CREADO = "ml_ads_aporte_creado"
    ML_ADS_APORTE_EDITADO = "ml_ads_aporte_editado"
    ML_ADS_APORTE_BORRADO = "ml_ads_aporte_borrado"
    # S7b: one row per change of a product's shipping-cost choice (`item_id` the product; {modo, mla} before and
    # after, a product without a stored choice reads as `max`). Same VARCHAR(50) column: no DDL.
    ENVIO_PRODUCTO_ELECCION = "envio_producto_eleccion"
    # Gestión Full: one row per human mutation (same VARCHAR(50) column — no DDL).
    # Destructive ops (remove lines) store a denormalized snapshot so history survives CASCADE.
    GESTION_FULL_OVERRIDE = "gestion_full_override"
    GESTION_FULL_PM_READY = "gestion_full_pm_ready"
    GESTION_FULL_PM_UNLOCK = "gestion_full_pm_unlock"
    GESTION_FULL_LINE_ADD = "gestion_full_line_add"
    GESTION_FULL_LINES_READY = "gestion_full_lines_ready"
    GESTION_FULL_QTY_EXPORT = "gestion_full_qty_export"
    GESTION_FULL_INBOUND_SET = "gestion_full_inbound_set"
    GESTION_FULL_LINES_REMOVE = "gestion_full_lines_remove"
    GESTION_FULL_INBOUND_CLEAR = "gestion_full_inbound_clear"
    GESTION_FULL_EXPORTED = "gestion_full_exported"
    GESTION_FULL_LOCKED = "gestion_full_locked"
    GESTION_FULL_CAJA = "gestion_full_caja"
    GESTION_FULL_CAJA_IMPORT = "gestion_full_caja_import"
    GESTION_FULL_PLAN_RESET = "gestion_full_plan_reset"
    # A manual sale cost (ventas por fuera, Tienda Nube) typed, replaced or removed (`services/ventas_costo_manual`, owner
    # L0212-gbp-14). Same VARCHAR(50) column: a pure Python-enum addition, no DDL.
    VENTA_COSTO_EDITADO = "venta_costo_editado"

    # Pricing-side customer data (vpf-vendedores-multi PR3): `entidad_id` is the GBP cust_id.
    CLIENTE_CONTACTO_AGREGADO = "cliente_contacto_agregado"
    CLIENTE_CONTACTO_BORRADO = "cliente_contacto_borrado"
    # An Anura call recording played from the customer panel (anura stage 2 S8): `entidad_id` is the GBP cust_id and
    # `valores_nuevos` holds the call id and the customer key. Same VARCHAR(50) column: no DDL.
    LLAMADA_ESCUCHADA = "llamada_escuchada"
    CLIENTE_VENDEDOR_ASIGNADO = "cliente_vendedor_asignado"
    # WhatsApp (WAHA stage 1 PR3): entidad_id = the chat id, the internal number id or the cust_id
    WHATSAPP_CHAT_ESTADO = "whatsapp_chat_estado"
    WHATSAPP_INTERNO_AGREGADO = "whatsapp_interno_agregado"
    WHATSAPP_INTERNO_EDITADO = "whatsapp_interno_editado"
    WHATSAPP_INTERNO_BORRADO = "whatsapp_interno_borrado"
    WHATSAPP_ACCESO_OTORGADO = "whatsapp_acceso_otorgado"
    WHATSAPP_ACCESO_REVOCADO = "whatsapp_acceso_revocado"
    WHATSAPP_MENSAJE_ENVIADO = "whatsapp_mensaje_enviado"  # W1: one row per send from the inbox
    WHATSAPP_MENSAJE_EDITADO = "whatsapp_mensaje_editado"  # a sent text changed from the inbox: before and after
    WHATSAPP_CHAT_DERIVADO = "whatsapp_chat_derivado"  # W4: a chat handed off to a seller's own WhatsApp
    # An unanswered chat closed ("Contactado por mail" / "Listo (no requiere respuesta)") or reopened (Deshacer).
    WHATSAPP_CHAT_CIERRE = "whatsapp_chat_cierre"
    # A Mi día class set by someone else (crm.ver_equipo) for the seller: entidad_id = the seller's user id; values
    # hold the item (origen, item_id), its day and the class before and after.
    CRM_ITEM_CLASIFICADO_POR_OTRO = "crm_item_clasificado_por_otro"
    # Lines and familiar numbers (whatsapp-familiar-plan F3): entidad_id = the line (phone) id; values hold the owner,
    # label, state or how many numbers, never a number.
    WHATSAPP_LINEA_CREADA = "whatsapp_linea_creada"
    WHATSAPP_LINEA_EDITADA = "whatsapp_linea_editada"
    WHATSAPP_LINEA_VINCULADA = "whatsapp_linea_vinculada"  # a phone linked by QR, or refused for its number
    WHATSAPP_FAMILIARES_CARGADOS = "whatsapp_familiares_cargados"
    WHATSAPP_FAMILIAR_MARCADO = "whatsapp_familiar_marcado"
    WHATSAPP_FAMILIAR_BORRADO = "whatsapp_familiar_borrado"
    WHATSAPP_FAMILIAR_ADOPTADO = "whatsapp_familiar_adoptado"
    # Pricing user <-> GBP vendedor (usuario-vendedor S1): entidad_id = the user's id, values {"sm_id": ...}
    USUARIO_VENDEDOR_VINCULADO = "usuario_vendedor_vinculado"
    # Odoo twin of a Pricing user (odoo P2, study §4): entidad_id = the Pricing user's id; values never hold the key
    ODOO_CUENTA_SINCRONIZADA = "odoo_cuenta_sincronizada"
    ODOO_CLAVE_EMITIDA = "odoo_clave_emitida"
    ODOO_ACCESO_REVOCADO = "odoo_acceso_revocado"
    # Company mailboxes (mail-imap E1): entidad_id = the mailbox id; values never hold the password
    MAIL_BUZON_CREADO = "mail_buzon_creado"
    MAIL_BUZON_EDITADO = "mail_buzon_editado"
    MAIL_BUZON_ASIGNADO = "mail_buzon_asignado"
    # A user read a mail (mail-imap E3): entidad_id = the mail_mensajes id, values {"buzon_id": ...}
    MAIL_LEIDO = "mail_leido"
    # A user linked a mail by hand (mail-imap E4): entidad_id = the mail id, values {"cliente_cust_id"|"proveedor_id", "direccion"}
    MAIL_VINCULADO = "mail_vinculado"
    # A user sent a mail from Pricing (mail-imap E5): entidad_id = the mailbox id, values {"para", "asunto", "origen"}
    MAIL_ENVIADO = "mail_enviado"
    # A customer mail of Mi día closed "Listo" or reopened (mail-imap E6): entidad_id = the mail item id
    MAIL_CIERRE = "mail_cierre"
    # A seller's GBP web-service user (gbp-ws-vendedores): entidad_id = the gbp_ws_vendedores id; never the password
    GBP_WS_VENDEDOR_CREADO = "gbp_ws_vendedor_creado"
    GBP_WS_VENDEDOR_EDITADO = "gbp_ws_vendedor_editado"
    # A correction of one TN variant's link in "Vinculaciones TN" (tn-vinculaciones S5): entidad_id = TN's variant id,
    # item_id = the item it is linked to after the correction (NULL when unlinked).
    TN_VINCULO_CONFIRMADO = "tn_vinculo_confirmado"
    TN_VINCULO_CAMBIADO = "tn_vinculo_cambiado"
    TN_VINCULO_NO_VINCULAR = "tn_vinculo_no_vincular"
    TN_VINCULO_DUDA = "tn_vinculo_duda"
    # The pilot push (tn-vinculaciones S5, S7): a variant joins or leaves the pilot (`en_piloto` before/after, the
    # reason), and one row per variant whose price/stock reached TN (TN's value before and the value sent per field,
    # TN's status code in `comentario`). Same entity: TN's variant id.
    TN_VINCULO_PILOTO = "tn_vinculo_piloto"
    TN_VINCULO_EMPUJADO = "tn_vinculo_empujado"
    # A customer create whose GBP outcome was unknown, resolved by a person from "Nuevo cliente": linked to the
    # customer GBP has (entidad_id = its cust_id) or its document released because GBP has none (entidad_id = the
    # document's number). Both keep the document in `valores_nuevos`.
    CLIENTE_ALTA_VINCULADA = "cliente_alta_vinculada"
    CLIENTE_ALTA_LIBERADA = "cliente_alta_liberada"
    # Changes of a customer, or its creation, that waited for the Odoo key of somebody who has none any more, and another
    # person took in their own name: whose each one was before, and whose now.
    CUSTOMER_CHANGES_TAKEN = "customer_changes_taken"
    # Notebook variants that start or stop following their base's specs, all the ones of one confirmation in one row,
    # and its undo: entidad_id = the base's item_id, `valores_anteriores` holds their whole rows as they were.
    SPECS_HERENCIA_CAMBIADA = "specs_herencia_cambiada"
    SPECS_HERENCIA_DESHECHA = "specs_herencia_deshecha"
    # A person loaded, fixed or marked specs of one product, or released one to the automatic load: entidad_id = its
    # item_id; the values hold {field: [value, origin]} before and after. Same VARCHAR(50) column: no DDL.
    SPECS_DATO_EDITADO = "specs_dato_editado"
    SPECS_DATO_SOLTADO = "specs_dato_soltado"


# Actions about another entity, and which one: they record its id in `entidad_tipo`/`entidad_id`, never in `item_id`
# (a GBP customer's cust_id, a WhatsApp chat or internal number id, a pricing user id, a Tienda Nube product id).
# Rows written before those columns carry the id in `item_id` until `app.scripts.backfill_auditoria_entidad` moves
# it, so a product's history must still never match these actions by `item_id` alone. When the entity belongs to
# one of our products (a TN product is a variant of an ERP item), the row ALSO carries that product in `item_id`,
# next to its entity: the one way such an action reaches a product's history (see `es_de_producto`).
ENTIDAD_CLIENTE = "cliente"
ENTIDAD_WHATSAPP_CHAT = "whatsapp_chat"
ENTIDAD_WHATSAPP_INTERNO = "whatsapp_interno"
ENTIDAD_WHATSAPP_LINEA = "whatsapp_linea"
ENTIDAD_USUARIO = "usuario"
ENTIDAD_TN_PRODUCTO = "tn_producto"  # Tienda Nube's own product id, not ours
ENTIDAD_TN_VINCULO = "tn_vinculo"  # Tienda Nube's own variant id (tn_vinculos_variante)
ENTIDAD_MAIL_BUZON = "mail_buzon"
ENTIDAD_MAIL_MENSAJE = "mail_mensaje"
ENTIDAD_GBP_WS_VENDEDOR = "gbp_ws_vendedor"
ENTIDAD_CLIENTE_ALTA = "cliente_alta"  # a create in progress (clientes_altas_en_curso), by its document
ENTIDAD_SPECS_BASE = "specs_base"  # a base notebook (item_id), for a change of which variants follow its specs
ENTIDAD_SPECS_PRODUCTO = "specs_producto"  # a notebook or PC (item_id), for its own specs
ENTIDAD_POR_TIPO = {
    TipoAccion.CLIENTE_CONTACTO_AGREGADO: ENTIDAD_CLIENTE,
    TipoAccion.CLIENTE_CONTACTO_BORRADO: ENTIDAD_CLIENTE,
    TipoAccion.LLAMADA_ESCUCHADA: ENTIDAD_CLIENTE,
    TipoAccion.CLIENTE_VENDEDOR_ASIGNADO: ENTIDAD_CLIENTE,
    TipoAccion.WHATSAPP_ACCESO_OTORGADO: ENTIDAD_CLIENTE,
    TipoAccion.WHATSAPP_ACCESO_REVOCADO: ENTIDAD_CLIENTE,
    TipoAccion.WHATSAPP_CHAT_ESTADO: ENTIDAD_WHATSAPP_CHAT,
    TipoAccion.WHATSAPP_MENSAJE_ENVIADO: ENTIDAD_WHATSAPP_CHAT,
    TipoAccion.WHATSAPP_MENSAJE_EDITADO: ENTIDAD_WHATSAPP_CHAT,
    TipoAccion.WHATSAPP_CHAT_DERIVADO: ENTIDAD_WHATSAPP_CHAT,
    TipoAccion.WHATSAPP_CHAT_CIERRE: ENTIDAD_WHATSAPP_CHAT,
    TipoAccion.WHATSAPP_INTERNO_AGREGADO: ENTIDAD_WHATSAPP_INTERNO,
    TipoAccion.WHATSAPP_INTERNO_EDITADO: ENTIDAD_WHATSAPP_INTERNO,
    TipoAccion.WHATSAPP_INTERNO_BORRADO: ENTIDAD_WHATSAPP_INTERNO,
    TipoAccion.WHATSAPP_LINEA_CREADA: ENTIDAD_WHATSAPP_LINEA,
    TipoAccion.WHATSAPP_LINEA_EDITADA: ENTIDAD_WHATSAPP_LINEA,
    TipoAccion.WHATSAPP_LINEA_VINCULADA: ENTIDAD_WHATSAPP_LINEA,
    TipoAccion.WHATSAPP_FAMILIARES_CARGADOS: ENTIDAD_WHATSAPP_LINEA,
    TipoAccion.WHATSAPP_FAMILIAR_MARCADO: ENTIDAD_WHATSAPP_LINEA,
    TipoAccion.WHATSAPP_FAMILIAR_BORRADO: ENTIDAD_WHATSAPP_LINEA,
    TipoAccion.WHATSAPP_FAMILIAR_ADOPTADO: ENTIDAD_WHATSAPP_LINEA,
    TipoAccion.USUARIO_VENDEDOR_VINCULADO: ENTIDAD_USUARIO,
    TipoAccion.CRM_ITEM_CLASIFICADO_POR_OTRO: ENTIDAD_USUARIO,
    TipoAccion.ODOO_CUENTA_SINCRONIZADA: ENTIDAD_USUARIO,
    TipoAccion.ODOO_CLAVE_EMITIDA: ENTIDAD_USUARIO,
    TipoAccion.ODOO_ACCESO_REVOCADO: ENTIDAD_USUARIO,
    TipoAccion.TN_DESPUBLICAR: ENTIDAD_TN_PRODUCTO,
    TipoAccion.MAIL_BUZON_CREADO: ENTIDAD_MAIL_BUZON,
    TipoAccion.MAIL_BUZON_EDITADO: ENTIDAD_MAIL_BUZON,
    TipoAccion.MAIL_BUZON_ASIGNADO: ENTIDAD_MAIL_BUZON,
    TipoAccion.MAIL_LEIDO: ENTIDAD_MAIL_MENSAJE,
    TipoAccion.MAIL_VINCULADO: ENTIDAD_MAIL_MENSAJE,
    TipoAccion.MAIL_ENVIADO: ENTIDAD_MAIL_BUZON,
    TipoAccion.MAIL_CIERRE: ENTIDAD_MAIL_MENSAJE,
    TipoAccion.GBP_WS_VENDEDOR_CREADO: ENTIDAD_GBP_WS_VENDEDOR,
    TipoAccion.GBP_WS_VENDEDOR_EDITADO: ENTIDAD_GBP_WS_VENDEDOR,
    TipoAccion.TN_VINCULO_CONFIRMADO: ENTIDAD_TN_VINCULO,
    TipoAccion.TN_VINCULO_CAMBIADO: ENTIDAD_TN_VINCULO,
    TipoAccion.TN_VINCULO_NO_VINCULAR: ENTIDAD_TN_VINCULO,
    TipoAccion.TN_VINCULO_DUDA: ENTIDAD_TN_VINCULO,
    TipoAccion.TN_VINCULO_PILOTO: ENTIDAD_TN_VINCULO,
    TipoAccion.TN_VINCULO_EMPUJADO: ENTIDAD_TN_VINCULO,
    TipoAccion.CLIENTE_ALTA_VINCULADA: ENTIDAD_CLIENTE,
    TipoAccion.CLIENTE_ALTA_LIBERADA: ENTIDAD_CLIENTE_ALTA,
    TipoAccion.CUSTOMER_CHANGES_TAKEN: ENTIDAD_CLIENTE,
    TipoAccion.SPECS_HERENCIA_CAMBIADA: ENTIDAD_SPECS_BASE,
    TipoAccion.SPECS_HERENCIA_DESHECHA: ENTIDAD_SPECS_BASE,
    TipoAccion.SPECS_DATO_EDITADO: ENTIDAD_SPECS_PRODUCTO,
    TipoAccion.SPECS_DATO_SOLTADO: ENTIDAD_SPECS_PRODUCTO,
}
TIPOS_DE_OTRA_ENTIDAD = frozenset(ENTIDAD_POR_TIPO)
# The actions whose `item_id` is a product (or NULL): the only rows a product's history and the product filters read.
# Listed one by one, so a new action reads as nobody's product until it is classified here or above
# (tests/routers/test_productos_auditoria.py fails while an action is in neither set).
TIPOS_DE_PRODUCTO = frozenset(
    {
        TipoAccion.MODIFICAR_PRECIO_CLASICA,
        TipoAccion.MODIFICAR_PRECIO_WEB,
        TipoAccion.ACTIVAR_REBATE,
        TipoAccion.DESACTIVAR_REBATE,
        TipoAccion.MODIFICAR_PORCENTAJE_REBATE,
        TipoAccion.MARCAR_OUT_OF_CARDS,
        TipoAccion.DESMARCAR_OUT_OF_CARDS,
        TipoAccion.ACTIVAR_WEB_TRANSFERENCIA,
        TipoAccion.DESACTIVAR_WEB_TRANSFERENCIA,
        TipoAccion.MODIFICACION_MASIVA,
        TipoAccion.TN_PUBLICAR,
        TipoAccion.PXQ_PRECIO_PUBLICADO,
        TipoAccion.ML_VINCULO_MANUAL,
        TipoAccion.ML_VINCULO_SIN_PRODUCTO,
        TipoAccion.ML_VINCULO_AUTOMATICO,
        TipoAccion.SELL_IN_COMPRA_CREADA,
        TipoAccion.SELL_IN_COMPRA_ANULADA,
        TipoAccion.SELL_IN_COMPRA_REPARTIDA,
        TipoAccion.SELL_IN_BONO_CREADO,
        TipoAccion.SELL_IN_BONO_EDITADO,
        TipoAccion.SELL_IN_BONO_ANULADO,
        TipoAccion.SELL_IN_COMPRA_BONO_ACTUALIZADA,
        TipoAccion.SELL_IN_MODO_CREADO,
        TipoAccion.SELL_IN_MODO_POR_DEFECTO,
        TipoAccion.SELL_OUT_CAMPANA_CREADA,
        TipoAccion.SELL_OUT_CAMPANA_EDITADA,
        TipoAccion.SELL_OUT_CAMPANA_ANULADA,
        TipoAccion.SELL_OUT_CAMPANA_TC_DEFINIDO,
        TipoAccion.SELL_OUT_CAMPANA_PROGRAMA,
        TipoAccion.TACTICAL_CREADO,
        TipoAccion.TACTICAL_ANULADO,
        TipoAccion.TACTICAL_EDITADO,
        TipoAccion.TACTICAL_APROBADO,
        TipoAccion.TACTICAL_A_PENDIENTE,
        TipoAccion.TACTICAL_COBRANZA_VERIFICADA,
        TipoAccion.TACTICAL_COBRANZA_DESVERIFICADA,
        TipoAccion.ML_ADS_APORTE_CREADO,
        TipoAccion.ML_ADS_APORTE_EDITADO,
        TipoAccion.ML_ADS_APORTE_BORRADO,
        TipoAccion.ENVIO_PRODUCTO_ELECCION,
        TipoAccion.GESTION_FULL_OVERRIDE,
        TipoAccion.GESTION_FULL_PM_READY,
        TipoAccion.GESTION_FULL_PM_UNLOCK,
        TipoAccion.GESTION_FULL_LINE_ADD,
        TipoAccion.GESTION_FULL_LINES_READY,
        TipoAccion.GESTION_FULL_QTY_EXPORT,
        TipoAccion.GESTION_FULL_INBOUND_SET,
        TipoAccion.GESTION_FULL_LINES_REMOVE,
        TipoAccion.GESTION_FULL_INBOUND_CLEAR,
        TipoAccion.GESTION_FULL_EXPORTED,
        TipoAccion.GESTION_FULL_LOCKED,
        TipoAccion.GESTION_FULL_CAJA,
        TipoAccion.GESTION_FULL_CAJA_IMPORT,
        TipoAccion.GESTION_FULL_PLAN_RESET,
        TipoAccion.VENTA_COSTO_EDITADO,
    }
)


class Auditoria(Base):
    __tablename__ = "auditoria"

    id = Column(Integer, primary_key=True, index=True)
    item_id = Column(Integer, index=True)  # Puede ser None si es masivo
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    # Production's column is VARCHAR(50) holding the member NAME, with no `tipoaccion` type behind it: a
    # native enum would make SQLAlchemy cast to that missing type in multi-row INSERTs.
    tipo_accion = Column(SQLEnum(TipoAccion, native_enum=False, length=50), nullable=False, index=True)
    valores_anteriores = Column(JSON)  # Valores antes del cambio
    valores_nuevos = Column(JSON)  # Valores después del cambio
    es_masivo = Column(Boolean, default=False)  # Si afectó a múltiples productos
    productos_afectados = Column(Integer)  # Cantidad de productos si es masivo
    # The entity an action of ENTIDAD_POR_TIPO is about (`item_id` stays NULL on those rows): its kind and its id.
    entidad_tipo = Column(String(30))
    entidad_id = Column(BigInteger)
    comentario = Column(String(500))
    fecha = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    # Relación
    usuario = relationship("Usuario", back_populates="auditorias")

    __table_args__ = (Index("ix_auditoria_entidad", "entidad_tipo", "entidad_id"),)


def es_de_producto(tabla=Auditoria):
    """SQL condition: the row's `item_id` is a product id. Either a product action (TIPOS_DE_PRODUCTO), or an action
    about another entity that also names our product: `item_id` next to `entidad_id`, which only `de_entidad(...,
    item_id=...)` writes (a pre-entity row has no `entidad_id`, so its `item_id` never matches). `tabla`: an alias."""
    return or_(
        tabla.tipo_accion.in_(TIPOS_DE_PRODUCTO),
        and_(tabla.entidad_id.isnot(None), tabla.item_id.isnot(None)),
    )


def de_entidad(tipo: TipoAccion, entidad_id: int, item_id: Optional[int] = None) -> dict:
    """The columns that point an audit row of `tipo` (one of ENTIDAD_POR_TIPO) at its entity: `Auditoria(**...)`.
    `item_id`: our product the entity belongs to, if any; the row then shows in that product's history too."""
    return {"item_id": item_id, "entidad_tipo": ENTIDAD_POR_TIPO[tipo], "entidad_id": entidad_id}
