/**
 * TableShell (publicaciones-ml-vista P10b.T2). Structure and behaviour only:
 * the unit project runs with `css: false`, so "sticky inside its own
 * scroller" is proved in real Chromium by `src/test/visual/kit.visual.test.jsx`.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TableShell from './TableShell';

// jsdom lays nothing out, so the virtualizer is told which rows the scroller shows: the first `view.last + 1`.
const view = vi.hoisted(() => ({ last: 19, scrollToIndex: () => {} }));
vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count, getItemKey }) => {
    const items = Array.from({ length: Math.min(count, view.last + 1) }, (_, index) => ({
      index,
      key: getItemKey(index),
      start: index * 56,
      end: (index + 1) * 56,
    }));
    return {
      getVirtualItems: () => items,
      getTotalSize: () => count * 56,
      measureElement: () => {},
      scrollToIndex: (...args) => view.scrollToIndex(...args),
    };
  },
}));

const COLUMNS = [
  { key: 'title', header: 'Publicación', width: 320, render: (r) => r.title },
  { key: 'price', header: 'Precio', width: '12%', sortable: true, render: (r) => r.price },
  { key: 'stock', header: 'Stock', sortable: true, render: (r) => r.stock },
];
const ROWS = [
  { id: 'A', title: 'Router AX', price: 100, stock: 3 },
  { id: 'B', title: 'Switch 8p', price: 50, stock: 0 },
];

const renderShell = (props = {}) =>
  render(<TableShell columns={COLUMNS} rows={ROWS} getRowKey={(r) => r.id} ariaLabel="Publicaciones" {...props} />);

describe('structure', () => {
  it('renders its own scroller wrapping a labelled table', () => {
    const { container } = renderShell();
    const scroller = container.querySelector('[data-table-shell-scroller]');
    expect(scroller).not.toBeNull();
    expect(within(scroller).getByRole('table', { name: 'Publicaciones' })).toBeInTheDocument();
  });

  it('renders one th per column and one row per item', () => {
    renderShell();
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Publicación',
      'Precio',
      'Stock',
    ]);
    expect(screen.getByText('Router AX')).toBeInTheDocument();
    expect(screen.getByText('Switch 8p')).toBeInTheDocument();
  });

  it('marks the first column of header and body as the pinned one', () => {
    const { container } = renderShell();
    expect(container.querySelector('thead th')).toHaveAttribute('data-pinned');
    expect(container.querySelector('tbody tr td')).toHaveAttribute('data-pinned');
    expect(container.querySelectorAll('[data-pinned]')).toHaveLength(1 + ROWS.length);
  });

  it('names the column of every header and body cell (data-column), whatever the header rows look like', () => {
    const { container } = renderShell();
    expect([...container.querySelectorAll('thead th')].map((th) => th.dataset.column)).toEqual(['title', 'price', 'stock']);
    expect([...container.querySelectorAll('tbody tr:first-child td')].map((td) => td.dataset.column)).toEqual(['title', 'price', 'stock']);
  });

  it('emits a colgroup with the declared widths (numbers as px, strings verbatim)', () => {
    const { container } = renderShell();
    const cols = [...container.querySelectorAll('colgroup col')];
    expect(cols).toHaveLength(3);
    expect(cols.map((c) => c.style.width)).toEqual(['320px', '12%', '']);
  });

  it('shows the empty message and no body rows without data', () => {
    renderShell({ rows: [], emptyMessage: 'Sin publicaciones' });
    expect(screen.getByText('Sin publicaciones')).toBeInTheDocument();
  });

  it('passes the offset to the scroller as --table-shell-offset', () => {
    const { container } = renderShell({ offset: '260px' });
    expect(container.querySelector('[data-table-shell-scroller]').style.getPropertyValue('--table-shell-offset')).toBe(
      '260px',
    );
  });
});

describe('column sizing (fill, resizable)', () => {
  const SIZED = [
    { key: 'title', header: 'Publicación', width: 300, minWidth: 200, fill: true, resizable: true, render: (r) => r.title },
    { key: 'price', header: 'Precio', width: 120, render: (r) => r.price },
    { key: 'stock', header: 'Stock', width: 60, render: (r) => r.stock },
  ];
  const cols = (container) => [...container.querySelectorAll('col')].map((col) => col.style.width);

  // Owner 2026-12-10: "si quiero achicar la última columna no me deja por que la tabla está clavada al borde".
  it('in a table the user cannot resize, leaves the fill column without a width so it takes the room left', () => {
    // Ventas por fuera: nothing there can be narrowed, so filling the container is only a gain.
    const { container } = renderShell({ columns: SIZED });
    expect(cols(container)).toEqual(['', '120px', '60px']);
    expect(container.querySelector('table').style.width).toBe('');
    expect(container.querySelector('table').style.minWidth).toBe('480px');
  });

  it('gives a fill column without a user width its default width, and the table the sum of its columns', () => {
    const { container } = renderShell({ columns: SIZED, onColumnResize: vi.fn() });
    expect(cols(container)).toEqual(['300px', '120px', '60px']);
    expect(container.querySelector('table').style.width).toBe('480px');
    expect(container.querySelector('table').style.minWidth).toBe('480px');
  });

  it('makes a table of plain px columns exactly their sum, and narrower when the last column is narrowed', () => {
    const PLAIN = SIZED.map((column) => ({ ...column, fill: false, resizable: true }));
    const { container, rerender } = renderShell({ columns: PLAIN, onColumnResize: vi.fn() });
    expect(container.querySelector('table').style.width).toBe('480px');
    rerender(
      <TableShell
        columns={PLAIN}
        rows={ROWS}
        getRowKey={(r) => r.id}
        columnWidths={{ stock: 40 }}
        onColumnResize={vi.fn()}
      />,
    );
    expect(cols(container)).toEqual(['300px', '120px', '40px']);
    expect(container.querySelector('table').style.width).toBe('460px');
  });

  it('leaves the table to the stylesheet when a column has no px width (nothing to add up)', () => {
    const { container } = renderShell();
    expect(container.querySelector('table').style.width).toBe('');
  });

  it("gives the fill column the user's width and the table exactly the columns' width", () => {
    const { container } = renderShell({ columns: SIZED, columnWidths: { title: 500 }, onColumnResize: vi.fn() });
    expect(cols(container)).toEqual(['500px', '120px', '60px']);
    expect(container.querySelector('table').style.width).toBe('680px');
  });

  it('draws a grip only on resizable columns, and only with onColumnResize', () => {
    const { unmount } = renderShell({ columns: SIZED });
    expect(screen.queryByRole('separator')).toBeNull();
    unmount();
    renderShell({ columns: SIZED, onColumnResize: vi.fn() });
    expect(screen.getAllByRole('separator')).toHaveLength(1);
    expect(screen.getByRole('separator', { name: 'Ajustar ancho de Publicación' })).toHaveAttribute('aria-orientation', 'vertical');
  });

  it('resizes with the arrows (never under minWidth) and goes back to default on a double click', () => {
    const onColumnResize = vi.fn();
    renderShell({ columns: SIZED, onColumnResize });
    const grip = screen.getByRole('separator', { name: 'Ajustar ancho de Publicación' });
    fireEvent.keyDown(grip, { key: 'ArrowRight' });
    // jsdom lays out nothing (width 0): the minimum wins.
    expect(onColumnResize).toHaveBeenLastCalledWith('title', 200);
    fireEvent.keyDown(grip, { key: 'Enter' });
    expect(onColumnResize).toHaveBeenCalledTimes(1);
    fireEvent.doubleClick(grip);
    expect(onColumnResize).toHaveBeenLastCalledWith('title', null);
  });

  it('drags the grip: the width follows the pointer from where it started', () => {
    const onColumnResize = vi.fn();
    renderShell({ columns: SIZED, onColumnResize });
    const grip = screen.getByRole('separator');
    grip.closest('th').getBoundingClientRect = () => ({ width: 300 });
    fireEvent.pointerDown(grip, { clientX: 100 });
    fireEvent.pointerMove(document, { clientX: 160 });
    expect(onColumnResize).toHaveBeenLastCalledWith('title', 360);
    fireEvent.pointerUp(document);
    fireEvent.pointerMove(document, { clientX: 400 });
    expect(onColumnResize).toHaveBeenCalledTimes(1);
  });

  it('stops following the pointer when the browser cancels the drag', () => {
    const onColumnResize = vi.fn();
    renderShell({ columns: SIZED, onColumnResize });
    const grip = screen.getByRole('separator');
    grip.closest('th').getBoundingClientRect = () => ({ width: 300 });
    fireEvent.pointerDown(grip, { clientX: 100 });
    fireEvent.pointerCancel(document);
    fireEvent.pointerMove(document, { clientX: 400 });
    expect(onColumnResize).not.toHaveBeenCalled();
  });

  it('never sorts when the grip of a sortable column is used', () => {
    const onSort = vi.fn();
    renderShell({ columns: [{ ...SIZED[0], sortable: true }, ...SIZED.slice(1)], onSort, onColumnResize: vi.fn() });
    fireEvent.click(screen.getByRole('separator'));
    expect(onSort).not.toHaveBeenCalled();
  });
});

describe('column groups', () => {
  // Like Métricas ML's board: a labelled group spans its columns; a column of no group spans both header rows.
  const GROUPED = [
    { key: 'title', header: 'Publicación', render: (r) => r.title },
    { key: 'price', header: 'Precio', sortable: true, render: (r) => r.price },
    { key: 'units', header: '7D', group: 'Ventas', render: () => '1' },
    { key: 'units30', header: '30D', group: 'Ventas', render: () => '2' },
    { key: 'stock', header: 'Propio', group: 'Stock', render: (r) => r.stock },
    { key: 'x', header: 'Extra', render: () => '' },
  ];

  it('adds a group row: a labelled group spans its columns, a column of no group spans both rows', () => {
    const { container } = renderShell({ columns: GROUPED });
    const [groupRow, leafRow] = container.querySelectorAll('thead tr');
    expect([...groupRow.querySelectorAll('th')].map((c) => [c.textContent, c.colSpan, c.rowSpan])).toEqual([
      ['Publicación', 1, 2],
      ['Precio', 1, 2],
      ['Ventas', 2, 1],
      ['Stock', 1, 1],
      ['Extra', 1, 2],
    ]);
    expect([...leafRow.querySelectorAll('th')].map((c) => c.textContent)).toEqual(['7D', '30D', 'Propio']);
    expect(container.querySelectorAll('thead tr')).toHaveLength(2);
  });

  it('keeps one column header per column, pinned and sortable where they were', async () => {
    const onSort = vi.fn();
    const { container } = renderShell({ columns: GROUPED, onSort, sort: { key: 'price', dir: 'asc' } });
    const leaves = container.querySelectorAll('thead th[scope="col"]');
    expect([...leaves].map((h) => h.textContent).sort()).toEqual(['30D', '7D', 'Extra', 'Precio', 'Propio', 'Publicación']);
    expect(container.querySelectorAll('thead [data-pinned]')).toHaveLength(1);
    expect(screen.getByRole('columnheader', { name: /Precio/ })).toHaveAttribute('aria-sort', 'ascending');
    await userEvent.click(screen.getByRole('button', { name: /Precio/ }));
    expect(onSort).toHaveBeenCalledWith('price', expect.objectContaining({ shiftKey: false }));
  });

  it("puts a column's headerControl before its title, outside the sort button", async () => {
    const onSort = vi.fn();
    const onPick = vi.fn();
    const control = <input type="checkbox" aria-label="Seleccionar todo" onChange={onPick} />;
    renderShell({ columns: [COLUMNS[0], { ...COLUMNS[1], headerControl: control }], onSort });
    const header = screen.getByRole('columnheader', { name: /Precio/ });
    const checkbox = within(header).getByRole('checkbox', { name: 'Seleccionar todo' });
    expect(within(header).getByRole('button', { name: 'Precio' })).not.toContainElement(checkbox);
    expect(checkbox.compareDocumentPosition(within(header).getByRole('button')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await userEvent.click(checkbox);
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onSort).not.toHaveBeenCalled();
  });

  it('marks where each group starts, in the header and in every body row, for its divider', () => {
    const { container } = renderShell({ columns: GROUPED });
    const startsOf = (cells) => [...cells].map((c) => c.hasAttribute('data-group-start'));
    // Publicación and Precio share no group: no divider between them; one at each group edge.
    expect(startsOf(container.querySelectorAll('tbody tr:first-child td'))).toEqual([false, false, true, false, true, true]);
    const [groupRow, leafRow] = container.querySelectorAll('thead tr');
    expect(startsOf(groupRow.querySelectorAll('th'))).toEqual([false, false, true, true, true]);
    expect(startsOf(leafRow.querySelectorAll('th'))).toEqual([true, false, true]);
  });

  it('repeats a group header for each run when its columns are split by another column (owner 09/12)', () => {
    const split = [GROUPED[0], GROUPED[2], GROUPED[4], GROUPED[3], GROUPED[1]];
    const { container } = renderShell({ columns: split });
    const [groupRow, leafRow] = container.querySelectorAll('thead tr');
    expect([...groupRow.querySelectorAll('th')].map((c) => [c.textContent, c.colSpan])).toEqual([
      ['Publicación', 1],
      ['Ventas', 1],
      ['Stock', 1],
      ['Ventas', 1],
      ['Precio', 1],
    ]);
    expect([...leafRow.querySelectorAll('th')].map((c) => c.textContent)).toEqual(['7D', 'Propio', '30D']);
  });

  it('has a single header row and no dividers when no column declares a group', () => {
    const { container } = renderShell();
    expect(container.querySelectorAll('thead tr')).toHaveLength(1);
    expect(container.querySelectorAll('[data-group-start]')).toHaveLength(0);
  });
});

describe('sorting', () => {
  it('renders sort buttons only for sortable columns', () => {
    renderShell();
    expect(screen.queryByRole('button', { name: /Publicación/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Precio/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Stock/ })).toBeInTheDocument();
  });

  it('calls onSort with the column key', async () => {
    const onSort = vi.fn();
    renderShell({ onSort });
    await userEvent.click(screen.getByRole('button', { name: /Precio/ }));
    expect(onSort).toHaveBeenCalledWith('price', expect.objectContaining({ shiftKey: false }));
  });

  it('passes the click so a page can tell Shift+click (add a sort key) from a plain click', () => {
    const onSort = vi.fn();
    renderShell({ onSort });
    fireEvent.click(screen.getByRole('button', { name: /Stock/ }), { shiftKey: true });
    expect(onSort).toHaveBeenCalledWith('stock', expect.objectContaining({ shiftKey: true }));
  });

  it('numbers the columns of a sort by several keys, each with its own arrow', () => {
    const keys = [
      { key: 'stock', dir: 'desc' },
      { key: 'price', dir: 'asc' },
    ];
    renderShell({ sort: { ...keys[0], keys } });
    const [, price, stock] = screen.getAllByRole('columnheader');
    expect(within(stock).getByTestId('sort-order')).toHaveTextContent('1');
    expect(within(price).getByTestId('sort-order')).toHaveTextContent('2');
    expect(within(stock).getByTestId('sort-arrow-desc')).toBeInTheDocument();
    expect(within(price).getByTestId('sort-arrow-asc')).toBeInTheDocument();
    expect(stock).toHaveAttribute('aria-sort', 'descending'); // the first key only
    expect(price).not.toHaveAttribute('aria-sort');
  });

  it('shows no number for a sort by one key', () => {
    renderShell({ sort: { key: 'price', dir: 'asc', keys: [{ key: 'price', dir: 'asc' }] } });
    expect(screen.queryByTestId('sort-order')).not.toBeInTheDocument();
  });

  it('exposes aria-sort on the active column only', () => {
    renderShell({ sort: { key: 'price', dir: 'desc' } });
    const headers = screen.getAllByRole('columnheader');
    expect(headers[1]).toHaveAttribute('aria-sort', 'descending');
    expect(headers[2]).not.toHaveAttribute('aria-sort');
    expect(headers[0]).not.toHaveAttribute('aria-sort');
  });

  it('maps asc to ascending', () => {
    renderShell({ sort: { key: 'stock', dir: 'asc' } });
    expect(screen.getAllByRole('columnheader')[2]).toHaveAttribute('aria-sort', 'ascending');
  });
});

describe('tree rows', () => {
  const TREE = [
    { id: 'g', title: 'Grupo', depth: 0 },
    { id: 'c', title: 'Hijo', depth: 2 },
  ];

  it('sets --indent from getRowDepth and defaults to 0', () => {
    renderShell({ rows: TREE, getRowDepth: (r) => r.depth });
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows[0].style.getPropertyValue('--indent')).toBe('0');
    expect(rows[1].style.getPropertyValue('--indent')).toBe('2');
  });

  it('defaults --indent to 0 without getRowDepth', () => {
    renderShell();
    expect(screen.getAllByRole('row')[1].style.getPropertyValue('--indent')).toBe('0');
  });
});

describe('renderSubRows', () => {
  it('renders the returned rows right after their parent row', () => {
    const renderSubRows = (row) =>
      row.id === 'A' ? (
        <tr data-testid="sub">
          <td colSpan={3}>variación de A</td>
        </tr>
      ) : null;
    const { container } = renderShell({ renderSubRows });
    const trs = [...container.querySelectorAll('tbody tr')];
    expect(trs).toHaveLength(3);
    expect(trs[1]).toHaveAttribute('data-testid', 'sub');
    expect(trs[2]).toHaveTextContent('Switch 8p');
  });
});

describe('row interaction', () => {
  it('calls onRowClick with the row and flags the selected one with aria-current', async () => {
    const onRowClick = vi.fn();
    renderShell({ onRowClick, selectedKey: 'B' });
    const rows = screen.getAllByRole('row');
    expect(rows[2]).toHaveAttribute('aria-current', 'true');
    expect(rows[2]).toHaveAttribute('data-selected');
    expect(rows[1]).not.toHaveAttribute('aria-current');
    await userEvent.click(screen.getByText('Router AX'));
    expect(onRowClick).toHaveBeenCalledWith(ROWS[0], expect.objectContaining({ type: 'click' }));
  });

  it('hands the click event over, so a page can tell Ctrl/Cmd+click from a plain click', async () => {
    const onRowClick = vi.fn();
    renderShell({ onRowClick });
    fireEvent.click(screen.getByText('Router AX'), { ctrlKey: true });
    expect(onRowClick.mock.calls.at(-1)[1].ctrlKey).toBe(true);
    await userEvent.click(screen.getByText('Router AX'));
    expect(onRowClick.mock.calls.at(-1)[1].ctrlKey).toBe(false);
  });

  it('never uses aria-selected (invalid on a plain table row)', () => {
    const { container } = renderShell({ onRowClick: vi.fn(), selectedKey: 'B' });
    expect(container.querySelector('[aria-selected]')).toBeNull();
  });

  it('makes clickable rows keyboard reachable and activates them with Enter and Space', async () => {
    const onRowClick = vi.fn();
    renderShell({ onRowClick });
    const row = screen.getAllByRole('row')[1];
    expect(row).toHaveAttribute('tabindex', '0');
    row.focus();
    await userEvent.keyboard('{Enter}');
    expect(onRowClick).toHaveBeenLastCalledWith(ROWS[0], expect.objectContaining({ type: 'keydown' }));
    await userEvent.keyboard(' ');
    expect(onRowClick).toHaveBeenCalledTimes(2);
  });

  it('does not hijack keys typed inside a control within the row', async () => {
    const onRowClick = vi.fn();
    const columns = [{ key: 'n', header: 'Nota', render: () => <input aria-label="nota" /> }];
    renderShell({ columns, onRowClick });
    await userEvent.click(screen.getAllByLabelText('nota')[0]);
    onRowClick.mockClear();
    await userEvent.keyboard(' {Enter}');
    expect(onRowClick).not.toHaveBeenCalled();
  });

  it('does not open the row when a click lands on a control inside a cell', async () => {
    const onRowClick = vi.fn();
    const inner = vi.fn();
    const columns = [
      { key: 'a', header: 'A', render: (r) => r.title },
      {
        key: 'b',
        header: 'B',
        render: () => (
          <>
            <button type="button" onClick={inner}>
              copiar
            </button>
            <a href="#x">ver</a>
          </>
        ),
      },
    ];
    renderShell({ columns, onRowClick });
    await userEvent.click(screen.getAllByRole('button', { name: 'copiar' })[0]);
    await userEvent.click(screen.getAllByRole('link', { name: 'ver' })[0]);
    expect(inner).toHaveBeenCalledTimes(1);
    expect(onRowClick).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText('Router AX'));
    expect(onRowClick).toHaveBeenCalledTimes(1);
  });

  it('does not make rows clickable or focusable without onRowClick', () => {
    renderShell();
    const row = screen.getAllByRole('row')[1];
    expect(row).not.toHaveAttribute('data-clickable');
    expect(row).not.toHaveAttribute('tabindex');
  });
});

describe('row tone (getRowTone)', () => {
  it('paints a row with its tone and marks another with a hint, leaving the rest alone', () => {
    const tones = { A: { background: 'var(--product-urgent-bg)', text: 'var(--product-urgent-text)' }, B: { marker: 'var(--product-info-bg)', label: 'Color global: Info' } };
    renderShell({ getRowTone: (r) => tones[r.id] ?? null, rows: [...ROWS, { id: 'C', title: 'AP', price: 1, stock: 1 }] });
    const [painted, hinted, plain] = screen.getAllByRole('row').slice(1);
    expect(painted).toHaveAttribute('data-tone');
    expect(painted.style.getPropertyValue('--row-tone-bg')).toBe('var(--product-urgent-bg)');
    expect(painted.style.getPropertyValue('--row-tone-fg')).toBe('var(--product-urgent-text)');
    expect(hinted).not.toHaveAttribute('data-tone');
    expect(hinted).toHaveAttribute('data-marker');
    expect(hinted.style.getPropertyValue('--row-marker')).toBe('var(--product-info-bg)');
    expect(hinted).toHaveAttribute('title', 'Color global: Info');
    expect(plain).not.toHaveAttribute('data-tone');
    expect(plain).not.toHaveAttribute('data-marker');
  });
});

describe('the end of a virtualized table (onEndReached)', () => {
  const many = (count, from = 0) =>
    Array.from({ length: count }, (_, i) => ({ id: `R${from + i}`, title: `Row ${from + i}`, price: i, stock: i }));
  afterEach(() => {
    view.last = 19;
  });

  it('is reached once the last rows come into view, once per rows, and again when more rows arrive', () => {
    const onEndReached = vi.fn();
    const rows = many(200);
    view.last = 150; // 49 rows below the view: far from the end
    const { rerender } = renderShell({ rows, virtualizeFrom: 100, onEndReached });
    expect(onEndReached).not.toHaveBeenCalled();
    view.last = 199 - 15; // within OVERSCAN of the last row
    rerender(<TableShell columns={COLUMNS} rows={rows} getRowKey={(r) => r.id} virtualizeFrom={100} onEndReached={onEndReached} />);
    expect(onEndReached).toHaveBeenCalledTimes(1);
    rerender(<TableShell columns={COLUMNS} rows={rows} getRowKey={(r) => r.id} virtualizeFrom={100} onEndReached={onEndReached} />);
    expect(onEndReached).toHaveBeenCalledTimes(1); // the same rows: not again
    const more = [...rows, ...many(100, 200)];
    view.last = 299;
    rerender(<TableShell columns={COLUMNS} rows={more} getRowKey={(r) => r.id} virtualizeFrom={100} onEndReached={onEndReached} />);
    expect(onEndReached).toHaveBeenCalledTimes(2);
  });

  it('is never reached by a table that renders every row', () => {
    const onEndReached = vi.fn();
    view.last = 199;
    renderShell({ rows: many(200), onEndReached });
    renderShell({ rows: many(50), virtualizeFrom: 100, onEndReached });
    expect(onEndReached).not.toHaveBeenCalled();
  });
});

// "Filas finas" belongs to the table (handoffs/tienda-a-pubml-plan.md P2): a page passes `density` instead of wrapping
// the table in its own CSS.
describe('density', () => {
  it('carries no mark unless asked, then normal or dense', () => {
    const { container, rerender } = renderShell();
    const scroller = () => container.querySelector('[data-table-shell-scroller]');
    // Unset: a page's own box around the table (Publicaciones ML) still decides.
    expect(scroller()).not.toHaveAttribute('data-density');

    rerender(<TableShell columns={COLUMNS} rows={ROWS} getRowKey={(r) => r.id} ariaLabel="Publicaciones" density="normal" />);
    expect(scroller()).toHaveAttribute('data-density', 'normal');

    rerender(<TableShell columns={COLUMNS} rows={ROWS} getRowKey={(r) => r.id} ariaLabel="Publicaciones" density="dense" />);
    expect(scroller()).toHaveAttribute('data-density', 'dense');
    expect(screen.getByText('Router AX').closest('[data-density]')).toBe(scroller());
  });
});

// buscar-en-tabla: the row the in-table find lands on is marked and brought into view, rendered or not.
describe('markedKey', () => {
  const many = (count) => Array.from({ length: count }, (_, i) => ({ id: `R${i}`, title: `Row ${i}`, price: i, stock: i }));
  afterEach(() => {
    view.scrollToIndex = () => {};
  });

  it('marks the row and scrolls it into view; no other row is marked', () => {
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView');
    const { container } = renderShell({ markedKey: 'B' });

    const marked = container.querySelectorAll('[data-find-match]');
    expect(marked).toHaveLength(1);
    expect(within(marked[0]).getByText('Switch 8p')).toBeInTheDocument();
    expect(scroll.mock.contexts.at(-1)).toBe(marked[0]);
    scroll.mockRestore();
  });

  it('matches a key given as text to a numeric row key', () => {
    const { container } = render(
      <TableShell columns={COLUMNS} rows={[{ id: 7, title: 'Siete' }]} getRowKey={(r) => r.id} markedKey="7" />,
    );
    expect(container.querySelector('[data-find-match]')).not.toBeNull();
  });

  it('a virtualized table scrolls to the row even when it is not in the DOM', () => {
    view.scrollToIndex = vi.fn();
    renderShell({ rows: many(300), virtualizeFrom: 100, markedKey: 'R250' });

    expect(view.scrollToIndex).toHaveBeenCalledWith(250, { align: 'center' });
  });

  it('without markedKey nothing is marked', () => {
    const { container } = renderShell();
    expect(container.querySelector('[data-find-match]')).toBeNull();
  });
});

// #2532 verifier: a resizable table cuts a narrowed header with "…", so every header there names itself in full as
// its tooltip; a table the user cannot resize never cuts one and stays as it was (no tooltip, no clipping mark).
describe('header tooltips (resizable tables)', () => {
  const HEADERS = [
    { key: 'title', header: 'Publicación', width: 200, resizable: true, render: (r) => r.title },
    { key: 'price', header: 'Precio', title: 'Precio de lista', width: 100, sortable: true, render: (r) => r.price },
    { key: 'cov', header: <span>Cob.</span>, label: 'Días de cobertura', width: 80, render: () => '' },
    { key: 'rot', header: <span>Veces</span>, label: 'Rotación', title: 'Ventas sobre stock', width: 80, render: () => '' },
    { key: 'icon', header: <span>?</span>, title: 'Solo explicación', width: 40, render: () => '' },
    { key: 'u7', header: '7D', group: 'Ventas', width: 60, render: () => '1' },
    { key: 'u30', header: '30D', group: 'Ventas', width: 60, render: () => '2' },
  ];
  const head = (container, key) => container.querySelector(`thead th[data-column="${key}"]`);

  it('marks a resizable table so only it cuts its headers', () => {
    const { container, unmount } = renderShell({ columns: HEADERS, onColumnResize: vi.fn() });
    expect(container.querySelector('table')).toHaveAttribute('data-resizable');
    unmount();
    expect(renderShell({ columns: HEADERS }).container.querySelector('table')).not.toHaveAttribute('data-resizable');
  });

  it('gives every leaf header its full text as a tooltip, with its explanation after a dash', () => {
    const { container } = renderShell({ columns: HEADERS, onColumnResize: vi.fn() });
    expect(head(container, 'title')).toHaveAttribute('title', 'Publicación');
    expect(head(container, 'price')).toHaveAttribute('title', 'Precio — Precio de lista');
    expect(head(container, 'cov')).toHaveAttribute('title', 'Días de cobertura');
    expect(head(container, 'rot')).toHaveAttribute('title', 'Rotación — Ventas sobre stock');
    expect(head(container, 'icon')).toHaveAttribute('title', 'Solo explicación');
    expect(head(container, 'u7')).toHaveAttribute('title', '7D');
  });

  it('gives a group header its label as a tooltip', () => {
    const { container } = renderShell({ columns: HEADERS, onColumnResize: vi.fn() });
    expect(container.querySelector('thead th[scope="colgroup"]')).toHaveAttribute('title', 'Ventas');
  });

  it('puts a sortable label in its own span inside the sort button, the arrow after it', () => {
    renderShell({ columns: HEADERS, onColumnResize: vi.fn(), sort: { key: 'price', dir: 'asc' } });
    const button = screen.getByRole('button', { name: /Precio/ });
    const label = within(button).getByText('Precio');
    expect(label.tagName).toBe('SPAN');
    expect(label.parentElement).toBe(button);
    expect(button.firstElementChild).toBe(label);
    expect(within(button).getByTestId('sort-arrow-asc')).toBeInTheDocument();
  });

  it('shows only the explanation as a tooltip in a table the user cannot resize (it never cuts a header)', () => {
    const { container } = renderShell({ columns: HEADERS });
    expect([...container.querySelectorAll('thead th[title]')].map((th) => [th.dataset.column, th.title])).toEqual([
      ['price', 'Precio de lista'],
      ['rot', 'Ventas sobre stock'],
      ['icon', 'Solo explicación'],
    ]);
  });
});
