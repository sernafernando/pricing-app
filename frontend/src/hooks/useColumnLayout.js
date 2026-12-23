import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';
import {
  clampWidth,
  layoutMatches,
  layoutPayload,
  resolveOrder,
  resolveVisibility,
  resolveWidths,
  sanitizeLayout,
} from '../components/publicacionesMl/presets/columnLayout';

/**
 * The column layout of each Publicaciones ML view, per user and on the server (pubml-columnas-presets S1, S2): which
 * columns show, in which order and how wide (L60), plus the preset last applied (`preset_activo_id`).
 *
 * Split in two because the page needs the stored state long before it knows its columns (the remembered preset may
 * change the URL before the rows are asked): `useLayoutStore(vista)` loads and saves, `layoutView(store, columns,
 * defaults)` reads it over the columns the view has right now. `useColumnLayout` is both at once.
 */

// The least a dragged column takes (px): the server's floor is lower, this keeps a header readable.
export const MIN_RESIZE_WIDTH = 56;

// A burst of picker clicks (or a column drag) is one save.
export const SAVE_DELAY_MS = 600;

// Before the server kept it, the Auditoría view remembered its hidden columns in this browser (auditoria-stock L6):
// with nothing on the server, that is where the user left it.
const AUDIT_LEGACY_KEY = 'publicaciones-ml.auditoria.columnas-ocultas';

// Before the widths went into the layout, the first column's width lived in this browser, one key per table
// (pubml-tabla-columnas S5). It moves to the server once per view: a layout with no widths starts from it and is saved
// right away; once that save lands, the view is marked moved and the old key is never read for it again (so a
// double click or Restablecer does not bring it back). A failed save leaves it for the next load.
const LEGACY_MOVED_PREFIX = 'pubml:colsizing:movido:';
export const LEGACY_WIDTH_KEYS = {
  publicacion: 'pubml:colsizing:lista',
  precios: 'pubml:colsizing:lista',
  producto: 'pubml:colsizing:producto',
  agrupado: 'pubml:colsizing:agrupado',
};

function readJson(key) {
  try {
    return JSON.parse(localStorage.getItem(key));
  } catch {
    return null;
  }
}

function legacyHidden(vista) {
  if (vista !== 'auditoria') return null;
  const hidden = readJson(AUDIT_LEGACY_KEY);
  if (!Array.isArray(hidden) || hidden.length === 0) return null;
  return sanitizeLayout({ visibility: Object.fromEntries(hidden.map((key) => [key, false])), order: [] });
}

function legacyWidthsMoved(vista) {
  try {
    return localStorage.getItem(LEGACY_MOVED_PREFIX + vista) !== null;
  } catch {
    return true;
  }
}

function markLegacyWidthsMoved(vista) {
  try {
    localStorage.setItem(LEGACY_MOVED_PREFIX + vista, '1');
  } catch {
    // Without storage the old key cannot be read either.
  }
}

/** The server's layout, or what this browser kept before it did (hidden audit columns, the first column's width). */
function withLegacy(vista, columns) {
  const layout = columns ?? legacyHidden(vista);
  if (layout?.widths || !LEGACY_WIDTH_KEYS[vista] || legacyWidthsMoved(vista)) return layout;
  const widths = readJson(LEGACY_WIDTH_KEYS[vista]);
  const seeded = sanitizeLayout({ ...(layout ?? { visibility: {}, order: [] }), widths });
  return seeded?.widths ? seeded : layout;
}

const NOT_LOADED = { columns: null, presetId: null, opciones: {}, loaded: false };

/**
 * A view's display choices that are not columns (metricas-fuera-iva: Métricas' "Con IVA"), as the server keeps them
 * inside the layout (`columns.opciones`). Only booleans; anything else is dropped.
 */
function readOpciones(raw) {
  const opciones = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  return Object.fromEntries(Object.entries(opciones).filter(([, value]) => typeof value === 'boolean'));
}

/** The layout as the server takes it: the columns plus the options, which need columns to travel with (the view's
 * defaults when none were saved). Without options, exactly the columns. */
