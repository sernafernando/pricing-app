/**
 * WhatsApp folders and flags (owner L6-L8, handoffs/whatsapp-carpetas-plan.md): each user's folders (a chat sits in at
 * most one of them, else in the inbox) and flags, personal or global. Pure helpers of the inbox screen; the backend
 * checks the same rules again.
 */

/** Rail entries besides my folders: every chat (the default, the list as it was before folders) and the inbox. */
export const TODOS = 'todos';
export const BANDEJA = 'bandeja';

/** The backend's flag palette (CHECK in `whatsapp_etiquetas`), in order; the screen maps each one to a theme token. */
export const COLORES = [
  { key: 'rojo', label: 'Rojo' },
  { key: 'naranja', label: 'Naranja' },
  { key: 'amarillo', label: 'Amarillo' },
  { key: 'verde', label: 'Verde' },
  { key: 'azul', label: 'Azul' },
  { key: 'violeta', label: 'Violeta' },
  { key: 'gris', label: 'Gris' },
];

export const LARGO_NOMBRE = 40;

/** The `GET /whatsapp/chats` parameters of a folder (TODOS, BANDEJA or an id) and a flag id (or null). */
export function paramsOrganizacion(carpeta, etiqueta) {
  const params = {};
  if (carpeta !== TODOS) params.carpeta = carpeta;
  if (etiqueta != null) params.etiqueta = etiqueta;
  return params;
}

/** `{total, sin_responder}` of the inbox (BANDEJA) or a folder in the list's `carpetas` counts; null if absent. */
export function conteoDe(carpetas, carpeta) {
  const id = carpeta === BANDEJA ? null : carpeta;
  if (!Array.isArray(carpetas)) return null;
  // A folder the counts do not name yet was just created: it is empty.
  const fila = carpetas.find((c) => c.carpeta_id === id);
  return fila ? { total: fila.total, sin_responder: fila.sin_responder } : { total: 0, sin_responder: 0 };
}

const comparar = (a, b) => a.localeCompare(b, 'es', { sensitivity: 'base' });

/** Global flags first, then by name (case and accents ignored), as the backend lists them. */
export function ordenarEtiquetas(etiquetas) {
  return [...etiquetas].sort((a, b) => Number(b.global) - Number(a.global) || comparar(a.nombre, b.nombre));
}

const clave = (nombre) => nombre.trim().toLocaleLowerCase('es');

/**
 * Whether `nombre` is taken (case and surrounding spaces ignored, like the backend's unique index), leaving out the
 * item `excluir` being renamed. With `global` (true / false) a flag is compared only with the flags of its kind: the
 * globals among themselves, mine among mine; undefined compares with the whole list (folders).
 */
export function nombreRepetido(lista, nombre, excluir = null, global = undefined) {
  const buscado = clave(nombre);
  return lista.some(
    (item) => item.id !== excluir && (global === undefined || Boolean(item.global) === global) && clave(item.nombre) === buscado,
  );
}

/** My flags are mine to edit; a global one only with `whatsapp.etiquetas_globales` (owner L8). */
export function editable(etiqueta, puedeGlobales) {
  return !etiqueta.global || puedeGlobales;
}

/** My folders in the rail's order: by `orden`, ties by name (the backend's order). */
export function ordenarCarpetas(carpetas) {
  return [...carpetas].sort((a, b) => a.orden - b.orden || comparar(a.nombre, b.nombre));
}

/**
 * The `{id, orden}` changes that move folder `id` one place up (`paso` -1) or down (+1): it swaps orders with its
 * neighbour; when both share an order (ties go by name), the folders are numbered 0..n in the new order and only the
 * ones whose order changes are sent. Never a negative order (the backend refuses it). Empty at either end.
 */
export function intercambio(carpetas, id, paso) {
  const orden = ordenarCarpetas(carpetas);
  const i = orden.findIndex((c) => c.id === id);
  const vecina = orden[i + paso];
  if (i < 0 || !vecina) return [];
  const actual = orden[i];
  if (actual.orden !== vecina.orden) {
    return [
      { id, orden: vecina.orden },
      { id: vecina.id, orden: actual.orden },
    ];
  }
  const nuevo = [...orden];
  [nuevo[i], nuevo[i + paso]] = [vecina, actual];
  return nuevo.flatMap((c, posicion) => (c.orden === posicion ? [] : [{ id: c.id, orden: posicion }]));
}
