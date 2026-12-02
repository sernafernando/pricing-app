// Shared by today's Tienda table and the new one (TiendaTabla): moved from pages/Tienda.jsx unchanged.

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
