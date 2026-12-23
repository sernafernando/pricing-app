/**
 * TableShell — a table that owns a bounded scroller on BOTH axes
 * (publicaciones-ml-vista P10b, design 8.2).
 *
 * Why its own scroller: #1419 showed that a horizontal scroll container makes
 * a `position: sticky` `<th>` pin to that container instead of the viewport,
 * so a TopBar-offset header slid down over the first row. Here the scroller is
 * ALWAYS the sticky context (it has a `max-height`), so the header is
 * `top: 0` and the first column is `left: 0` at every width -- nothing depends
 * on the TopBar offset and the panel can shrink the table freely.
 *
 * Generic on purpose: it knows nothing about publications. A page passes
 * `columns` (`render(row)` per cell) and `rows`; trees and variations come
 * through `getRowDepth` (sets `--indent`) and `renderSubRows` (extra `<tr>`
 * after a row, e.g. variation sub-rows).
 *
 * Column fields: `key`, `header`, `width` (number = px, string verbatim; goes
 * to `<colgroup>`), `sortable`, `group` (consecutive equal groups share one
 * spanning header cell above the leaf row), `align`, `render(row)`, `label`
 * (the column's name in words when `header` is not plain text), `title` (an
 * explanation shown as the header's tooltip). The first column is pinned.
 *
 * Header tooltips: only a resizable table (`onColumnResize`, marked
 * `data-resizable`) cuts a narrowed header with "…", so there every header --
 * group headers too -- always carries its full text as `title` ("Header —
 * explanation" when the column has a `title`), clipped or not: simpler and
 * steadier than measuring which ones are cut. A table the user cannot resize
 * never cuts a header and shows only a column's explanation, as before.
 *
 * Sizing (pubml-tabla-columnas S1/S5): the table is exactly as wide as its columns added up -- never stretched to
 * its container: narrower, it leaves room on the right; wider, it scrolls inside its scroller. So every column, the
 * last one too, narrows down to its own minimum and the table narrows with it. With `columnWidths` and
 * `onColumnResize`, a `resizable` column gets a grip in its header (drag, or ←/→ by 10 px; a double click goes back
 * to the default). `fill` marks the main column (the title): it takes its default `width` like any other and no
 * longer soaks up the container's slack, which was what kept the last column from narrowing. A `fit` column is as
 * wide as its header and widest cell need, measured in the browser (`useFitColumnWidths`), its `width` the least it
 * takes: a figure never pokes out of its cell, whatever font the browser has. A column with no px width yet (unset
 * and not measured, or a CSS string like `12%`) leaves nothing to add up: until then the table keeps the
 * stylesheet's full width -- so give a `fit` column a `width` (its minimum) or it jumps to the sum once measured. All this is for a
 * table the user can resize (`onColumnResize`); one that cannot (Ventas por fuera) keeps filling its container, its
 * `fill` column taking the room left (`fixedLayoutOf`).
 *
 * Grouped, it reads like Métricas ML's board: a labelled group spans its
 * columns, a column of no group spans both header rows, and the first column
 * of each group (`data-group-start`, header and body) carries the divider.
 * Every header and body cell names its column (`data-column`).
 */
import { Fragment, useEffect, useRef } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import useIsPhone from '../../hooks/useIsPhone';
import { useVirtualRows } from './useVirtualRows';
import { useFitColumnWidths } from './useFitColumnWidths';
import styles from './TableShell.module.css';

/** On a phone the pinned column never covers the ones that slide under it (400px of the 292 on screen, in the audit). */
const PHONE_PINNED_MAX = 160;

const toCssWidth = (width) => (typeof width === 'number' ? `${width}px` : width);

const ARIA_SORT = { asc: 'ascending', desc: 'descending' };

const RESIZE_STEP = 10;
const DEFAULT_MIN_WIDTH = 80;

