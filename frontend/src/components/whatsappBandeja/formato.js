/**
 * Display helpers of the WhatsApp inbox (WAHA bandeja B3): times in Buenos Aires, waiting time, chips and names.
 */

const ZONA = 'America/Argentina/Buenos_Aires';
const HORA = new Intl.DateTimeFormat('es-AR', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: ZONA });
const DIA_CORTO = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', timeZone: ZONA });
const DIA_LARGO = new Intl.DateTimeFormat('es-AR', { weekday: 'long', day: 'numeric', month: 'long', timeZone: ZONA });
const CLAVE_DIA = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: ZONA });

export const claveDia = (iso) => CLAVE_DIA.format(new Date(iso));
export const hora = (iso) => HORA.format(new Date(iso));

const diasAntes = (iso, ahora) => {
  const uno = Date.parse(`${claveDia(iso)}T00:00:00Z`);
  const otro = Date.parse(`${claveDia(ahora)}T00:00:00Z`);
  return Math.round((otro - uno) / 86400000);
};

/** The list's time: HH:MM today, "Ayer", else dd/mm. */
export function cuando(iso, ahora = new Date()) {
  if (!iso) return '';
  const dias = diasAntes(iso, ahora);
  if (dias <= 0) return hora(iso);
  if (dias === 1) return 'Ayer';
  return DIA_CORTO.format(new Date(iso));
}

/** A moment: "14:32" today, else "22/12 14:32". */
export const fechaHora = (iso, ahora = new Date()) =>
  diasAntes(iso, ahora) === 0 ? hora(iso) : `${DIA_CORTO.format(new Date(iso))} ${hora(iso)}`;

/** The thread's day rule: "Hoy", "Ayer", else "Jueves 27 de noviembre". */
export function dia(iso, ahora = new Date()) {
  const dias = diasAntes(iso, ahora);
  if (dias <= 0) return 'Hoy';
  if (dias === 1) return 'Ayer';
  const texto = DIA_LARGO.format(new Date(iso)).replace(',', '');
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}

/** How long the customer has waited: "18 min", "1 h 05", "5 h", "2 d". */
export function espera(desde, ahora = new Date()) {
  const minutos = Math.max(0, Math.floor((ahora - new Date(desde)) / 60000));
  if (minutos < 60) return `${minutos} min`;
  const horas = Math.floor(minutos / 60);
  if (horas >= 48) return `${Math.floor(horas / 24)} d`;
  const resto = minutos % 60;
  return resto ? `${horas} h ${String(resto).padStart(2, '0')}` : `${horas} h`;
}

/** +54 9 11 5555-0142 for Argentine mobiles; other numbers as +digits. */
export function telefono(digitos) {
  const d = String(digitos ?? '');
  const m = d.match(/^549(11|\d{3,4})(\d{3,4})(\d{4})$/);
  if (m && m[1].length + m[2].length === 6) return `+54 9 ${m[1]} ${m[2]}-${m[3]}`;
  return d ? `+${d}` : '';
}

export const ESTADOS = {
  vinculado: { texto: 'Vinculado', tono: 'ok' },
  pendiente: { texto: 'Por vincular', tono: 'aviso' },
  prospecto: { texto: 'Prospecto', tono: 'info' },
  no_cliente: { texto: 'Descartado', tono: 'neutro' },
  interno: { texto: 'Interno', tono: 'neutro' },
};

export const FUENTES = {
  gbp: 'GBP',
  pricing: 'asignado en Pricing',
  telefono: 'dueño de la línea',
};

/** The chat's title: the linked customer, else the WhatsApp name, else the number. */
export const titulo = (c) => c.cliente || c.nombre || telefono(c.telefono);

/** Two initials for the avatar; none for a bare number. */
export function iniciales(c) {
  const base = c.cliente || c.nombre;
  if (!base) return '';
  const palabras = base.replace(/[^\p{L}\s]/gu, ' ').split(/\s+/).filter(Boolean);
  return palabras.slice(0, 2).map((p) => p[0].toUpperCase()).join('');
}

// One id per attempt: a retry of the same text reuses it, so the backend (W1) never sends it twice.
export function nuevoId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  const b = globalThis.crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

