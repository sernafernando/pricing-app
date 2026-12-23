/**
 * The panels of a Métricas screen (metricas-auditoria S7, owner: "TODOS los paneles sean ocultables y movibles"):
 * their order, the ones removed and the ones folded (only their title shows). Kept per user as a column layout
 * (`/ml-publications/layouts/paneles_*`): `order`, `visibility` (false = removed) and `plegados`.
 */

/** The defaults for `ids`: every panel shown, unfolded, in that order. */
export function defaultLayout(ids) {
  return { orden: [...ids], quitados: [], plegados: [] };
}

/** The layout from a saved column layout: unknown panels are dropped, panels the save does not know (new ones) keep
 * their default place after the saved ones, or go right under the panel `after` names for them ({ id: panel });
 * nothing saved is the defaults. */
export function fromColumns(columns, ids, after = {}) {
  if (!columns || !Array.isArray(columns.order)) return defaultLayout(ids);
  const known = new Set(ids);
  const saved = columns.order.filter((id, i, all) => known.has(id) && all.indexOf(id) === i);
  const orden = [...saved, ...ids.filter((id) => !saved.includes(id) && !after[id])];
  for (const id of ids) if (!orden.includes(id)) orden.splice(orden.indexOf(after[id]) + 1, 0, id);
  const quitados = Object.entries(columns.visibility ?? {})
    .filter(([id, shown]) => shown === false && known.has(id))
    .map(([id]) => id);
  const plegados = (columns.plegados ?? []).filter((id) => known.has(id));
  return { orden, quitados, plegados };
}

/** The column layout the server keeps for `layout`. */
export function toColumns(layout) {
  return {
    visibility: Object.fromEntries(layout.orden.map((id) => [id, !layout.quitados.includes(id)])),
    order: [...layout.orden],
    plegados: [...layout.plegados],
  };
}

const toggled = (list, id) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

export const toggleRemoved = (layout, id) => ({ ...layout, quitados: toggled(layout.quitados, id) });
export const toggleFolded = (layout, id) => ({ ...layout, plegados: toggled(layout.plegados, id) });

/** `layout` with panel `id` swapped with its neighbour among `present` (the panels the screen shows now) one step up
 * (-1) or down (+1); `layout` itself at either end. */
export function move(layout, id, step, present = layout.orden) {
  const shown = layout.orden.filter((x) => present.includes(x) && !layout.quitados.includes(x));
  const i = shown.indexOf(id);
  const other = shown[i + step];
  if (i < 0 || other === undefined) return layout;
  const orden = [...layout.orden];
  const a = orden.indexOf(id);
  const b = orden.indexOf(other);
  [orden[a], orden[b]] = [orden[b], orden[a]];
  return { ...layout, orden };
}

/** `layout` with the panels in `ids` (the picker's new order) in that order; the ones the picker does not list (another
 * view's) keep their place. */
export function reorder(layout, ids) {
  const moved = ids.filter((id) => layout.orden.includes(id));
  const next = [...moved];
  return { ...layout, orden: layout.orden.map((id) => (moved.includes(id) ? next.shift() : id)) };
}