/** The header grip of a `resizable` column: pointer drag and ←/→, its width reported in px (null = default). */
export function ResizeGrip({ column, onResize }) {
  const cleanupRef = useRef(null);
  useEffect(() => () => cleanupRef.current?.(), []);
  const min = column.minWidth ?? DEFAULT_MIN_WIDTH;
  const widthOf = (event) => event.currentTarget.closest('th').getBoundingClientRect().width;
  const startDrag = (event) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const start = widthOf(event);
    const move = (e) => onResize(column.key, Math.max(min, Math.round(start + e.clientX - startX)));
    const end = () => {
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', end);
      document.removeEventListener('pointercancel', end);
      cleanupRef.current = null;
    };
    document.addEventListener('pointermove', move);
    document.addEventListener('pointerup', end);
    // A drag the browser takes over (a touch scroll, a lost pointer) ends like a release: no listener outlives it.
    document.addEventListener('pointercancel', end);
    cleanupRef.current = end;
  };
  const onKeyDown = (event) => {
    const direction = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!direction) return;
    event.preventDefault();
    event.stopPropagation();
    onResize(column.key, Math.max(min, Math.round(widthOf(event) + direction * RESIZE_STEP)));
  };
  return (
    <span
      role="separator"
      aria-orientation="vertical"
      aria-label={`Ajustar ancho de ${column.resizeLabel ?? column.label ?? column.header}`}
      title="Arrastrá para cambiar el ancho (doble clic: ancho original)"
      tabIndex={0}
      className={styles.resizeGrip}
      onPointerDown={startDrag}
      onKeyDown={onKeyDown}
      onClick={(event) => event.stopPropagation()}
      onDoubleClick={(event) => {
        event.stopPropagation();
        onResize(column.key, null);
      }}
    />
  );
}

/**
 * The `<col>` widths and the table's own width. Resizable: each column at the width the user gave it, else its
 * measured `fit` width, else its default `width` (a `fill` column included). When every width is in px the table is their sum, so
 * no column is stretched past its width and narrowing any of them narrows the table.
 */
function layoutOf(columns, columnWidths, fitWidths = {}, resizable = false, isPhone = false) {
  const widthOf = (column) => {
    const width = fullWidthOf(column);
    // A `fit` column is as wide as its text, on one line: narrower, the text would run over the next cell.
    const capped = isPhone && column === columns[0] && !column.fit && typeof width === 'number';
    return capped ? Math.min(width, PHONE_PINNED_MAX) : width;
  };
  const fullWidthOf = (column) => {
    if (columnWidths?.[column.key] != null) return columnWidths[column.key];
    const measured = column.fit ? fitWidths[column.key] : undefined;
    return measured ? Math.max(column.width ?? 0, measured) : column.width;
  };
  if (!resizable) return fixedLayoutOf(columns, widthOf);
  const colWidths = columns.map(widthOf);
  if (colWidths.some((width) => typeof width !== 'number')) return { colWidths, tableStyle: undefined };
  const total = colWidths.reduce((sum, width) => sum + width, 0);
  return { colWidths, tableStyle: { width: total, minWidth: total } };
}

/**
 * A table the user cannot resize (no `onColumnResize`) keeps filling its container: nothing can be narrowed there,
 * so the room a `fill` column takes (it has no `<col>` width) is only a gain. The table is at least as wide as every
 * column at its width, the fill at its minimum.
 */
function fixedLayoutOf(columns, widthOf) {
  const fill = columns.find((column) => column.fill);
  const colWidths = columns.map((column) => (column === fill ? undefined : widthOf(column)));
  const widths = columns.map(widthOf);
  if (!fill || widths.some((width) => typeof width !== 'number')) return { colWidths, tableStyle: undefined };
  return { colWidths, tableStyle: { minWidth: widths.reduce((sum, width) => sum + width, 0) } };
}

/**
 * Enter/Space on the ROW itself opens it. Keys typed inside a control the row
 * hosts (input, button, link) belong to that control, so only events whose
 * target is the row are handled.
 */
