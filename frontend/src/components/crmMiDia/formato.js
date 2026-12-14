/** CRM → Mi día: the five classes with their keys, the day arithmetic and the list order. */

const BUSINESS_TZ = 'America/Argentina/Buenos_Aires';

/** The five classes of an answered item (plan §9), key 1..5, the same order as the backend's TIPOS. */
export const CLASES = [
  { tipo: 'contacto_efectivo', label: 'Contacto efectivo', contador: 'contactos_efectivos' },
  { tipo: 'prospecto_nuevo', label: 'Prospecto nuevo', contador: 'prospectos_nuevos' },
  { tipo: 'cotizacion', label: 'Cotización', contador: 'cotizaciones' },
  { tipo: 'seguimiento', label: 'Seguimiento', contador: 'seguimientos' },
  { tipo: 'incidente', label: 'Incidente', contador: 'incidentes' },
].map((clase, i) => ({ ...clase, tecla: String(i + 1) }));

/** An unanswered chat that did not need an answer (owner L5): "Listo (no requiere respuesta)", key 0. */
export const NO_CORRESPONDIA = 'no_correspondia';
/** An unanswered chat the seller answered by mail instead (owner 2026-12-11), key 9. */
export const CONTACTADO_MAIL = 'contactado_mail';

/**
 * The marks that close an unanswered chat without a WhatsApp reply, shared with the WhatsApp inbox: keys 9 and 0,
 * next to the five classes. The team view counts each one apart.
 */
export const CIERRES = [
  { tipo: CONTACTADO_MAIL, tecla: '9', label: 'Contactado por mail' },
  { tipo: NO_CORRESPONDIA, tecla: '0', label: 'Listo (no requiere respuesta)' },
];
export const esCierre = (tipo) => CIERRES.some((c) => c.tipo === tipo);
/** The closes an item takes: both on a chat; only "Listo" on a customer's mail (owner 14/12); none on a call. */
export const cierresDe = (item) =>
  item.origen === 'whatsapp' ? CIERRES : item.origen === 'mail' ? CIERRES.filter((c) => c.tipo === NO_CORRESPONDIA) : [];

/** Today's Buenos Aires day as `YYYY-MM-DD` (en-CA formats it that way). */
export const hoy = (ahora = new Date()) =>
  new Intl.DateTimeFormat('en-CA', { timeZone: BUSINESS_TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(ahora);

/** `fecha` moved `dias` days, on the calendar (noon UTC keeps it clear of any offset). */
export const correr = (fecha, dias) => {
  const d = new Date(`${fecha}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + dias);
  return d.toISOString().slice(0, 10);
};

export const hora = (iso) =>
  iso ? new Intl.DateTimeFormat('es-AR', { timeZone: BUSINESS_TZ, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(iso)) : '';

/** A chat or a customer's mail nobody answered nor marked: it goes first and waits for a reply (or, a chat, the 0 key). */
export const sinResponder = (item) =>
  (item.origen === 'whatsapp' || item.origen === 'mail') && item.requiere_respuesta && !item.respondida && !esCierre(item.tipo);

/** The unanswered chats first; the rest keeps the API order (calls oldest first, then conversations). */
export const ordenar = (items) => [...items.filter(sinResponder), ...items.filter((i) => !sinResponder(i))];

export const clave = (item) => `${item.origen}-${item.id}`;

export const minutos = (valor) => `${valor.toLocaleString('es-AR', { maximumFractionDigits: 1 })} min`;

/** The Monday of `fecha`'s week (the team view opens on this week). */
export const lunes = (fecha) => {
  const dia = new Date(`${fecha}T12:00:00Z`).getUTCDay(); // 0 Sunday … 6 Saturday
  return correr(fecha, dia === 0 ? -6 : 1 - dia);
};

/** `fecha` as a short day for a table: "mié 09/12". */
export const diaCorto = (fecha) => {
  const d = new Date(`${fecha}T12:00:00Z`);
  const semana = new Intl.DateTimeFormat('es-AR', { timeZone: 'UTC', weekday: 'short' }).format(d).replace('.', '');
  return `${semana} ${fecha.slice(8, 10)}/${fecha.slice(5, 7)}`;
};
