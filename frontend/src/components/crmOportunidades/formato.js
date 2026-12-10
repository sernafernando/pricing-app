const ENTERO = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const FECHA = new Intl.DateTimeFormat('es-AR', { dateStyle: 'short', timeZone: 'America/Argentina/Buenos_Aires' });

/** Whole pesos with a plain space after the sign ("$ 1.400.000"), as the CRM sheets showed them. */
export const pesos = (n) => `$ ${ENTERO.format(Math.round(Number(n) || 0))}`;

/** A date (YYYY-MM-DD) or an instant, as dd/mm/aa. A bare date is read as that calendar day, not UTC midnight. */
export const fecha = (valor) => {
  if (!valor) return '';
  const instante = /^\d{4}-\d{2}-\d{2}$/.test(valor) ? new Date(`${valor}T12:00:00-03:00`) : new Date(valor);
  return FECHA.format(instante);
};

/** The name a card and its modal show: the GBP customer, else the prospect's company. */
export const nombre = (o) => o.cliente || o.empresa || `Oportunidad ${o.id}`;

/** The message of a refused request: the app's `{error: {message}}`, else FastAPI's `detail`, else the fallback. */
export function motivo(error, porDefecto) {
  const data = error?.response?.data;
  if (data?.error?.message) return data.error.message;
  if (typeof data?.detail === 'string') return data.detail;
  if (Array.isArray(data?.detail) && data.detail[0]?.msg) return data.detail[0].msg;
  return porDefecto;
}

/** The stages a card may be moved to or loaded in: the active ones in funnel order. */
export const etapasActivas = (etapas) => etapas.filter((e) => e.activa).sort((a, b) => a.orden - b.orden);

const SOLO_DETALLE = new Set(['historial', 'ultimo_contacto', 'ultimo_contacto_canal', 'dias_sin_contacto']);

/** An opportunity as the list returns it: a PUT answers with the detail, whose extra fields a board card drops. */
export const sinDetalle = (detalle) => Object.fromEntries(Object.entries(detalle).filter(([clave]) => !SOLO_DETALLE.has(clave)));