function withOpciones(columns, opciones) {
  if (Object.keys(opciones).length === 0) return columns;
  return { ...(columns ?? { visibility: {}, order: [] }), opciones };
}

/**
 * `{ loaded, columns, presetId, save(columns, presetId, { immediate, persist }), opciones, saveOpciones(opciones) }` of
 * `vista`. `save` shows at once and is written after `SAVE_DELAY_MS` (right away with `immediate`; never with
 * `persist: false`); a save still waiting goes to its own view when the view changes or the page closes. `opciones`
 * (display choices that are not columns) ride along with every save, so a column change or "Restablecer" keeps them;
 * `saveOpciones` shows and writes them right away. A failed load or save is no error on screen: the view shows its
 * defaults, or the choice lasts until the reload. Without a `vista` nothing is read.
 */
export function useLayoutStore(vista) {
  const [state, setState] = useState({ vista: null, ...NOT_LOADED });
  const pending = useRef(null);
  // What the saves read: the options shown right now (a save never waits for a render to know them).
  const opcionesRef = useRef({});
  // Until the GET answers, the saved layout is unknown: an option chosen meanwhile waits here and is merged into it.
  const loadedRef = useRef(false);
  const earlyOpciones = useRef(null);

  const flush = useCallback(() => {
    const waiting = pending.current;
    if (!waiting) return;
    clearTimeout(waiting.timer);
    pending.current = null;
    mlPublicationsPresetsAPI.saveLayout(waiting.vista, waiting.body).catch(() => {});
  }, []);

  useEffect(() => {
    let cancelled = false;
    // Another view's options never travel with this one's saves.
    opcionesRef.current = {};
    loadedRef.current = false;
    earlyOpciones.current = null;
    if (!vista) return undefined;
    mlPublicationsPresetsAPI
      .getLayout(vista)
      .then((data) => {
        if (cancelled) return;
        const presetId = Number.isInteger(data?.preset_activo_id) ? data.preset_activo_id : null;
        const server = sanitizeLayout(data?.columns);
        const columns = withLegacy(vista, server);
        const early = earlyOpciones.current;
        earlyOpciones.current = null;
        const opciones = readOpciones({ ...data?.columns?.opciones, ...early });
        opcionesRef.current = opciones;
        loadedRef.current = true;
        setState({ vista, columns, presetId, opciones, loaded: true });
        if (early && !(columns?.widths && !server?.widths)) {
          mlPublicationsPresetsAPI
            .saveLayout(vista, { columns: withOpciones(columns, opciones), preset_activo_id: presetId })
            .catch(() => {});
        }
        if (columns?.widths && !server?.widths) {
          mlPublicationsPresetsAPI
            .saveLayout(vista, { columns: withOpciones(columns, opciones), preset_activo_id: presetId })
            .then(() => markLegacyWidthsMoved(vista))
            .catch(() => {});
        }
      })
      .catch(() => {
        if (cancelled) return;
        // The saved layout is unknown: an early option is shown but never written over it.
        const opciones = earlyOpciones.current ?? {};
        earlyOpciones.current = null;
        opcionesRef.current = opciones;
        loadedRef.current = true;
        setState({ vista, columns: withLegacy(vista, null), presetId: null, opciones, loaded: true });
      });
    return () => {
      cancelled = true;
      flush();
    };
  }, [vista, flush]);

  const save = useCallback(
    (columns, presetId, { immediate = false, persist = true } = {}) => {
      const opciones = opcionesRef.current;
      setState({ vista, columns, presetId, opciones, loaded: true });
      if (!persist) return;
      if (pending.current) clearTimeout(pending.current.timer);
      pending.current = {
        vista,
        body: { columns: withOpciones(columns, opciones), preset_activo_id: presetId },
        timer: setTimeout(flush, SAVE_DELAY_MS),
      };
      if (immediate) flush();
    },
    [vista, flush],
  );

  const current = state.vista === vista ? state : NOT_LOADED;
  const { loaded, columns, presetId, opciones } = current;

  const saveOpciones = useCallback(
    (next) => {
      opcionesRef.current = readOpciones({ ...opcionesRef.current, ...next });
      if (!loadedRef.current) {
        // Before the layout loads, saving would write the default columns and no preset over the user's own.
        earlyOpciones.current = opcionesRef.current;
        setState({ vista, ...NOT_LOADED, opciones: opcionesRef.current });
        return;
      }
      save(columns, presetId, { immediate: true });
    },
    [vista, save, columns, presetId],
  );

  // Stable while nothing changes, so what is read over it can be memoized.
  return useMemo(
    () => ({ vista, loaded, columns, presetId, save, opciones, saveOpciones }),
    [vista, loaded, columns, presetId, save, opciones, saveOpciones],
  );
}

