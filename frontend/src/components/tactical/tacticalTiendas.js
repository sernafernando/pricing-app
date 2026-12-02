/**
 * Official-store / channel scope for Nuevo tactical (tacticals-tienda).
 * Groups by `clave` expand to every store_id; channels are synthetic targets.
 */

/**
 * The store picker, the shared-cap toggle and their preview are shown, and the scope sent, only once the sell out and
 * sell in engines honour it (tacticals-tienda T3/T4, both in). Off, a new tactical omits the scope and the API gives it
 * today's reach.
 */
export const ALCANCE_POR_TIENDA = true;

/**
 * A new tactical's scope: today's reach (every ML sale, with or without an official store, outside sales and Tienda
 * Nube, one shared cap), as an existing one got. Narrowing stores and per-store caps are the user's choice.
 */
/**
 * The picker (owner 2026-12-02: "ml, web, por fuera, y luego ml tiene el filtro de tienda dentro"): `ML` in the form's
 * `tiendaKeys` is the Mercado Libre box, with `todasTiendas` its "Todas las tiendas oficiales" (else the store keys
 * inside it); `tienda_nube` and `fuera` are the other two channels.
 */
export const ML = 'ml';

export const ALCANCE_INICIAL = { todasTiendas: true, topeCompartido: true, tiendaKeys: [ML, 'tienda_nube', 'fuera'] };

/** The channels a tactical reaches besides Mercado Libre (also the markup context picker's). */
export const CANALES_TACTICAL = [
  { value: 'fuera', label: 'Por fuera' },
  { value: 'tienda_nube', label: 'Tienda Nube' },
];

/** The picker's boxes, in the owner's order. */
export const CANALES_PICKER = [
  { value: ML, label: 'Mercado Libre' },
  { value: 'tienda_nube', label: 'Web (Tienda Nube)' },
  { value: 'fuera', label: 'Por fuera' },
];

export const esCanal = (key) => CANALES_TACTICAL.some((c) => c.value === key);
const esTienda = (key) => key !== ML && !esCanal(key);

const canalesDe = (seleccionKeys) => CANALES_TACTICAL.map((c) => c.value).filter((c) => seleccionKeys.includes(c));
const nombreCanal = (key) => CANALES_TACTICAL.find((c) => c.value === key)?.label ?? key;
const conMl = (seleccionKeys) => seleccionKeys.includes(ML);
// Every store of Mercado Libre (with or without an official store).
const todoMl = (todasTiendas, seleccionKeys) => todasTiendas && conMl(seleccionKeys);
// The official stores picked inside Mercado Libre.
const tiendasDe = (todasTiendas, seleccionKeys) =>
  conMl(seleccionKeys) && !todasTiendas ? seleccionKeys.filter(esTienda) : [];
// Mercado Libre ticked with neither "Todas las tiendas oficiales" nor a store: it would reach no ML sale, so it is
// shown in the cap box and stops the save instead of being silently dropped.
export const mlSinTienda = (todasTiendas, seleccionKeys) =>
  conMl(seleccionKeys) && !todasTiendas && tiendasDe(todasTiendas, seleccionKeys).length === 0;
const ML_SIN_TIENDA = 'Mercado Libre (ninguna tienda elegida)';

/**
 * Payload `todas_tiendas` and `tiendas[]` for POST /tacticals from the picker. Every box with every store is stored as
 * all, with no row (S2: "es todas las ventas de ese producto", a channel added later included); every store of
 * Mercado Libre without some channel is an `ml` row; some stores are their `oficial` rows.
 */
export function alcanceDelContrato(todasTiendas, seleccionKeys, grupos = []) {
  const canales = canalesDe(seleccionKeys);
  if (todoMl(todasTiendas, seleccionKeys) && canales.length === CANALES_TACTICAL.length) {
    return { todas_tiendas: true, tiendas: [] };
  }
  const tiendas = todoMl(todasTiendas, seleccionKeys) ? [{ tipo: ML, store_id: null }] : [];
  for (const key of tiendasDe(todasTiendas, seleccionKeys)) {
    for (const id of idsDe(key, grupos)) tiendas.push({ tipo: 'oficial', store_id: Number(id) });
  }
  for (const canal of seleccionKeys.filter(esCanal)) tiendas.push({ tipo: canal, store_id: null });
  return { todas_tiendas: false, tiendas };
}

