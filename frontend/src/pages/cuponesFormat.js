/** How the Cupones screen writes money and Buenos Aires times. */
const MONEY = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
// Buenos Aires is UTC-3 all year (no daylight saving), so its wall clock is the UTC one moved back 3 hours.
const BA_OFFSET_MS = 3 * 60 * 60 * 1000;
const pad = (n) => String(n).padStart(2, '0');
const baClock = (iso) => new Date(Date.parse(iso) - BA_OFFSET_MS);

export const formatDay = (iso) => {
  const d = baClock(iso);
  return `${pad(d.getUTCDate())}/${pad(d.getUTCMonth() + 1)}`;
};
export const formatWhen = (iso) => {
  const d = baClock(iso);
  return `${formatDay(iso)} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
};
export const money = (value) => `$ ${MONEY.format(value || 0)}`;
export const SIN_TIENDA = 'Sin tienda';