/**
 * The store read over `columns` (the view's, in default order, each `{ key, group?, label?, header? }`; the first one
 * is fixed): the effective `visibility`, `order` and `widths`, `arrange(cols)` (the visible ones in order, each
 * resizable), the kit ColumnPicker's `pickerTable`, and the writes `reorder`, `resize`, `reset`, `applyLayout`,
 * `setPresetId`. `current` is the layout as a preset saves it; `matches(saved)` whether a saved layout shows exactly
 * what is on screen.
 */
export function layoutView(store, columns, defaults = {}) {
  const saved = store.columns;
  const visibility = resolveVisibility(columns, defaults, saved?.visibility);
  const order = resolveOrder(columns, saved?.order);
  const widths = resolveWidths(columns, saved?.widths);
  const fixedKey = columns[0]?.key;
  const current = layoutPayload(saved, visibility, order);
  const byKey = new Map(columns.map((column) => [column.key, column]));

  const write = (nextVisibility, nextOrder, nextWidths = saved?.widths) =>
    store.save(layoutPayload(saved, nextVisibility, nextOrder, nextWidths), store.presetId);
  const toggle = (key) => write({ ...visibility, [key]: !visibility[key] }, order);

  // Every column the user sees gets the header grip (L60); none goes under the server's minimum width.
  const arrange = (cols) => {
    const own = new Map(cols.map((column) => [column.key, column]));
    return resolveOrder(cols, order)
      .map((key) => own.get(key))
      .filter((column) => visibility[column.key] !== false)
      .map((column) => ({ ...column, resizable: true, minWidth: Math.max(column.minWidth ?? 0, MIN_RESIZE_WIDTH) }));
  };

  // A drag reports every step: the store shows each at once and writes the last one after the pause.
  const resize = (key, width) => {
    const { [key]: _dropped, ...rest } = saved?.widths ?? {};
    write(visibility, order, width == null ? rest : { ...rest, [key]: clampWidth(width) });
  };

  const pickerTable = {
    getAllLeafColumns: () =>
      order.map((key) => {
        const column = byKey.get(key);
        return {
          id: key,
          columnDef: { header: column.label ?? column.header ?? key, meta: { group: column.group ?? null } },
          getCanHide: () => key !== fixedKey,
          getIsVisible: () => visibility[key] !== false,
          getToggleVisibilityHandler: () => () => toggle(key),
        };
      }),
  };

  // `ids` are the picker's columns in their new order; the fixed one stays first, anything else after them.
  const reorder = (ids) => {
    const moved = ids.filter((id) => byKey.has(id) && id !== fixedKey);
    write(visibility, [fixedKey, ...moved, ...order.filter((key) => key !== fixedKey && !moved.includes(key))]);
  };

  return {
    loaded: store.loaded,
    presetId: store.presetId,
    visibility,
    order,
    widths,
    current,
    arrange,
    pickerTable,
    reorder,
    resize,
    // "Restablecer": the view's defaults and no preset, saved right away.
    reset: () => store.save(null, null, { immediate: true }),
    applyLayout: (layout, presetId) => store.save(sanitizeLayout(layout), presetId),
    setPresetId: (presetId) => store.save(saved, presetId),
    matches: (layout) => layoutMatches(columns, defaults, layout, visibility, order, widths),
  };
}

/** `useLayoutStore` and `layoutView` together, for a caller that knows its columns from the start. */
export default function useColumnLayout({ vista, columns, defaults }) {
  return layoutView(useLayoutStore(vista), columns, defaults);
}