/**
 * The picker's state from a tactical detail (renovar / editar), so sending it back stores the same scope. A saved
 * store no whole group covers (its clave group changed, or the store list failed to load) stays as its own key, so
 * renewing never narrows the scope behind the user's back.
 */
export function alcanceDesdeDetalle(tactical, grupos = []) {
  if (tactical.todas_tiendas !== false) return { todasTiendas: true, tiendaKeys: [...ALCANCE_INICIAL.tiendaKeys] };
  const filas = tactical.tiendas ?? [];
  const oficiales = filas.some((t) => t.tipo === 'oficial');
  const keys = oficiales || filas.some((t) => t.tipo === ML) ? [ML] : [];
  keys.push(...tiendasGuardadas(filas, grupos));
  for (const fila of filas) {
    if (esCanal(fila.tipo)) keys.push(fila.tipo);
  }
  return { todasTiendas: !oficiales, tiendaKeys: keys };
}

function tiendasGuardadas(filas, grupos) {
  const keys = [];
  const storeIds = filas
    .filter((t) => t.tipo === 'oficial' && t.store_id != null)
    .map((t) => String(t.store_id));
  const cubiertos = new Set();
  for (const grupo of grupos) {
    if (grupo.ids.length > 0 && grupo.ids.every((id) => storeIds.includes(id))) {
      keys.push(grupo.value);
      grupo.ids.forEach((id) => cubiertos.add(id));
    }
  }
  for (const id of storeIds) {
    if (!cubiertos.has(id)) keys.push(id);
  }
  return keys;
}

const idsDe = (key, grupos) => grupos.find((g) => g.value === key)?.ids ?? String(key).split(',').filter(Boolean);
// With every store, the engines start one counter per ACTIVE official store (`tienda_scope.contadores`); a group's ids
// also hold the inactive stores of its clave, so the caller passes the active count when it has it.
const idsDeTodas = (grupos, tiendasActivas) => tiendasActivas ?? grupos.reduce((n, g) => n + g.ids.length, 0);

/**
 * How many cap counters a capped line gets, as the engines split it: one with a shared cap (or while the store scope
 * is off: the API then gives today's shared reach); per store otherwise, one per official store id (plus the ML sales
 * without a store, with every store) and one per channel.
 */
export function contadoresDelTope({
  todasTiendas,
  seleccionKeys,
  grupos = [],
  tiendasActivas,
  topeCompartido,
  alcancePorTienda = ALCANCE_POR_TIENDA,
}) {
  if (!alcancePorTienda || topeCompartido) return 1;
  const canales = canalesDe(seleccionKeys).length;
  const oficiales = todoMl(todasTiendas, seleccionKeys)
    ? idsDeTodas(grupos, tiendasActivas) + 1
    : tiendasDe(todasTiendas, seleccionKeys).reduce((n, k) => n + idsDe(k, grupos).length, 0);
  return Math.max(oficiales + canales, 1);
}

const TITULO_COMPARTIDO = 'Un solo tope entre todas';
const TITULO_POR_TIENDA = 'Un tope para cada tienda o canal';

/**
 * Live preview of what the line cap does with the current selection (owner, 2026-11-10: "«Cómo se aplica el tope» no
 * se entiende"): a title naming the mode, one row per counter and a sentence saying when crediting stops.
 * `ejemploTope` is the first line unit cap, shown as "100 u."; null speaks of "the line cap" instead. With several
 * `lineas` (`topesDeLineas`: label and cap of each) every line keeps its own cap, so the rows speak of "each line's
 * cap" and `lineas` lists them all (tactical sell in USD S9, owner: "solo pone en la leyenda la primer línea de abajo
 * no todas"); with one line or none, `lineas` is empty.
 */
