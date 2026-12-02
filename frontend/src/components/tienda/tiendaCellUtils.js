// Shared by today's Tienda table and the new one (TiendaTabla): moved from pages/Tienda.jsx unchanged.
import { PPP_RATIO_KEYS } from '../../hooks/useProductosOffsets';
import { formatNumero } from '../sellIn/sellInFormat';

// The list cost in its own currency, as Productos writes it (CostoCell).
export const formatCostoLista = (monto, moneda) => `${moneda} $${monto?.toFixed(2)}`;

export const getMarkupColor = (markup) => {
  if (markup === null || markup === undefined) return 'var(--text-secondary)';
  if (markup < 0) return 'var(--error)';
  if (markup < 1) return 'var(--warning)';
  return 'var(--success)';
};

// The row colors and their theme tokens (the same ones the `row-color-*` classes paint with).
export const COLORES_DISPONIBLES = [
  { id: 'rojo', nombre: 'Urgente', color: 'var(--product-urgent-bg)', colorTexto: 'var(--product-urgent-text)' },
  { id: 'naranja', nombre: 'Advertencia', color: 'var(--product-warning-bg)', colorTexto: 'var(--product-warning-text)' },
  { id: 'amarillo', nombre: 'Atención', color: 'var(--product-attention-bg)', colorTexto: 'var(--product-attention-text)' },
  { id: 'verde', nombre: 'OK', color: 'var(--product-ok-bg)', colorTexto: 'var(--product-ok-text)' },
  { id: 'azul', nombre: 'Info', color: 'var(--product-info-bg)', colorTexto: 'var(--product-info-text)' },
  { id: 'purpura', nombre: 'Revisión', color: 'var(--product-review-bg)', colorTexto: 'var(--product-review-text)' },
  { id: 'gris', nombre: 'Inactivo', color: 'var(--product-inactive-bg)', colorTexto: 'var(--product-inactive-text)' },
  { id: null, nombre: 'Sin color', color: null, colorTexto: null },
];

/** A marked row's tone (the new table's row and the phone's card), from the same theme tokens as `row-color-*`. */
export function tonoDeFila(producto) {
  const color = producto.color_marcado_tienda
    ? COLORES_DISPONIBLES.find((c) => c.id === producto.color_marcado_tienda)
    : null;
  return color ? { background: color.color, text: color.colorTexto, label: color.nombre } : null;
}

/**
 * The "c/ SO" line of a price as text, for a "Filas finas" tooltip: the same wording and scale `SellInOutLine` shows
 * (`c/ SO: 25,25 %`, or "pendiente" without rate/base); null when that line shows nothing.
 */
export function sellOutTexto(sellInOut, markupKey) {
  const sellOut = sellInOut?.sell_out ?? null;
  if (!sellOut) return null;
  if (sellOut.monto_unit === null || sellOut.monto_unit === undefined) return 'c/ SO: pendiente';
  const valor = sellInOut.markups_sell_in_out?.[markupKey];
  if (valor === null || valor === undefined) return null;
  return `c/ SO: ${formatNumero(PPP_RATIO_KEYS.has(markupKey) ? valor * 100 : valor)} %`;
}

/**
 * The cell context with no editor open on product `itemId`. The new view shows a product's prices twice (its row
 * and its panel) over the same `useTiendaPricing` edit state: the side that did not start the edit gets this, so
 * one editor opens, where the operator clicked, and keeps the focus.
 */
export function sinEdicionDe(ctx, itemId) {
  const otro = (editando) => (editando === itemId ? null : editando);
  return {
    ...ctx,
    editandoMarkupSugerido: otro(ctx.editandoMarkupSugerido),
    editandoPrecioGremio: otro(ctx.editandoPrecioGremio),
    editandoWebTransf: otro(ctx.editandoWebTransf),
    editandoCuota: ctx.editandoCuota?.item_id === itemId ? null : ctx.editandoCuota,
  };
}
