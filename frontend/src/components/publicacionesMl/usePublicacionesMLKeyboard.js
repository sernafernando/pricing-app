import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { buildMlCatalogSellersUrl, isMlPanelAvailable, openInMlPanel } from '../../utils/mlSidePanel';

const ROW = 'tr[data-clickable][data-row-key]';
// An editable price of a row (PriceEditCell's button), in the order the columns show.
const PRICE_CELL = '[data-price-cell]';
// The keys that move over rows; with a price active they keep its column on the row moved to.
const VERTICAL = new Set(['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp']);
const PAGE = 10;
const TYPING = 'input, textarea, select, [contenteditable="true"]';
// The shortcuts' own help is a dialog too, but `?` must still close it.
export const HELP_CLASS = 'publicaciones-ml-shortcuts-help';

// Productos' clipboard shortcuts (`useProductosKeyboard`): the product code and its two Mercado Libre links.
const COPIES = {
  1: { text: (codigo) => codigo, label: 'Código copiado' },
  2: { text: (codigo) => `https://listado.mercadolibre.com.ar/${codigo}_OrderId_PRICE_NoIndex_True`, label: 'Enlace 1 copiado' },
  3: {
    text: (codigo) =>
      `https://www.mercadolibre.com.ar/publicaciones/listado/promos?page=1&search=${codigo}&sort=lowest_price`,
    label: 'Enlace 2 copiado',
  },
};

// Productos' quick colors (`useProductosKeyboard`): the digit is the index, 0 clears the color.
const PAINT_COLORS = [null, 'rojo', 'naranja', 'amarillo', 'verde', 'azul', 'purpura', 'gris'];
// Alt+letter opens a filter, by the key (`code`): a Mac types another character with Alt. Productos' Alt+C and Alt+F
// both open its Avanzados (rebate, oferta, web transf., fuera de tarjetas): here those are the presence filters.
// Each value is the `data-filter` of a filter button the page clicks (ProductFiltersPanel, AuditFilters,
// PresenceFilters): renaming one side breaks the key.
const FILTER_KEYS = {
  KeyM: 'marcas',
  KeyS: 'subcategorias',
  KeyP: 'pms',
  KeyA: 'auditoria',
  KeyC: 'presencia',
  KeyF: 'presencia',
};
// The search inside a product filter dropdown (`ProductFiltersPanel`'s `data-filter-search`).
const FILTER_SEARCH = '[data-filter-search]';
const NO_ROW = 'Posicionate sobre una publicación (flecha abajo) para usar este atajo';
export const NO_EXTENSION =
  'Alt+K abre el catálogo en el panel lateral: instalá la extensión ML Side Panel (o recargá la página)';

function copyAction(event) {
  if (!event.ctrlKey) return null;
  if (!event.shiftKey && /^F[123]$/.test(event.key)) return Number(event.key[1]);
  if (event.shiftKey) {
    if (event.code === 'Digit1' || event.key === '!') return 1;
    if (event.code === 'Digit2' || event.key === '@' || event.key === '"') return 2;
    if (event.code === 'Digit3' || event.key === '#' || event.key === '·') return 3;
  }
  return null;
}

// r / w / o, as in Productos.
const TOGGLE_KEYS = { KeyR: 'rebate', KeyW: 'web', KeyO: 'tarjetas' };

const isTyping = (element) => Boolean(element?.closest?.(TYPING));
const focusedRow = () => document.activeElement?.closest?.(ROW) ?? null;
// The active price: the focus on a row's editable price.
const activeCell = () => {
  const element = document.activeElement;
  return element?.matches?.(PRICE_CELL) && element.closest(ROW) ? element : null;
};
const cellsOf = (row) => Array.from(row.querySelectorAll(PRICE_CELL));
const columnOf = (cell) => cell.closest('[data-column]')?.dataset.column;

function focusCell(cell) {
  cell.focus();
  cell.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
}

/**
 * ←/→, Home/End, Enter/Space and Escape over a row's prices, as in Productos. Returns whether it took the key.
 * → from the focused row enters its first price; the rest only act with a price active.
 */
