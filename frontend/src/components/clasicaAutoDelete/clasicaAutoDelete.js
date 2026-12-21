// Shared labels and formatters of the automatic Clásica price deletion screens.

export const ACTION_OPTIONS = [
  { value: 'delete', label: 'Solo borrar el precio' },
  { value: 'average_markup', label: 'Borrar y guardar el promedio de markup de las últimas 10 operaciones' },
  { value: 'safety_markup', label: 'Borrar y guardar un markup de seguridad' },
];

export const HELP_TEXT =
  'Se borra el precio Clásica cuando el producto lleva N días sin stock O todas sus publicaciones de ML llevan N1 días pausadas. Cada producto puede tener sus propios valores.';

const REASON_LABELS = { no_stock: 'Sin stock', paused: 'Publicaciones pausadas' };

export const reasonsLabel = (reasons) => (reasons || []).map((r) => REASON_LABELS[r] || r).join(' y ') || '-';

export const sourceLabel = (source) => (source === 'auto' ? 'Automático' : 'Manual');

export const formatDateTime = (value) =>
  value ? new Date(value).toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' }) : '-';

export const formatNumber = (value, digits = 2) =>
  value === null || value === undefined
    ? '-'
    : Number(value).toLocaleString('es-AR', { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const formatPrice = (value) => (value === null || value === undefined ? '-' : `$ ${formatNumber(value)}`);

export const formatPercent = (value) => (value === null || value === undefined ? '-' : `${formatNumber(value)} %`);

// "12,5 % (promedio de 8 ventas)" / "5,00 % (seguridad)" / "-".
export const keptMarkupLabel = (d) => {
  if (d.kept_markup === null || d.kept_markup === undefined) return '-';
  if (d.kept_markup_source === 'average') return `${formatPercent(d.kept_markup)} (promedio de ${d.average_sales_count ?? 0} ventas)`;
  if (d.kept_markup_source === 'safety') return `${formatPercent(d.kept_markup)} (seguridad)`;
  return formatPercent(d.kept_markup);
};

// Parses a numeric input; '' -> null.
export const toNumberOrNull = (text) => (text === '' || text === null || text === undefined ? null : Number(text));
