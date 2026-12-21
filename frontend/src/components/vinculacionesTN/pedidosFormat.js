/** Labels and formats of the "Pedidos" tab (UI copy in Spanish). The machine values come from the shadow API. */

import { formatPrecio } from './vinculacionesFormat';

/** The filters in the order the tab shows them; `review` is the build state, the others the comparison status. */
export const FILTROS = [
  { id: 'diff', etiqueta: 'Con diferencias' },
  { id: 'review', etiqueta: 'A revisar' },
  { id: 'gbp_missing', etiqueta: 'GBP sin pedido' },
  { id: 'pending', etiqueta: 'Pendientes' },
  { id: 'match', etiqueta: 'Coinciden' },
];

export const AREAS = [
  { id: '10', etiqueta: 'Área comercial (10)' },
  { id: '20', etiqueta: 'En preparación (20)' },
];
export const AREA = { 10: 'Área comercial', 20: 'En preparación' };

export const COMPARACION = {
  match: 'Coincide',
  diff: 'Con diferencias',
  gbp_missing: 'GBP sin pedido',
  pending: 'Pendiente',
};

export const ESTADO_SOMBRA = { built: 'Armado', review: 'A revisar', skipped: 'No se crearía' };

export const FORMA_PAGO = {
  mp_credit_card: 'Mercado Pago · crédito',
  mp_debit_card: 'Mercado Pago · débito',
  mp_wallet: 'Mercado Pago · dinero en cuenta',
  transfer: 'Transferencia',
  cash_pickup: 'Efectivo (retiro)',
  pago_nube_wire: 'Pago Nube · transferencia',
  other: 'Otra',
};

export const ESTADO_PAGO = {
  paid: 'Pagado',
  pending: 'Pendiente',
  authorized: 'Autorizado',
  voided: 'Anulado',
  abandoned: 'Abandonado',
  refunded: 'Reintegrado',
};

export const MOTIVO_REVISION = {
  customer_cuit_unverified: 'Compra con CUIT sin cliente: falta verificarlo, no se asume Consumidor Final',
  customer_document_unknown: 'Sin cliente y sin tipo de documento',
  customer_match_ambiguous: 'El comprador coincide con más de un cliente',
  order_number_missing: 'El pedido no tiene número',
  item_link_duda: 'Una variante está en duda',
  item_link_sin_vincular: 'Una variante está sin vincular',
  item_link_no_vincular: 'Una variante está marcada No vincular',
  item_link_none: 'Una variante no tiene vínculo',
  item_link_ok: 'Una variante vinculada no tiene ítem',
  item_iva_missing: 'Un ítem no tiene alícuota de IVA',
  item_price_missing: 'Una línea no tiene precio',
  build_error: 'No se pudo armar el pedido',
  cancelled_in_tn: 'Cancelado o anulado en Tienda Nube',
};

export const CAMPO = {
  customer: 'Cliente',
  seller: 'Vendedor',
  branch: 'Sucursal',
  st_id: 'Condición de pago (st_id)',
  ssos_id: 'Estado del pedido (ssos)',
  lines: 'Renglones',
  shipping: 'Envío (ítem 2953)',
  payment_discount: 'Descuento por medio de pago (ítem 2954)',
  total: 'Total',
  discounts: 'Descuentos de Tienda Nube',
  gbp_orders: 'Pedidos de GBP para esta orden',
  order: 'Pedido',
};

/** What a later phase would do to GBP's order; nothing is sent. */
export function textoAccion(accion) {
  const estado = accion.gbp_ssos_id ?? '—';
  if (accion.action === 'move_ssos_10_to_20') return 'Pasaría de Área comercial (10) a En preparación (20): se acreditó el pago';
  if (accion.action === 'cancel') return `Se cancelaría en GBP (hoy en estado ${estado})`;
  if (accion.action === 'cancel_manual') return `Hay que cancelarlo a mano: en GBP ya está en estado ${estado}`;
  return accion.action;
}

const renglon = (r) => `ítem ${r.item_id ?? 'sin ítem'} × ${r.qty} a ${formatPrecio(r.price)}`;

/** One side of a compared field as the detail shows it: a list of lines, a labelled object or a plain value. */
export function valorTexto(campo, valor) {
  if (valor == null) return '—';
  if (typeof valor === 'boolean') return valor ? 'Sí' : 'No';
  if (campo === 'lines') return valor.length ? valor.map(renglon) : ['Sin renglones'];
  if (campo === 'discounts') {
    if ('soh_discount' in valor) {
      const sinItem = valor.lines_without_item ?? [];
      return [`Descuento del pedido ${formatPrecio(valor.soh_discount)}`, ...sinItem.map((r) => `Renglón sin ítem: ${renglon(r)}`)];
    }
    return [
      `Medio de pago ${formatPrecio(valor.gateway)}`,
      `Cupón ${formatPrecio(valor.coupon)}`,
      `Promoción ${formatPrecio(valor.promotional)}`,
    ];
  }
  if (campo === 'total' || campo === 'shipping' || campo === 'payment_discount') return formatPrecio(valor);
  return String(valor);
}

/** How a compared field reads: same, the owner's decision, a difference, or just information. */
export function resultadoCampo(entrada) {
  if (entrada.informational) return { clave: 'info', texto: 'Informativo' };
  if (entrada.equal) return { clave: 'igual', texto: 'Igual' };
  if (entrada.expected) return { clave: 'esperada', texto: 'Esperada' };
  return { clave: 'diferencia', texto: 'Diferencia' };
}

/** Why a difference is expected, under the field (the owner decided it). */
export const NOTA_ESPERADA = {
  ssos_id: 'Decisión del dueño: un pedido sin pago se crea igual, en Área comercial (10); el módulo de GBP lo deja en 5.',
  order: 'Cancelado o anulado en Tienda Nube: Pricing no lo crearía y cancelaría el de GBP.',
};
