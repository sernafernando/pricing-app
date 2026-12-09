/**
 * The WhatsApp inbox's sections on a desktop screen (owner 04/12: "la vista de whatsapp tendría que poderse mover cada
 * sección a gusto del que la usa"): their order and the width of the chat list and the customer panel. The
 * conversation always takes the rest. Saved per user as a column layout (`/ml-publications/layouts/whatsapp`).
 */
export const SECCIONES = ['lista', 'conversacion', 'panel'];
export const NOMBRES = { lista: 'Chats', conversacion: 'Conversación', panel: 'Cliente' };
export const LIMITES = { lista: [240, 560], panel: [280, 600] };
export const CONVERSACION_MIN = 360;
export const SECCIONES_PREDETERMINADAS = { orden: ['lista', 'conversacion', 'panel'], anchos: { lista: 320, panel: 340 } };

const acotar = (valor, [min, max]) => Math.min(max, Math.max(min, Math.round(valor)));

/** The CSS grid columns for `s`, in its order: px for the list and the panel, the rest for the conversation. */
export function columnasGrilla(s) {
  return s.orden.map((k) => (k === 'conversacion' ? 'minmax(0, 1fr)' : `${s.anchos[k]}px`)).join(' ');
}

/** The sections from a saved column layout; nothing saved, an unknown or repeated order, or a missing width fall back
 * to the defaults, and a width out of its limits is brought back inside them. */
export function desdeColumnas(columnas) {
  const orden = columnas?.order;
  const valido = Array.isArray(orden) && orden.length === SECCIONES.length && SECCIONES.every((k) => orden.includes(k));
  const anchos = { ...SECCIONES_PREDETERMINADAS.anchos };
  for (const k of Object.keys(LIMITES)) {
    const w = columnas?.widths?.[k];
    if (Number.isFinite(w)) anchos[k] = acotar(w, LIMITES[k]);
  }
  return { orden: valido ? [...orden] : [...SECCIONES_PREDETERMINADAS.orden], anchos };
}

/** The column layout the server keeps for `s`. */
export function aColumnas(s) {
  return {
    visibility: Object.fromEntries(SECCIONES.map((k) => [k, true])),
    order: [...s.orden],
    widths: { ...s.anchos },
  };
}

/** `s` with section `clave` moved one place left (-1) or right (+1); `s` itself when it is already at that end. */
export function mover(s, clave, paso) {
  const i = s.orden.indexOf(clave);
  const j = i + paso;
  if (i < 0 || j < 0 || j >= s.orden.length) return s;
  const orden = [...s.orden];
  [orden[i], orden[j]] = [orden[j], orden[i]];
  return { ...s, orden };
}

/** The widest section `clave` (the list or the panel) can be on a `total` px wide page: its own limit, leaving the
 * conversation at least CONVERSACION_MIN px beside the other sections shown (`visibles`; a hidden panel takes no room). */
export function maximo(s, clave, total, visibles = s.orden) {
  const [min, max] = LIMITES[clave];
  const otros = visibles.filter((k) => k !== clave && LIMITES[k]).reduce((suma, k) => suma + s.anchos[k], 0);
  return Math.max(min, Math.min(max, total - otros - CONVERSACION_MIN));
}

/** `s` with section `clave` (the list or the panel) `ancho` px wide, between its minimum and `maximo`. */
export function redimensionar(s, clave, ancho, total, visibles = s.orden) {
  if (!LIMITES[clave]) return s;
  const nuevo = acotar(ancho, [LIMITES[clave][0], maximo(s, clave, total, visibles)]);
  return nuevo === s.anchos[clave] ? s : { ...s, anchos: { ...s.anchos, [clave]: nuevo } };
}

/** `s` as painted on a `total` px wide page: when the sections shown do not leave the conversation CONVERSACION_MIN px
 * (a wide list set while the panel was hidden, or a narrower window), the panel gives way first and then the list,
 * never below their minimums. What the user saved is not changed; `s` itself when nothing has to give way. */
export function ajustar(s, total) {
  let sobra = s.orden.filter((k) => LIMITES[k]).reduce((suma, k) => suma + s.anchos[k], 0) + CONVERSACION_MIN - total;
  if (!(sobra > 0)) return s;
  const anchos = { ...s.anchos };
  for (const k of ['panel', 'lista'].filter((c) => s.orden.includes(c))) {
    const cede = Math.min(sobra, anchos[k] - LIMITES[k][0]);
    anchos[k] -= cede;
    sobra -= cede;
  }
  return { ...s, anchos };
}