function cellKey(event) {
  const cell = activeCell();
  const row = focusedRow();
  if (!row) return false;
  if (!cell) {
    if (event.key !== 'ArrowRight' || document.activeElement !== row) return false;
    const first = cellsOf(row)[0];
    if (!first) return false;
    focusCell(first);
    return true;
  }
  const cells = cellsOf(row);
  const index = cells.indexOf(cell);
  const step = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: cells.length - 1 }[event.key];
  if (step !== undefined) {
    focusCell(cells[Math.max(0, Math.min(cells.length - 1, step))]);
    return true;
  }
  if (event.key === 'Enter' || event.key === ' ') {
    // The editor opens on the button's click; the row is not opened.
    cell.click();
    return true;
  }
  if (event.key === 'Escape') {
    row.focus();
    return true;
  }
  return false;
}

/** The rows of the table the focused row is in (or the page's first table), in screen order. A virtualized table
 * puts each row in its own `<tbody>`, so the scope is the table. */
function rowsAround(current) {
  const scope = current?.closest('table') ?? document.querySelector(`table:has(${ROW})`) ?? document;
  return Array.from(scope.querySelectorAll(ROW));
}

const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

/** Home/End in a virtualized table (`TableShell` `virtualizeFrom`): its first or last row may not be in the DOM, so
 * scroll its scroller to that end until the table renders it there (or a few frames pass), then focus it. A table
 * outside a scroller has nothing to scroll: its rows in the DOM are all there is. */
async function jumpVirtual(table, toEnd) {
  const scroller = table.closest('[data-table-shell-scroller]');
  const atEnd = () =>
    toEnd
      ? scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1
      : scroller.scrollTop === 0 && table.querySelector('tbody[data-index="0"]') !== null;
  // The end moves while the rows near it are measured: scroll again until it holds.
  for (let attempt = 0; scroller && attempt < 5; attempt += 1) {
    scroller.scrollTop = toEnd ? scroller.scrollHeight : 0;
    await nextFrame();
    if (atEnd()) break;
  }
  const rows = Array.from(table.querySelectorAll(ROW));
  rows[toEnd ? rows.length - 1 : 0]?.focus();
}

function moveFocus(event) {
  const current = focusedRow();
  const rows = rowsAround(current);
  if (rows.length === 0) return false;
  const index = current ? rows.indexOf(current) : -1;
  let next;
  if (index === -1) {
    // Only from nowhere: an arrow inside the panel or a menu belongs to it.
    const nowhere = !document.activeElement || document.activeElement === document.body;
    if (event.key !== 'ArrowDown' || !nowhere) return false;
    next = 0;
  } else if (event.key === 'ArrowDown') next = index + 1;
  else if (event.key === 'ArrowUp') next = index - 1;
  else if (event.key === 'PageDown') next = index + PAGE;
  else if (event.key === 'PageUp') next = index - PAGE;
  else if (event.key === 'Home' || event.key === 'End') {
    const table = rows[0].closest('table[data-virtual]');
    if (table) {
      jumpVirtual(table, event.key === 'End');
      return true;
    }
    next = event.key === 'Home' ? 0 : rows.length - 1;
  } else return false;
  const target = rows[Math.max(0, Math.min(rows.length - 1, next))];
  target.focus();
  target.scrollIntoView?.({ block: 'nearest' });
  return true;
}

