/**
 * The WhatsApp inbox's sections on a desktop screen (owner 04/12: "la vista de whatsapp tendría que poderse mover cada
 * sección a gusto del que la usa"): their order and the width of the chat list and the customer panel. The
 * conversation always takes the rest. Saved per user as a column layout (`/ml-publications/layouts/whatsapp`).
 * The folders column (owner 22/12: "se puede ordenar las columnas noes la de carpetas, y tampoco se puede achicar")
 * moves like the others and has a fixed width: 200 px, or a 52 px rail of icons when folded (`plegados`).
 */
export const SECCIONES = ['carpetas', 'lista', 'conversacion', 'panel'];
export const NOMBRES = { carpetas: 'Carpetas', lista: 'Chats', conversacion: 'Conversación', panel: 'Cliente' };
export const LIMITES = { lista: [240, 560], panel: [280, 600] };
export const CONVERSACION_MIN = 360;
export const CARPETAS_ANCHO = 200;
export const CARPETAS_PLEGADA = 52;
export const SECCIONES_PREDETERMINADAS = {
  orden: ['carpetas', 'lista', 'conversacion', 'panel'],
  anchos: { lista: 320, panel: 340 },
  carpetasPlegada: false,
};

const acotar = (valor, [min, max]) => Math.min(max, Math.max(min, Math.round(valor)));

/** The px width of section `k` (not the conversation, which takes the rest). */
export function anchoDe(s, k) {
  if (k === 'carpetas') return s.carpetasPlegada ? CARPETAS_PLEGADA : CARPETAS_ANCHO;
  return s.anchos[k];
}

/** The px the fixed-width sections of `visibles` take, but `excepto`. */
const ocupado = (s, visibles, excepto) =>
  visibles.filter((k) => k !== excepto && k !== 'conversacion').reduce((suma, k) => suma + anchoDe(s, k), 0);

/** The CSS grid columns for `s`, in its order: px for the folders, the list and the panel, the rest for the conversation. */
export function columnasGrilla(s) {
  return s.orden.map((k) => (k === 'conversacion' ? 'minmax(0, 1fr)' : `${anchoDe(s, k)}px`)).join(' ');
}

const esOrden = (orden, claves) => Array.isArray(orden) && orden.length === claves.length && claves.every((k) => orden.includes(k));

/** The sections from a saved column layout; nothing saved, an unknown or repeated order, or a missing width fall back
 * to the defaults, and a width out of its limits is brought back inside them. A layout saved before the folders column
 * existed keeps its order, with the folders first. */
export function desdeColumnas(columnas) {
  let orden = columnas?.order;
  if (esOrden(orden, SECCIONES.slice(1))) orden = ['carpetas', ...orden];
  const valido = esOrden(orden, SECCIONES);
  const anchos = { ...SECCIONES_PREDETERMINADAS.anchos };
  for (const k of Object.keys(LIMITES)) {
    const w = columnas?.widths?.[k];
    if (Number.isFinite(w)) anchos[k] = acotar(w, LIMITES[k]);
  }
  const carpetasPlegada = Array.isArray(columnas?.plegados) && columnas.plegados.includes('carpetas');
  return { orden: valido ? [...orden] : [...SECCIONES_PREDETERMINADAS.orden], anchos, carpetasPlegada };
}

/** The column layout the server keeps for `s`. */
export function aColumnas(s) {
  return {
    visibility: Object.fromEntries(SECCIONES.map((k) => [k, true])),
    order: [...s.orden],
    widths: { ...s.anchos },
    plegados: s.carpetasPlegada ? ['carpetas'] : [],
  };
}

/** `s` with section `clave` moved one place left (-1) or right (+1) among the sections shown (`visibles`; one left out,
 * like the folders when they cannot be read, is skipped); `s` itself when it is already at that end. */
export function mover(s, clave, paso, visibles = s.orden) {
  const v = visibles.indexOf(clave);
  const vecino = visibles[v + paso];
  if (v < 0 || vecino === undefined) return s;
  const orden = [...s.orden];
  const i = orden.indexOf(clave);
  const j = orden.indexOf(vecino);
  [orden[i], orden[j]] = [orden[j], orden[i]];
  return { ...s, orden };
}

/** `s` with the folders column folded (`plegada` true) or unfolded; `s` itself when it already is. */
export function plegarCarpetas(s, plegada) {
  return Boolean(s.carpetasPlegada) === plegada ? s : { ...s, carpetasPlegada: plegada };
}

/** The widest section `clave` (the list or the panel) can be on a `total` px wide page: its own limit, leaving the
 * conversation at least CONVERSACION_MIN px beside the other sections shown (`visibles`; a hidden panel takes no room). */
export function maximo(s, clave, total, visibles = s.orden) {
  const [min, max] = LIMITES[clave];
  const otros = ocupado(s, visibles, clave);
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
  let sobra = ocupado(s, s.orden) + CONVERSACION_MIN - total;
  if (!(sobra > 0)) return s;
  const anchos = { ...s.anchos };
  for (const k of ['panel', 'lista'].filter((c) => s.orden.includes(c))) {
    const cede = Math.min(sobra, anchos[k] - LIMITES[k][0]);
    anchos[k] -= cede;
    sobra -= cede;
  }
  return { ...s, anchos };
}