function activateOnKey(event, row, onRowClick) {
  if (event.target !== event.currentTarget) return;
  if (event.key !== 'Enter' && event.key !== ' ') return;
  event.preventDefault();
  onRowClick(row, event);
}

const INTERACTIVE = 'button, a, input, select, textarea, label, [role="button"]';

/** A click on a control hosted in a cell belongs to that control, not the row. */
function activateOnClick(event, row, onRowClick) {
  if (event.target.closest?.(INTERACTIVE)) return;
  onRowClick(row, event);
}

/** A header's tooltip in a resizable table: its full name, then its explanation (`title`) after a dash. */
function headerTitle(column) {
  const name = typeof column.header === 'string' ? column.header : column.label;
  if (name && column.title) return `${name} — ${column.title}`;
  return name || column.title || undefined;
}

/** Consecutive columns with the same `group` collapse into one spanning cell; a column of no group stands alone. */
function buildGroups(columns) {
  const groups = [];
  columns.forEach((column, index) => {
    const last = groups[groups.length - 1];
    if (last && column.group && last.label === column.group) last.span += 1;
    else groups.push({ label: column.group ?? '', span: 1, key: `${groups.length}:${column.key}`, column, index });
  });
  return groups;
}

/** Whether `columns[index]` opens a group: a divider between groups, never between two columns of none. */
function startsGroup(columns, index) {
  if (index === 0) return false;
  const { group } = columns[index];
  const previous = columns[index - 1].group;
  return Boolean(group || previous) && group !== previous;
}

function HeadCell({ column, index, sort, onSort, onResize, groupStart, rowSpan, className }) {
  const resizable = Boolean(onResize);
  const active = sort?.key === column.key;
  // A sort by several keys (`sort.keys`) numbers its columns, each with its own arrow.
  const keys = sort?.keys ?? (sort ? [sort] : []);
  const position = keys.findIndex((entry) => entry.key === column.key);
  const entry = position >= 0 ? keys[position] : null;
  const grip = Boolean(column.resizable && onResize);
  return (
    <th
      scope="col"
      rowSpan={rowSpan}
      className={className}
      data-column={column.key}
      data-pinned={index === 0 ? '' : undefined}
      data-align={column.align}
      data-fit={column.fit ? '' : undefined}
      data-group-start={groupStart ? '' : undefined}
      title={resizable ? headerTitle(column) : column.title}
      aria-sort={active ? ARIA_SORT[sort.dir] : undefined}
      // The grip's own label would join the header's name ("Tienda Ajustar ancho de Tienda"): the title alone names it.
      aria-label={grip && typeof column.header === 'string' ? column.header : undefined}
    >
      {column.headerControl}
      {column.sortable ? (
        <button type="button" className={styles.sortButton} onClick={(event) => onSort?.(column.key, event)}>
          <span className={styles.headLabel}>{column.header}</span>
          {entry && (
            <span aria-hidden="true" className={styles.sortMark}>
              {entry.dir === 'asc' ? (
                <ChevronUp size={12} data-testid="sort-arrow-asc" />
              ) : (
                <ChevronDown size={12} data-testid="sort-arrow-desc" />
              )}
              {keys.length > 1 && (
                <span className={styles.sortOrder} data-testid="sort-order">
                  {position + 1}
                </span>
              )}
            </span>
          )}
        </button>
      ) : (
        column.header
      )}
      {grip && <ResizeGrip column={column} onResize={onResize} />}
    </th>
  );
}

