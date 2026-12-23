// Small formatting helpers shared by the mail components.
export const fechaMail = (iso) => (iso ? new Date(iso).toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' }) : '');

export const etiquetaVinculo = (v) => (v ? `${v.tipo === 'cliente' ? 'Cliente' : 'Proveedor'}: ${v.nombre || `#${v.id}`}` : null);

export const iniciales = (texto) =>
  (texto || '?')
    .replace(/<.*>/, '')
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join('');

// The lists show the hour for today's mail and the day otherwise: the column stays narrow and scannable.
export const fechaCorta = (iso) => {
  if (!iso) return '';
  const d = new Date(iso);
  const hoy = new Date();
  return d.toDateString() === hoy.toDateString()
    ? d.toLocaleTimeString('es-AR', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString('es-AR', { day: 'numeric', month: 'short' });
};
