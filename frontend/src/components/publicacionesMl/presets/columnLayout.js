/**
 * The column layout of a Publicaciones ML view (pubml-columnas-presets S1, S2): which columns show, in which order
 * and how wide (L60), as the server keeps it (`{ visibility: { key: bool }, order: [key], widths?: { key: px } }`,
 * `GET/PUT /ml-publications/layouts`). A layout without `widths` (saved before they existed) sizes every column by
 * default, and a layout with none sized is written without the key, as before.
 *
 * A saved layout is a hint, never a contract: the columns a view has change with permissions, filters (the SKU
 * divergence column), the price mode and new releases. So every reading here starts from the view's own columns in
 * their default order and only takes from the save what still makes sense:
 *  - an unknown or removed key is ignored;
 *  - a column the save does not know joins its group, else goes right after the one it follows by default;
 *  - the first column (Publicación / Producto) stays first and always shows;
 *  - every other column goes where the save puts it, out of its group (Ventas, Markup, Stock...) too: the owner moves
 *    columns at will (09/12), and a group split in two runs repeats its header over each.
 */

// The server's key rule (`^[a-z0-9_]{1,64}$`) and its cap per map/list.
const KEY_PATTERN = /^[a-z0-9_]{1,64}$/;
const MAX_KEYS = 200;
// The server's width range (px): a dragged width is kept inside it.
export const MIN_COLUMN_WIDTH = 40;
export const MAX_COLUMN_WIDTH = 2000;

const validKey = (key) => typeof key === 'string' && KEY_PATTERN.test(key);
const validWidth = (width) => Number.isInteger(width) && width >= MIN_COLUMN_WIDTH && width <= MAX_COLUMN_WIDTH;

/** `width` rounded into the server's range. */
export const clampWidth = (width) => Math.min(MAX_COLUMN_WIDTH, Math.max(MIN_COLUMN_WIDTH, Math.round(width)));

function sanitizeWidths(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
  return Object.fromEntries(Object.entries(raw).filter(([key, width]) => validKey(key) && validWidth(width)));
}

/**
 * Where a column the save lacks goes: next to a placed column of its group (after the one it follows in it, else
 * before the one it precedes), so a release adding a column to a group keeps it there; without one, right after the
 * column it follows by default (or first).
 */
function insertNew(result, columns, index) {
  const column = columns[index];
  const placed = (other) => result.includes(other.key);
  const sameGroup = (other) => Boolean(column.group) && other.group === column.group && placed(other);
  const after = columns.slice(0, index).reverse().find(sameGroup);
  const ahead = after ? undefined : columns.slice(index + 1).find(sameGroup);
  if (ahead) return result.splice(result.indexOf(ahead.key), 0, column.key);
  const previous = after ?? columns.slice(0, index).reverse().find(placed);
  return result.splice(previous ? result.indexOf(previous.key) + 1 : 0, 0, column.key);
}

/** The keys of `columns` in the saved order, under the rules above. */
export function resolveOrder(columns, savedOrder) {
  if (columns.length === 0) return [];
  const saved = Array.isArray(savedOrder) ? savedOrder.filter(validKey) : [];
  const rest = columns.slice(1);
  const keys = new Set(rest.map((column) => column.key));
  const result = [...new Set(saved)].filter((key) => keys.has(key));
  rest.forEach((column, index) => {
    if (!result.includes(column.key)) insertNew(result, rest, index);
  });
  return [columns[0].key, ...result];
}

/** Every column's visibility: the saved choice, else the default (`defaults[key]`, visible when absent). */
export function resolveVisibility(columns, defaults = {}, savedVisibility) {
  const saved = savedVisibility && typeof savedVisibility === 'object' ? savedVisibility : {};
  return Object.fromEntries(
    columns.map((column, index) => {
      if (index === 0) return [column.key, true];
      const choice = saved[column.key];
      return [column.key, typeof choice === 'boolean' ? choice : (defaults[column.key] ?? true)];
    }),
  );
}

/** The widths the user gave the view's `columns` (px); a column without one takes its default width. */
export function resolveWidths(columns, savedWidths) {
  const saved = sanitizeWidths(savedWidths);
  return Object.fromEntries(columns.filter((column) => column.key in saved).map((column) => [column.key, saved[column.key]]));
}

/** A layout as the server may send it (`widths` only when some column is sized), or null when it is not one. */
export function sanitizeLayout(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const visibility = Object.fromEntries(
    Object.entries(raw.visibility && typeof raw.visibility === 'object' ? raw.visibility : {}).filter(
      ([key, value]) => validKey(key) && typeof value === 'boolean',
    ),
  );
  const order = [...new Set(Array.isArray(raw.order) ? raw.order.filter(validKey) : [])];
  const widths = sanitizeWidths(raw.widths);
  return Object.keys(widths).length > 0 ? { visibility, order, widths } : { visibility, order };
}

/**
 * `order` with the keys of `previous` it lacks (columns of another price mode, a filter's column...) kept right
 * after the key they followed, so a view's other shapes keep their places too.
 */
function carryOrder(order, previous) {
  const result = [...order];
  previous.forEach((key, index) => {
    if (result.includes(key)) return;
    const before = previous.slice(0, index).reverse().find((earlier) => result.includes(earlier));
    result.splice(before === undefined ? 0 : result.indexOf(before) + 1, 0, key);
  });
  return result;
}

/**
 * The body a layout is saved with: the current choices over the saved ones, within the server's limits. `widths` is
 * the whole map to keep (by default the saved one); it is left out when no column is sized.
 */
export function layoutPayload(saved, visibility, order, widths = saved?.widths) {
  // The current columns always fit; keys only the saved layout still carries fill what is left of the cap.
  const isEntry = ([key, value]) => validKey(key) && typeof value === 'boolean';
  const current = Object.entries(visibility).filter(isEntry).slice(0, MAX_KEYS);
  const carried = Object.entries(saved?.visibility ?? {})
    .filter((entry) => isEntry(entry) && !(entry[0] in visibility))
    .slice(0, MAX_KEYS - current.length);
  const currentOrder = new Set(order.filter(validKey));
  let room = MAX_KEYS - currentOrder.size;
  const layout = {
    visibility: Object.fromEntries([...current, ...carried]),
    order: carryOrder(order, saved?.order ?? [])
      .filter(validKey)
      .filter((key) => currentOrder.has(key) || room-- > 0),
  };
  const sized = Object.entries(sanitizeWidths(widths)).slice(0, MAX_KEYS);
  return sized.length > 0 ? { ...layout, widths: Object.fromEntries(sized) } : layout;
}

const sameList = (a, b) => a.length === b.length && a.every((item, index) => item === b[index]);

/** Whether `saved` shows `columns` exactly as `visibility`, `order` and `widths` do (a width absent = default). */
export function layoutMatches(columns, defaults, saved, visibility, order, widths = {}) {
  const layout = sanitizeLayout(saved);
  const theirs = resolveVisibility(columns, defaults, layout?.visibility);
  const theirWidths = resolveWidths(columns, layout?.widths);
  return (
    sameList(resolveOrder(columns, layout?.order), order) &&
    columns.every((column) => theirs[column.key] === visibility[column.key] && theirWidths[column.key] === widths[column.key])
  );
}