/**
 * @param {object} props
 * @param {Array<object>} props.columns `headerControl` (optional) is a control placed in the header cell before the
 *   column's title, outside its sort button (e.g. a select-all checkbox).
 * @param {Array<object>} props.rows
 * @param {(row: object) => string|number} props.getRowKey
 * @param {{key: string, dir: 'asc'|'desc', keys?: Array<{key: string, dir: 'asc'|'desc'}>}} [props.sort] `key`/`dir`
 *   lead (the column `aria-sort` marks); `keys`, when the sort has several, numbers each column in the header.
 * @param {(key: string, event: import('react').MouseEvent) => void} [props.onSort] The click lets a page tell
 *   Shift+click (add a sort key) from a plain click.
 * @param {(row: object) => number} [props.getRowDepth] Tree depth, default 0.
 * @param {(row: object) => ({background?: string, text?: string, marker?: string, label?: string} | null)} [props.getRowTone]
 *   A row's color: `background`/`text` paint it, `marker` only edges its first cell; `label` names it (tooltip).
 * @param {(row: object) => import('react').ReactNode} [props.renderSubRows]
 * @param {(row: object, event: import('react').SyntheticEvent) => void} [props.onRowClick] The event lets a page
 *   tell a plain click from Ctrl/Cmd+click.
 * @param {string|number} [props.selectedKey]
 * @param {string} [props.offset] CSS length reserved around the table.
 * @param {string} [props.emptyMessage]
 * @param {string} [props.ariaLabel]
 * @param {number} [props.virtualizeFrom] With more rows than this, only the rows in view are in the DOM, inside the
 *   table's own scroller (`useVirtualRows`). Unset, every row renders.
 * @param {Record<string, number>} [props.columnWidths] Widths (px) the user gave `resizable` columns.
 * @param {(key: string, width: number|null) => void} [props.onColumnResize] A grip moved (null: back to default).
 * @param {() => void} [props.onEndReached] A virtualized table calls it when its last rows come into view, once per
 *   `rows` (`useVirtualRows`): a page that loads its list in parts asks the next one.
 * @param {string|number} [props.markedKey] buscar-en-tabla: the row the in-table find lands on, marked
 *   (`data-find-match`) and brought into view (`useVirtualRows`).
 * @param {'normal'|'dense'} [props.density] "Filas finas": `dense` gives thin rows (`useRowDensity`). Only spacing
 *   changes; colors stay the theme's tokens. Unset, the table carries no density mark, so a page that marks a box
 *   around it (Publicaciones ML's `tableDensity`) keeps deciding.
 */