export function previewTope({
  todasTiendas,
  seleccionKeys,
  grupos = [],
  tiendasActivas,
  topeCompartido,
  ejemploTope,
  lineas = [],
}) {
  const varias = lineas.length > 1;
  const base = previewDeUnTope({
    todasTiendas,
    seleccionKeys,
    grupos,
    tiendasActivas,
    topeCompartido,
    ejemploTope: varias ? null : ejemploTope,
  });
  if (!varias) return { ...base, lineas: [] };
  const deCadaLinea = (texto) => texto.replace('tope de la línea', 'tope de cada línea');
  return {
    ...base,
    filas: base.filas.map((f) => ({ ...f, valor: deCadaLinea(f.valor) })),
    ayuda:
      base.filas.length === 0
        ? base.ayuda
        : base.modo === 'compartido'
          ? 'Cada línea tiene su propio tope. Las ventas de todas suman al mismo tope de esa línea: cuando juntas llegan a él, esa línea deja de acreditar en todas.'
          : 'Cada línea tiene su propio tope. Cada tienda o canal cuenta sus ventas aparte: cuando una llega al tope de esa línea, la línea deja de acreditar solo en esa y las demás siguen.',
    lineas,
  };
}

function previewDeUnTope({ todasTiendas, seleccionKeys, grupos, tiendasActivas, topeCompartido, ejemploTope }) {
  const conTope = !(ejemploTope == null || ejemploTope === '');
  const unidades = conTope
    ? `${Number.isFinite(Number(ejemploTope)) ? Number(ejemploTope).toLocaleString('es-AR') : ejemploTope} u.`
    : null;
  const uno = unidades ?? 'tope de la línea';
  const cadaUna = unidades ? `${unidades} cada una` : 'tope de la línea, cada una';
  const titulo = topeCompartido ? TITULO_COMPARTIDO : TITULO_POR_TIENDA;
  const labels = [];
  const todas = todoMl(todasTiendas, seleccionKeys);
  const tiendas = tiendasDe(todasTiendas, seleccionKeys);
  if (todas) labels.push('Todas las tiendas oficiales');
  if (mlSinTienda(todasTiendas, seleccionKeys)) labels.push(ML_SIN_TIENDA);
  for (const key of tiendas) {
    const grupo = grupos.find((g) => g.value === key);
    labels.push(grupo ? grupo.label : `Tienda ${key}`);
  }
  labels.push(...canalesDe(seleccionKeys).map(nombreCanal));
  if (labels.length === 0) {
    return { modo: topeCompartido ? 'compartido' : 'por_tienda', titulo, filas: [], ayuda: 'Elegí al menos una tienda o canal.' };
  }
  if (topeCompartido) {
    return {
      modo: 'compartido',
      titulo,
      filas: [{ label: labels.join(' + '), valor: unidades ? `${unidades} en total` : 'tope de la línea, en total' }],
      ayuda: unidades
        ? `Las ventas de todas suman al mismo tope: cuando se vendan ${unidades} en total, deja de acreditar en todas.`
        : 'Las ventas de todas suman al mismo tope: cuando juntas llegan al tope de la línea, deja de acreditar en todas.',
    };
  }
  const filas = [];
  if (todas) {
    filas.push({ label: `Cada tienda oficial (${idsDeTodas(grupos, tiendasActivas)})`, valor: cadaUna });
    filas.push({ label: 'Ventas sin tienda oficial', valor: uno });
  } else {
    for (const key of tiendas) {
      const grupo = grupos.find((g) => g.value === key);
      const ids = idsDe(key, grupos);
      const label = grupo ? grupo.label : `Tienda ${key}`;
      filas.push(ids.length > 1 ? { label: `${label} (${ids.length} tiendas)`, valor: cadaUna } : { label, valor: uno });
    }
    if (mlSinTienda(todasTiendas, seleccionKeys)) filas.push({ label: ML_SIN_TIENDA, valor: 'elegí una tienda' });
  }
  for (const key of canalesDe(seleccionKeys)) filas.push({ label: nombreCanal(key), valor: uno });
  return {
    modo: 'por_tienda',
    titulo,
    filas,
    ayuda: unidades
      ? `Cada una cuenta sus ventas aparte: cuando una llega a ${unidades} vendidas, deja de acreditar solo en esa y las demás siguen hasta sus propias ${unidades}`
      : 'Cada una cuenta sus ventas aparte: cuando una llega al tope de la línea, deja de acreditar solo en esa y las demás siguen.',
  };
}
