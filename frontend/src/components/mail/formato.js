// Small formatting helpers shared by the mail components.
export const fechaMail = (iso) => (iso ? new Date(iso).toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' }) : '');

export const etiquetaVinculo = (v) => (v ? `${v.tipo === 'cliente' ? 'Cliente' : 'Proveedor'}: ${v.nombre || `#${v.id}`}` : null);