export default function TableShell({
  columns,
  rows,
  getRowKey,
  sort,
  onSort,
  getRowDepth,
  getRowTone,
  renderSubRows,
  onRowClick,
  selectedKey,
  offset,
  emptyMessage = 'Sin resultados',
  ariaLabel,
  virtualizeFrom,
  onEndReached,
  columnWidths,
  onColumnResize,
  density,
  markedKey,
}) {
  const isPhone = useIsPhone();
  const hasGroups = columns.some((column) => column.group);
  const scrollerStyle = offset ? { '--table-shell-offset': offset } : undefined;
  const scrollerRef = useRef(null);
  const tableRef = useRef(null);
  const { virtual, items, before, after, measureElement } = useVirtualRows({
    rows,
    getRowKey,
    virtualizeFrom,
    onEndReached,
    scrollerRef,
    markedKey,
  });
  // The rows in the DOM, by key: `items` is a new array on every render, its keys change only when the window moves.
  const windowKeys = virtual ? items.map((item) => item.key).join(',') : '';
  const fitWidths = useFitColumnWidths(tableRef, columns, [rows, windowKeys]);
  const { colWidths, tableStyle } = layoutOf(columns, columnWidths, fitWidths, Boolean(onColumnResize), isPhone);

  const renderRow = (row) => {
    const key = getRowKey(row);
    const selected = selectedKey !== undefined && selectedKey === key;
    const tone = getRowTone?.(row) ?? null;
    return (
      <Fragment key={key}>
        <tr
          className={styles.row}
          style={{
            '--indent': getRowDepth?.(row) ?? 0,
            ...(tone?.background && { '--row-tone-bg': tone.background, '--row-tone-fg': tone.text }),
            ...(tone?.marker && { '--row-marker': tone.marker }),
          }}
          data-tone={tone?.background ? '' : undefined}
          data-marker={tone?.marker ? '' : undefined}
          title={tone?.label}
          aria-current={selected || undefined}
          data-selected={selected ? '' : undefined}
          data-clickable={onRowClick ? '' : undefined}
          data-row-key={key}
          data-find-match={markedKey != null && String(markedKey) === String(key) ? '' : undefined}
          tabIndex={onRowClick ? 0 : undefined}
          onClick={onRowClick ? (e) => activateOnClick(e, row, onRowClick) : undefined}
          onKeyDown={onRowClick ? (e) => activateOnKey(e, row, onRowClick) : undefined}
        >
          {columns.map((column, index) => (
            <td
              key={column.key}
              className={styles.cell}
              data-pinned={index === 0 ? '' : undefined}
              data-align={column.align}
              data-fit={column.fit ? '' : undefined}
              data-group-start={hasGroups && startsGroup(columns, index) ? '' : undefined}
              data-column={column.key}
            >
              {column.render(row)}
            </td>
          ))}
        </tr>
        {renderSubRows?.(row)}
      </Fragment>
    );
  };

  const virtualBody = () => {
    return (
      <>
        <tbody aria-hidden="true">
          <tr>
            <td colSpan={columns.length} className={styles.spacer} style={{ height: before }} />
          </tr>
        </tbody>
        {items.map((item) => (
          <tbody key={item.key} ref={measureElement} data-index={item.index}>
            {renderRow(rows[item.index])}
          </tbody>
        ))}
        <tbody aria-hidden="true">
          <tr>
            <td colSpan={columns.length} className={styles.spacer} style={{ height: after }} />
          </tr>
        </tbody>
      </>
    );
  };

  return (
    <div ref={scrollerRef} className={styles.scroller} style={scrollerStyle} data-table-shell-scroller data-density={density}>
      <table
        ref={tableRef}
        className={styles.table}
        style={tableStyle}
        aria-label={ariaLabel}
        data-virtual={virtual ? '' : undefined}
        data-resizable={onColumnResize ? '' : undefined}
      >
        <colgroup>
          {columns.map((column, index) => (
            <col key={column.key} style={colWidths[index] ? { width: toCssWidth(colWidths[index]) } : undefined} />
          ))}
        </colgroup>
        <thead>
          {hasGroups ? (
            <>
              <tr className={styles.groupRow}>
                {buildGroups(columns).map((group) =>
                  group.label ? (
                    <th
                      key={group.key}
                      colSpan={group.span}
                      className={styles.groupCell}
                      scope="colgroup"
                      data-group-start={startsGroup(columns, group.index) ? '' : undefined}
                      title={onColumnResize ? group.label : undefined}
                    >
                      {group.label}
                    </th>
                  ) : (
                    <HeadCell
                      key={group.key}
                      column={group.column}
                      index={group.index}
                      sort={sort}
                      onSort={onSort}
                      onResize={onColumnResize}
                      groupStart={startsGroup(columns, group.index)}
                      rowSpan={2}
                      className={`${styles.headCell} ${styles.headCellSpanning}`}
                    />
                  ),
                )}
              </tr>
              <tr className={styles.leafRowGrouped}>
                {columns.map((column, index) =>
                  column.group ? (
                    <HeadCell
                      key={column.key}
                      column={column}
                      index={index}
                      sort={sort}
                      onSort={onSort}
                      onResize={onColumnResize}
                      groupStart={startsGroup(columns, index)}
                      className={styles.headCell}
                    />
                  ) : null,
                )}
              </tr>
            </>
          ) : (
            <tr>
              {columns.map((column, index) => (
                <HeadCell
                  key={column.key}
                  column={column}
                  index={index}
                  sort={sort}
                  onSort={onSort}
                  onResize={onColumnResize}
                  className={styles.headCell}
                />
              ))}
            </tr>
          )}
        </thead>
        {virtual ? (
          virtualBody()
        ) : (
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className={styles.empty}>
                  {emptyMessage}
                </td>
              </tr>
            ) : (
              rows.map(renderRow)
            )}
          </tbody>
        )}
      </table>
    </div>
  );
}
