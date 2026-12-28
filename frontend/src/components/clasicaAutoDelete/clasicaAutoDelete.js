// Shared labels and formatters of the automatic Clásica price deletion screens.

export const ACTION_OPTIONS = [
  { value: 'delete', label: 'Solo borrar el precio' },
  { value: 'average_markup', label: 'Borrar y poner precio con markup promedio (últimas 10 operaciones en Clásica)' },
  { value: 'safety_markup', label: 'Borrar y poner precio con markup de seguridad' },
];

export const HELP_TEXT =
  'Se borra el precio Clásica cuando el producto lleva N días sin stock O todas sus publicaciones de ML llevan N1 días pausadas (salvo que alguien haya guardado el precio después de la pausa) O el precio no varía en N2 días. El precio Clásica sigue a la publicación activa más barata del producto. Con las opciones de markup, además del borrado se pone el precio Clásica (y las cuotas) con ese markup. Cada producto puede tener sus propios valores.';

const REASON_LABELS = { no_stock: 'Sin stock', paused: 'Publicaciones pausadas', unchanged: 'Precio sin variación' };
const RULE_LABELS = { no_stock: 'sin stock', paused: 'publicaciones pausadas', unchanged: 'precio sin variación' };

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
  if (d.kept_markup_source === 'safety' && d.action === 'average_markup') {
    return `${formatPercent(d.kept_markup)} (seguridad: sin ventas en Clásica)`;
  }
  if (d.kept_markup_source === 'safety') return `${formatPercent(d.kept_markup)} (seguridad)`;
  return formatPercent(d.kept_markup);
};

// Parses a numeric input; '' -> null.
export const toNumberOrNull = (text) => (text === '' || text === null || text === undefined ? null : Number(text));

// Tooltip of a Clásica price that was set by the rule: "Precio Clásica por markup promedio (últimas 8 operaciones):
// 23,50 % → $ 12.345,00 desde 21/12/2026. Regla: sin stock."
export const clasicaOriginTitle = (origin) => {
  if (!origin) return '';
  const average = origin.kind === 'average';
  const what = average
    ? `markup promedio (últimas ${origin.average_sales_count ?? 10} operaciones en Clásica)`
    : origin.average_fallback
      ? 'markup de seguridad (sin ventas en Clásica para el promedio)'
      : 'markup de seguridad';
  const since = origin.since ? ` desde ${new Date(origin.since).toLocaleDateString('es-AR')}` : '';
  const rule = (origin.reasons || []).map((r) => RULE_LABELS[r] || r).join(' y ');
  return `Precio Clásica por ${what}: ${formatPercent(origin.markup)} → ${formatPrice(origin.price)}${since}.${rule ? ` Regla: ${rule}.` : ''}`;
};

// The deletion log (Admin) opened on one product's deletions: `codigo:` matches the whole code, so a code contained in
// another one does not bring both products. The search trims the text, so a code stored with a space at its start or end
// never equals it: that one goes without `codigo:`. `Admin.jsx` reads `tab` and `buscar`.
export const deletionsUrl = (codigo) => {
  const trimmed = codigo.trim();
  const search = trimmed === codigo ? `codigo:${codigo}` : trimmed;
  return `/admin?tab=borrado-clasica&buscar=${encodeURIComponent(search)}`;
};

// Restaurar of a deletion: the reason the button is disabled (the backend's `restore_blocked_reason`).
export const restoreBlockedText = (d) =>
  d.restore_blocked_reason || 'No se puede restaurar este borrado.';

// Same rule and message as the API (a safety markup under 0 would price under cost).
export const SAFETY_MARKUP_NEGATIVE = 'El markup de seguridad no puede ser negativo.';