/**
 * Publicaciones ML's keyboard shortcuts: Productos' (`useProductosKeyboard`) over what this screen has.
 *
 * - The arrows, PageUp/PageDown (ten rows) and Home/End move the focus over the list's rows; ArrowDown with no row
 *   focused (and nothing else focused) enters on the first one. Enter opens the focused row (the table's own key; Ctrl+Enter opens it in ML).
 * - Ctrl+I (Cmd+I) opens Productos' information of the focused row's product (`onShowInfo(key)`), as in Productos.
 * - Ctrl+F focuses the search where the table find is not shown (`ctrlFOwnedByFind`: the find takes it), Ctrl+E exports (only where the view can: `onExport` absent leaves it to the browser),
 *   `?` toggles the help.
 * - Ctrl+F1/F2/F3 (or Ctrl+Shift+1/2/3) copy the focused publication's product code and its two ML links.
 * - 0-7 paint the focused row (`onPaintRow(key, color)`, 0 = no color: a publication alone, a product row its
 *   product) and F6/F7 step to the previous / next color layer (`onCycleLayer(-1 | 1)`), as in Productos; each only
 *   where the page offers it.
 * - Ctrl+K / Ctrl+Shift+P open the bulk Calcular Web Transf. / Calcular PVP (`onBulkAction('web' | 'pvp')`), and
 *   Alt+M / Alt+S / Alt+P the Marca / Subcategoría / PM filters, Alt+A the Auditoría ones and Alt+C / Alt+F the
 *   presence ones (Productos' Avanzados) (`onOpenFilter(name)`), as in Productos.
 * - r / w / o flip the focused row's product rebate, web transfer and "fuera de tarjetas" (`onToggleRow(key, 'rebate' |
 *   'web' | 'tarjetas')`), as in Productos.
 * - Alt+K opens the focused publication's catalog sellers list (`/p/{CATALOG_ID}/s`, its `catalog_product_id`) in the
 *   ML side panel extension (utils/mlSidePanel's `ml-open`); a toast says why when there is no row, no catalog or no
 *   extension.
 * - Alt+V steps to the next mode of Productos' price columns (`onCycleMode()`: Normal, Cuotas, PVP), and Alt+R flips
 *   Productos' "Auto-recalcular" cuotas (`onToggleAutoRecalc()`), as in Productos.
 * - Shift+Up / Shift+Down move like the arrows and check the row moved to (`onExtendRow(key)`), as in Productos.
 * - Prices, as Productos' cell navigation: → on a focused row makes its first editable price (a PriceEditCell, by
 *   `data-price-cell`, so the editable prices of the current mode, in the order shown) the active cell; ←/→ walk them,
 *   and the row's keys keep the price column on the row moved to (a row without that price keeps the row focused and
 *   remembers the column for the next move). Enter / Space open the active price's editor (Tab / Shift+Tab cycle inside
 *   it, Escape closes it back on the price: PriceEditCell's), and Escape on the price goes back to the row.
 *   Home/End go to the row's first / last price only while a price is active: with none they keep going to the first /
 *   last row, so nobody's Home/End changes. Likewise Enter with no price active opens the row, and Escape with none is
 *   the navigation mode's (below): the open detail closes first, then the row is left.
 * - A focused row is Productos' navigation mode (the returned `navigating`, for its banner) and Escape leaves it,
 *   taking the focus off the row; while the side panel is open Escape is the panel's (`keepRowOnEscape`).
 *
 * While the operator types in a field only Ctrl+F and the copy shortcuts run (as in Productos, which copies while
 * editing too); nothing runs while a dialog is open (the help only takes `?`, to close it). `findRow(key)` maps a focused row's key to
 * its row (a publication with `link.codigo`), so copying works wherever the rows are publications.
 */