const TIPOS_MEDIA = {
  image: 'Imagen',
  video: 'Video',
  audio: 'Audio',
  ptt: 'Audio',
  voice: 'Audio',
  document: 'Documento',
  sticker: 'Sticker',
  location: 'Ubicación',
  vcard: 'Contacto',
  contactMessage: 'Contacto',
  contactsArrayMessage: 'Contactos',
};

/** A contact card: one contact or several. */
export const esTarjeta = (m) => m.tipo === 'contactMessage' || m.tipo === 'contactsArrayMessage';

export const nombreMedia = (tipo, mimetype) => {
  if (mimetype === 'application/pdf') return 'Documento PDF';
  if (TIPOS_MEDIA[tipo]) return TIPOS_MEDIA[tipo];
  if (mimetype?.startsWith('image/')) return 'Imagen';
  if (mimetype?.startsWith('audio/')) return 'Audio';
  if (mimetype?.startsWith('video/')) return 'Video';
  return 'Archivo';
};

const PESOS = new Intl.NumberFormat('es-AR', { style: 'currency', currency: 'ARS', maximumFractionDigits: 0 });

/** An amount in pesos without cents: "$ 4.812.350". */
export const pesos = (n) => PESOS.format(Math.round(n ?? 0)).replace(/\u00a0/g, ' ');

export function tamano(bytes) {
  if (!bytes) return '';
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;
}

// The API's error envelope is `{error: {code, message}}` (app/core/exceptions.py).
// The API reason: the error envelope's message, a `detail` string, or FastAPI's 422 list (`[{msg}]`, its
// "Value error, " prefix dropped). Never an object's "[object Object]".
export const INCIERTO = 'Puede que se haya enviado. Revisá el chat antes de reintentar.';

/**
 * A send that may have gone out: W1 answers `codigo: 'envio_incierto'` (on a 502 or a 504); a 504 without a code is
 * treated the same. It is not "No se envió": the thread is asked again and no blind retry is offered.
 */
export const envioIncierto = (error) => {
  const status = error?.response?.status;
  return error?.response?.data?.codigo === 'envio_incierto' || status === 504;
};

export const motivo = (error, porDefecto) => {
  const data = error?.response?.data;
  if (data?.error?.message) return data.error.message;
  const detail = data?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail)) {
    const mensajes = detail
      .map((d) => (typeof d === 'string' ? d : d?.msg))
      .filter((m) => typeof m === 'string' && m)
      .map((m) => m.replace(/^Value error, /, ''));
    if (mensajes.length) return mensajes.join('. ');
  }
  if (typeof detail?.detail === 'string' && detail.detail) return detail.detail;
  if (typeof detail?.message === 'string' && detail.message) return detail.message;
  return porDefecto;
};

// http(s) links only: any other scheme (javascript:, data:, file:) stays plain text.
const URL_RE = /https?:\/\/[^\s<>"]+/gi;
const FINAL = /[.,;:!?\]}'"]+$/; // punctuation that closes the sentence, not the link

/** The link without the punctuation after it; a closing parenthesis stays when the link opened it (Wikipedia_(x)). */
function sinFinal(url) {
  let limpio = url.replace(FINAL, '');
  while (limpio.endsWith(')') && limpio.split('(').length < limpio.split(')').length) {
    limpio = limpio.slice(0, -1).replace(FINAL, '');
  }
  return limpio;
}

/** The text split into plain parts and http(s) links, trailing punctuation left out of the link. */
export function partes(texto) {
  const out = [];
  let desde = 0;
  for (const m of texto.matchAll(URL_RE)) {
    const url = sinFinal(m[0]);
    if (m.index > desde) out.push({ texto: texto.slice(desde, m.index) });
    out.push({ url });
    desde = m.index + url.length;
  }
  if (desde < texto.length) out.push({ texto: texto.slice(desde) });
  return out;
}

/** The two marks that close an unanswered chat without a WhatsApp reply, shared with CRM → Mi día. */
export const CIERRES = {
  contactado_mail: 'Contactado por mail',
  no_correspondia: 'Listo (no requiere respuesta)',
};
const LISTO_DEL_SISTEMA = 'Listo · lo marcó el sistema';
/** The closing mark as shown on a chat (inbox) or an item (Mi día): the system's own ("gracias", "ok", a sticker) says so. */
export const etiquetaCierre = (tipo, delSistema) => (delSistema ? LISTO_DEL_SISTEMA : CIERRES[tipo]);