export default function usePublicacionesMLKeyboard({
  searchRef,
  ctrlFOwnedByFind,
  findRow,
  onExport,
  onPaintRow,
  onToggleRow,
  onExtendRow,
  onCycleLayer,
  onCycleMode,
  onBulkAction,
  onOpenFilter,
  onToggleAutoRecalc,
  onShowInfo,
  onToggleHelp,
  keepRowOnEscape,
  showToast,
  disabled,
}) {
  const [navigating, setNavigating] = useState(false);
  // The latest props, so the one listener never reads stale ones (updated after each render, never during it).
  // No dependency array on purpose (the latest-ref pattern): it copies the values after every render.
  const props = useRef({});
  useLayoutEffect(() => {
    props.current = { searchRef, ctrlFOwnedByFind, findRow, onExport, onPaintRow, onToggleRow, onExtendRow, onCycleLayer, onCycleMode, onBulkAction, onOpenFilter, onToggleAutoRecalc, onShowInfo, onToggleHelp, keepRowOnEscape, showToast };
  });

  useEffect(() => {
    if (disabled) return undefined;
    // The price column a row move left on a row without that price (`{ row, column }`), for the next move.
    let pendingColumn = null;
    const copy = (action) => {
      const { findRow: find, showToast: toast } = props.current;
      const key = focusedRow()?.dataset.rowKey;
      if (key === undefined) {
        toast?.(NO_ROW, 'error');
        return;
      }
      const row = find?.(key);
      if (!row) {
        toast?.('Los atajos de copia funcionan en la vista Publicaciones', 'error');
        return;
      }
      const codigo = row.link?.codigo;
      if (!codigo) {
        toast?.('La publicación no tiene producto vinculado', 'error');
        return;
      }
      const { text, label } = COPIES[action];
      navigator.clipboard
        .writeText(text(codigo))
        .then(() => toast?.(`${label}: ${codigo}`))
        .catch(() => toast?.('No se pudo copiar al portapapeles', 'error'));
    };

    // Alt+K: the focused publication's catalog sellers list in the extension's side panel. The extension opens its panel
    // from this keydown's user activation (content script -> background `sidePanel.open`), so a page without the
    // extension gets a toast, never a new tab.
    const openCatalog = () => {
      const { findRow: find, showToast: toast } = props.current;
      const key = focusedRow()?.dataset.rowKey;
      if (key === undefined) {
        toast?.(NO_ROW, 'error');
        return;
      }
      const row = find?.(key);
      if (!row) {
        toast?.('Alt+K funciona en la vista Publicaciones', 'error');
        return;
      }
      if (!isMlPanelAvailable()) {
        toast?.(NO_EXTENSION, 'error');
        return;
      }
      const url = buildMlCatalogSellersUrl(row.catalog_product_id);
      if (!url) {
        toast?.('La publicación no pertenece a un catálogo de Mercado Libre', 'error');
        return;
      }
      openInMlPanel(url);
    };

    const handleKeyDown = (event) => {
      const {
        searchRef: search,
        ctrlFOwnedByFind: findOwnsCtrlF,
        onExport: exportView,
        onToggleHelp: toggleHelp,
        onPaintRow: paintRow,
        onToggleRow: toggleRow,
        onExtendRow: extendRow,
        onCycleLayer: cycleLayer,
        onCycleMode: cycleMode,
        onBulkAction: bulkAction,
        onOpenFilter: openFilter,
        onToggleAutoRecalc: toggleAutoRecalc,
        onShowInfo: showInfo,
        keepRowOnEscape: keepRow,
        showToast: toast,
      } = props.current;
      // Another dialog (a bulk action, a confirmation, Productos' info modal) owns the keyboard, as in Productos; the
      // help only lets `?` close it. The info modal is matched by its own class: `.modal-overlay` alone is shared by
      // unrelated components.
      const dialog = document.querySelector('.modal-overlay-tesla, .modal-info-producto');
      if (dialog) {
        if (event.key === '?' && toggleHelp && dialog.querySelector(`.${HELP_CLASS}`) && !isTyping(event.target)) {
          event.preventDefault();
          toggleHelp();
        }
        return;
      }
      const action = copyAction(event);
      if (action) {
        event.preventDefault();
        copy(action);
        return;
      }
      // `code`, not `key`: Caps Lock turns the key into 'F' / 'E'.
      // The table find takes it where it is shown (useTableFind): this one only where it is not.
      if (event.ctrlKey && !event.shiftKey && !event.altKey && event.code === 'KeyF' && !findOwnsCtrlF && search?.current) {
        event.preventDefault();
        search.current.focus();
        return;
      }
      // A filter's own search takes the focus when it opens (ProductFiltersPanel), so from there Alt+letter still
      // switches to another filter, by the key like everywhere else, on any layout -- unless Alt types a character
      // with it (a Mac: Alt+C is ç, or a dead key), which the search keeps; any other field keeps all its Alt keys.
      const inFilterSearch = Boolean(event.target?.closest?.(FILTER_SEARCH));
      const altTypesNothing = /^[a-z]$/i.test(event.key ?? '');
      if (inFilterSearch && altTypesNothing && event.altKey && !event.ctrlKey && !event.metaKey && FILTER_KEYS[event.code] && openFilter) {
        event.preventDefault();
        openFilter(FILTER_KEYS[event.code]);
        return;
      }
      if (isTyping(event.target)) return;
      // Escape is taken only when it leaves a row: with no row focused, or with a modifier, it stays for the others,
      // and with a price active it is the price's (back to its row, `cellKey`).
      const current = focusedRow();
      const plain = !event.ctrlKey && !event.altKey && !event.metaKey && !event.shiftKey;
      const onRow = current && document.activeElement === current;
      if (event.key === 'Escape' && plain && onRow && !keepRow && !event.defaultPrevented) {
        event.preventDefault();
        current.blur();
        return;
      }
      // Cmd+I too, as Productos accepts it (`e.ctrlKey || e.metaKey`), unlike the Alt keys below.
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.code === 'KeyI' && showInfo) {
        event.preventDefault();
        const key = focusedRow()?.dataset.rowKey;
        if (key === undefined) toast?.(NO_ROW, 'error');
        else showInfo(key);
        return;
      }
      if (event.ctrlKey && !event.shiftKey && !event.altKey && event.code === 'KeyE' && exportView) {
        event.preventDefault();
        exportView();
        return;
      }
      if (event.ctrlKey && !event.altKey && bulkAction) {
        const bulk = event.code === 'KeyK' && !event.shiftKey ? 'web' : event.code === 'KeyP' && event.shiftKey ? 'pvp' : null;
        if (bulk) {
          event.preventDefault();
          bulkAction(bulk);
          return;
        }
      }
      if (event.altKey && !event.ctrlKey && !event.metaKey && FILTER_KEYS[event.code] && openFilter) {
        event.preventDefault();
        openFilter(FILTER_KEYS[event.code]);
        return;
      }
      if (event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.code === 'KeyK') {
        event.preventDefault();
        // A held key repeats: each repeat would reload the panel.
        if (!event.repeat) openCatalog();
        return;
      }
      if (event.altKey && !event.ctrlKey && !event.metaKey && event.code === 'KeyR' && toggleAutoRecalc) {
        event.preventDefault();
        // A held key repeats: each repeat would flip it again.
        if (!event.repeat) toggleAutoRecalc();
        return;
      }
      if (event.altKey && !event.ctrlKey && !event.metaKey && event.code === 'KeyV' && cycleMode) {
        event.preventDefault();
        cycleMode();
        return;
      }
      if (event.ctrlKey || event.altKey || event.metaKey) return;
      if ((event.key === 'F6' || event.key === 'F7') && !event.shiftKey && cycleLayer) {
        event.preventDefault();
        cycleLayer(event.key === 'F7' ? 1 : -1);
        return;
      }
      if (/^[0-7]$/.test(event.key) && paintRow) {
        event.preventDefault();
        const key = focusedRow()?.dataset.rowKey;
        if (key === undefined) toast?.(NO_ROW, 'error');
        else paintRow(key, PAINT_COLORS[Number(event.key)]);
        return;
      }
      // `code`: Caps Lock or a layout must not change which toggle a key flips; Shift+R and the like are not it.
      if (TOGGLE_KEYS[event.code] && !event.shiftKey && toggleRow) {
        event.preventDefault();
        // A held key repeats: each repeat would flip it again.
        if (event.repeat) return;
        const key = focusedRow()?.dataset.rowKey;
        if (key === undefined) toast?.(NO_ROW, 'error');
        else toggleRow(key, TOGGLE_KEYS[event.code]);
        return;
      }
      if (event.key === '?' && toggleHelp) {
        event.preventDefault();
        toggleHelp();
        return;
      }
      if (cellKey(event)) {
        event.preventDefault();
        pendingColumn = null;
        return;
      }
      const before = focusedRow();
      const fromCell = activeCell();
      const column = fromCell
        ? columnOf(fromCell)
        : pendingColumn?.row === document.activeElement
          ? pendingColumn.column
          : null;
      if (!VERTICAL.has(event.key)) pendingColumn = null;
      if (moveFocus(event)) {
        event.preventDefault();
        if (column && VERTICAL.has(event.key)) {
          const next = focusedRow();
          const cell = next && cellsOf(next).find((candidate) => columnOf(candidate) === column);
          if (cell) focusCell(cell);
          pendingColumn = cell ? null : { row: next, column };
        }
        // Shift+Up / Shift+Down check the row moved to (S12d, Productos); a move that stays put checks nothing.
        const after = focusedRow();
        if (event.shiftKey && extendRow && (event.key === 'ArrowUp' || event.key === 'ArrowDown') && after && after !== before) {
          extendRow(after.dataset.rowKey);
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [disabled]);

  // Navigating = a list row has the focus. On `focusout` the next element is `relatedTarget` (null when the focus
  // leaves to nowhere), since `document.activeElement` is still the row being left.
  useEffect(() => {
    const onFocusIn = (event) => setNavigating(Boolean(event.target?.closest?.(ROW)));
    const onFocusOut = (event) => setNavigating(Boolean(event.relatedTarget?.closest?.(ROW)));
    document.addEventListener('focusin', onFocusIn);
    document.addEventListener('focusout', onFocusOut);
    return () => {
      document.removeEventListener('focusin', onFocusIn);
      document.removeEventListener('focusout', onFocusOut);
    };
  }, []);

  // A focused row taken out of the list (another page, a refetch) may leave without a `focusout`: while navigating,
  // each change to the page checks the row is still there.
  useEffect(() => {
    if (!navigating) return undefined;
    const observer = new MutationObserver(() => {
      if (!focusedRow()) setNavigating(false);
    });
    observer.observe(document.body, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [navigating]);

  return { navigating: navigating && !disabled };
}
