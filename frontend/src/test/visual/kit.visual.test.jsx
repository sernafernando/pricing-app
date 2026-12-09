/**
 * Kit layout primitives — SplitPanelLayout + TableShell in real Chromium
 * (publicaciones-ml-vista P10b.T4).
 *
 * jsdom has no layout, so "the panel never covers the table" and "the header
 * never lands on the first row" cannot be unit tested. This suite renders a
 * harness that exists only inside this file (the components are not used by
 * any page yet) and asserts the geometry promises at the widths operators
 * actually use, plus the 1279/1000 cases that broke Ventas ML in #1419.
 *
 *   pnpm exec vitest run --project=visual kit
 */
import { useState } from 'react';
import { beforeEach, describe, it, expect } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme, tokenPx } from './visualHelpers';
import SplitPanelLayout, { PANEL_MIN_WIDTH, TABLE_MIN_WIDTH } from '../../components/kit/SplitPanelLayout';
import TableShell from '../../components/kit/TableShell';

const COLUMN_COUNT = 12;
const COLUMNS = [
  { key: 'title', header: 'Publicación', width: 260, group: 'Datos', render: (r) => r.title },
  ...Array.from({ length: COLUMN_COUNT }, (_, i) => ({
    key: `c${i}`,
    header: `Col ${i}`,
    width: 150,
    sortable: true,
    group: i < 4 ? 'Datos' : 'Métricas',
    render: (r) => `${r.id}-${i}`,
  })),
];
const UNGROUPED = COLUMNS.map((column) => ({ ...column, group: undefined }));
const ROWS = Array.from({ length: 80 }, (_, i) => ({ id: i, title: `Publicación ${i}` }));

const Shell = ({ children }) => (
  <div
    data-shell
    style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: 'var(--cf-sidebar-width-collapsed)' }}
  >
    {children}
  </div>
);

const Harness = ({ open, grouped = true, tree = false, resizeKey }) => (
  <Shell>
    <div style={{ padding: 'var(--spacing-lg)' }}>
      <SplitPanelLayout
        open={open}
        onClose={() => {}}
        width="lg"
        ariaLabel="Detalle"
        resizeKey={resizeKey}
        panel={<div style={{ padding: 16, height: 1200 }}>Panel de detalle</div>}
      >
        <TableShell
          columns={grouped ? COLUMNS : UNGROUPED}
          rows={ROWS}
          getRowKey={(r) => r.id}
          getRowDepth={tree ? (r) => r.id % 3 : undefined}
          ariaLabel="Publicaciones"
          offset="200px"
        />
      </SplitPanelLayout>
      {/* Makes the PAGE scrollable too, so the #1419 shape (page scroll +
          a horizontal scroll container) is actually exercised. */}
      <div style={{ height: 900 }} />
    </div>
  </Shell>
);

const mount = async ({ width, height = 700, theme = 'light', open = false, ...rest }) => {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  window.scrollTo(0, 0);
  return render(<Harness open={open} {...rest} />);
};

const scrollerOf = () => document.querySelector('[data-table-shell-scroller]');
const rect = (el) => el.getBoundingClientRect();
const frame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

const WIDTHS = [1920, 1366, 1279, 1024, 1000];

describe('SplitPanelLayout (visual)', () => {
  for (const width of WIDTHS) {
    it(`${width}: opening the panel shrinks the table and never covers it`, async () => {
      const screen = await mount({ width });
      const closedWidth = rect(scrollerOf()).width;
      expect(closedWidth).toBeGreaterThan(0);

      await screen.rerender(<Harness open />);
      await frame();
      const panel = document.querySelector('aside');
      const scroller = scrollerOf();
      const table = rect(scroller);
      const side = rect(panel);

      // S61.1: the table's right edge is left of the panel's left edge.
      expect(table.right).toBeLessThanOrEqual(side.left + 0.5);
      // It really shrank: it did not keep the full width underneath.
      expect(table.width).toBeLessThan(closedWidth - 100);
      // The panel sits inside the viewport and the page does not grow sideways.
      expect(side.right).toBeLessThanOrEqual(width + 0.5);
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
      // Nothing of the panel overlays any table pixel: probe the table's
      // right-most column inside the scroller.
      const probe = document.elementFromPoint(table.right - 3, table.top + table.height / 2);
      expect(scroller.contains(probe)).toBe(true);
      // Capped at 42vw (plus a hair for the border).
      expect(side.width).toBeLessThanOrEqual(width * 0.42 + 1);
      // Not a fixed sheet.
      expect(getComputedStyle(panel).position).toBe('sticky');
      screen.unmount();
    });
  }

  it('lg is wider than md when there is room (1920)', async () => {
    const screen = await mount({ width: 1920, open: true });
    await frame();
    expect(rect(document.querySelector('aside')).width).toBeCloseTo(tokenPx('--split-panel-width-lg'), 0);
    screen.unmount();
  });

  it('the panel sits below the TopBar and its sticky offset clears it', async () => {
    const screen = await mount({ width: 1366, open: true });
    await frame();
    const panel = document.querySelector('aside');
    expect(rect(panel).top).toBeGreaterThanOrEqual(tokenPx('--cf-topbar-height') - 0.5);
    expect(Number.parseFloat(getComputedStyle(panel).top)).toBeGreaterThanOrEqual(tokenPx('--cf-topbar-height'));
    // It never outgrows the viewport: taller content scrolls inside it.
    expect(rect(panel).height).toBeLessThanOrEqual(700 - tokenPx('--cf-topbar-height'));
    screen.unmount();
  });
});

describe('SplitPanelLayout resizing (visual)', () => {
  const KEY = 'visual-test';
  const handle = () => document.querySelector('[role="separator"]');
  const drag = async (dx) => {
    const box = rect(handle());
    const x = box.left + box.width / 2;
    const y = box.top + 50;
    handle().dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: x, clientY: y }));
    window.dispatchEvent(new PointerEvent('pointermove', { buttons: 1, clientX: x + dx, clientY: y }));
    window.dispatchEvent(new PointerEvent('pointerup', { clientX: x + dx, clientY: y }));
    await frame();
  };

  beforeEach(() => localStorage.clear());

  for (const width of [1920, 1366, 1000]) {
    it(`${width}: until resized, the panel and table sit exactly where they do without resizing`, async () => {
      const plain = await mount({ width, open: true });
      await frame();
      const before = { panel: rect(document.querySelector('aside')), table: rect(scrollerOf()) };
      plain.unmount();

      const screen = await mount({ width, open: true, resizeKey: KEY });
      await frame();
      const panel = rect(document.querySelector('aside'));
      expect(panel.left).toBeCloseTo(before.panel.left, 0);
      expect(panel.width).toBeCloseTo(before.panel.width, 0);
      expect(rect(scrollerOf()).width).toBeCloseTo(before.table.width, 0);
      screen.unmount();
    });
  }

  it('dragging left widens the panel past the 42vw cap and the table shrinks, never covered', async () => {
    const screen = await mount({ width: 1366, open: true, resizeKey: KEY });
    await frame();
    const start = rect(document.querySelector('aside')).width;
    await drag(-200);
    const panel = rect(document.querySelector('aside'));
    const table = rect(scrollerOf());
    expect(panel.width).toBeCloseTo(start + 200, 0);
    expect(panel.width).toBeGreaterThan(1366 * 0.42);
    expect(table.right).toBeLessThanOrEqual(rect(handle()).left + 0.5);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(1366);
    expect(localStorage.getItem(`split-panel-width:${KEY}`)).toBe(String(Math.round(start + 200)));
    screen.unmount();
  });

  it('both sides keep their minimum however far the divider is dragged', async () => {
    const screen = await mount({ width: 1366, open: true, resizeKey: KEY });
    await frame();
    await drag(-2000);
    expect(rect(scrollerOf()).width).toBeGreaterThanOrEqual(TABLE_MIN_WIDTH - 1);
    await drag(2000);
    expect(rect(document.querySelector('aside')).width).toBeCloseTo(PANEL_MIN_WIDTH, 0);
    screen.unmount();
  });

  it('when the default width leaves the table under its minimum, narrowing is not one-way: it widens back to the default', async () => {
    await page.viewport(1366, 700);
    setTheme('light');
    // A grid much narrower than the viewport: 42vw still allows the 560px token, the table's minimum does not.
    const screen = await render(
      <div style={{ width: 900 }}>
        <SplitPanelLayout open onClose={() => {}} width="lg" ariaLabel="Detalle" resizeKey={KEY} panel={<div>Panel</div>}>
          <div style={{ height: 200 }}>Tabla</div>
        </SplitPanelLayout>
      </div>,
    );
    await frame();
    const defaultWidth = rect(document.querySelector('aside')).width;
    expect(defaultWidth).toBeCloseTo(tokenPx('--split-panel-width-lg'), 0);
    await drag(100);
    expect(rect(document.querySelector('aside')).width).toBeCloseTo(defaultWidth - 100, 0);
    await drag(-300);
    expect(rect(document.querySelector('aside')).width).toBeCloseTo(defaultWidth, 0);
    screen.unmount();
  });

  it('on a window where the default is under the panel minimum, widening is not one-way either', async () => {
    const screen = await mount({ width: 800, open: true, resizeKey: KEY });
    await frame();
    const defaultWidth = rect(document.querySelector('aside')).width;
    expect(defaultWidth).toBeLessThan(PANEL_MIN_WIDTH);
    await drag(-20);
    expect(rect(document.querySelector('aside')).width).toBeCloseTo(Math.floor(defaultWidth) + 20, 0);
    // Up to the panel's minimum, the same bound the keyboard and the drag use.
    await drag(-200);
    expect(rect(document.querySelector('aside')).width).toBeCloseTo(PANEL_MIN_WIDTH, 0);
    await drag(300);
    expect(rect(document.querySelector('aside')).width).toBeCloseTo(Math.floor(defaultWidth), 0);
    screen.unmount();
  });

  it('a width saved on a wide screen is no wider on a narrow one than the table minimum or the default allow', async () => {
    const plain = await mount({ width: 1000, open: true });
    await frame();
    const defaultTable = rect(scrollerOf()).width;
    plain.unmount();

    localStorage.setItem(`split-panel-width:${KEY}`, '1200');
    const screen = await mount({ width: 1000, open: true, resizeKey: KEY });
    await frame();
    // The table keeps its minimum, or at worst what the default panel already leaves it.
    expect(rect(scrollerOf()).width).toBeGreaterThanOrEqual(Math.min(TABLE_MIN_WIDTH, defaultTable) - 1);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(1000);
    screen.unmount();
  });
});

describe('TableShell (visual)', () => {
  for (const width of WIDTHS) {
    it(`${width}: own bounded scroller on both axes; header above the first row`, async () => {
      const screen = await mount({ width, open: true });
      await frame();
      const scroller = scrollerOf();
      // Bounded: it scrolls inside itself in both directions.
      expect(scroller.scrollHeight).toBeGreaterThan(scroller.clientHeight);
      expect(scroller.scrollWidth).toBeGreaterThan(scroller.clientWidth);
      expect(rect(scroller).height).toBeLessThanOrEqual(768);
      expect(getComputedStyle(scroller).overflowX).toBe('auto');
      expect(getComputedStyle(scroller).overflowY).toBe('auto');

      // The first body row starts at or below the BOTTOM of the header
      // (both header rows), i.e. nothing is hidden under it.
      const headRows = [...scroller.querySelectorAll('thead tr')].map(rect);
      const headerBottom = Math.max(...headRows.map((r) => r.bottom));
      const firstRow = rect(scroller.querySelector('tbody tr'));
      expect(firstRow.top).toBeGreaterThanOrEqual(headerBottom - 0.5);
      screen.unmount();
    });

    it(`${width}: header stays pinned and the first column stays fixed while scrolling both axes`, async () => {
      const screen = await mount({ width, open: true });
      await frame();
      const scroller = scrollerOf();
      const box = rect(scroller);
      const headerCell = scroller.querySelector('thead tr:last-child th');
      const firstCell = scroller.querySelector('tbody tr td');
      const secondCell = scroller.querySelector('tbody tr td:nth-child(2)');
      const secondLeftBefore = rect(secondCell).left;

      scroller.scrollTop = 400;
      scroller.scrollLeft = 300;
      await frame();

      // Header: still flush with the scroller's top edge (border = 1px).
      // (measured on the <th>: a sticky cell moves, its <tr> does not)
      const groupRow = rect(scroller.querySelector('thead tr:first-child th'));
      expect(Math.abs(groupRow.top - box.top)).toBeLessThanOrEqual(2);
      // Leaf header sits directly under the group row, no gap and no overlap.
      expect(Math.abs(rect(headerCell).top - groupRow.bottom)).toBeLessThanOrEqual(1);
      // The pinned header cell did not move horizontally either.
      expect(Math.abs(rect(headerCell).left - box.left)).toBeLessThanOrEqual(2);

      // First column: same x as before scrolling, i.e. at the scroller's left edge...
      const pinned = scroller.querySelector('tbody td[data-pinned]');
      expect(pinned).toBe(firstCell);
      // (the first row scrolled away vertically, so probe a visible pinned cell)
      const visiblePinned = [...scroller.querySelectorAll('tbody td[data-pinned]')].find(
        (td) => rect(td).top >= rect(headerCell).bottom - 0.5 && rect(td).bottom <= box.bottom,
      );
      expect(visiblePinned).toBeTruthy();
      expect(Math.abs(rect(visiblePinned).left - box.left)).toBeLessThanOrEqual(2);
      // ...while the next column really scrolled away.
      expect(rect(secondCell).left).toBeLessThan(secondLeftBefore - 100);

      // The cell under the header's bottom edge is a body cell, never the
      // header painting over a row (elementFromPoint honours z-index).
      const below = document.elementFromPoint(box.left + box.width / 2, rect(headerCell).bottom + 3);
      expect(below.closest('tbody')).not.toBeNull();
      screen.unmount();
    });
  }

  it('#1419 repro (S62.2): scrolling the PAGE leaves a pinned header on its first row', async () => {
    for (const width of [1366, 1279, 1000]) {
      // Single header row: the exact shape Ventas ML has (one sticky <th>).
      const screen = await mount({ width, open: true, grouped: false });
      await frame();
      const scroller = scrollerOf();
      window.scrollTo(0, 150);
      scroller.scrollLeft = 200;
      await frame();
      const headerBottom = Math.max(...[...scroller.querySelectorAll('thead tr')].map((r) => rect(r).bottom));
      const firstRow = rect(scroller.querySelector('tbody tr'));
      // At scrollTop 0 the first row hugs the header bottom; page scroll
      // must not have pushed the header (or its offset) over it.
      expect(firstRow.top).toBeGreaterThanOrEqual(headerBottom - 0.5);
      expect(firstRow.top - headerBottom).toBeLessThanOrEqual(2);
      // And once the scroller itself scrolls, the header is flush with ITS
      // top edge -- not offset by the TopBar height (the #1419 failure).
      scroller.scrollTop = 300;
      await frame();
      const th = rect(scroller.querySelector('thead th'));
      expect(Math.abs(th.top - rect(scroller).top)).toBeLessThanOrEqual(2);
      screen.unmount();
    }
  });

  for (const theme of ['light', 'dark']) {
    it(`1366 ${theme}: pinned cells are opaque, so scrolled cells never show through`, async () => {
      const screen = await mount({ width: 1366, theme, open: true });
      await frame();
      const scroller = scrollerOf();
      for (const el of [
        scroller.querySelector('thead th[data-pinned]'),
        scroller.querySelector('tbody td[data-pinned]'),
      ]) {
        const { backgroundColor } = getComputedStyle(el);
        expect(backgroundColor).not.toBe('rgba(0, 0, 0, 0)');
        expect(backgroundColor).not.toMatch(/rgba\(.*,\s*0(\.\d+)?\)$/);
      }
      screen.unmount();
    });
  }

  it('1366: tree rows indent the pinned cell by --indent steps', async () => {
    const screen = await mount({ width: 1366, tree: true });
    await frame();
    const cells = [...scrollerOf().querySelectorAll('tbody td[data-pinned]')].slice(0, 3);
    const pads = cells.map((td) => Number.parseFloat(getComputedStyle(td).paddingLeft));
    const step = tokenPx('--table-shell-indent');
    expect(pads[1] - pads[0]).toBeCloseTo(step, 0);
    expect(pads[2] - pads[0]).toBeCloseTo(step * 2, 0);
    screen.unmount();
  });

  it('1366: without groups there is a single header row pinned at the top', async () => {
    const screen = await mount({ width: 1366, grouped: false });
    await frame();
    const scroller = scrollerOf();
    expect(scroller.querySelectorAll('thead tr')).toHaveLength(1);
    scroller.scrollTop = 300;
    await frame();
    expect(Math.abs(rect(scroller.querySelector('thead th')).top - rect(scroller).top)).toBeLessThanOrEqual(2);
    screen.unmount();
  });
});

// Owner 2026-12-10: "si quiero achicar la última columna no me deja por que la tabla está clavada al borde".
describe('TableShell width = sum of its columns (visual)', () => {
  const NARROW = [
    { key: 'a', header: 'A', width: 200, resizable: true, render: (r) => r.title },
    { key: 'b', header: 'B', width: 150, resizable: true, render: (r) => r.id },
    { key: 'c', header: 'C', width: 180, minWidth: 60, resizable: true, render: (r) => r.id },
  ];
  const Resizable = ({ columns }) => {
    const [widths, setWidths] = useState({});
    return (
      <div style={{ width: 1200 }}>
        <TableShell
          columns={columns}
          rows={ROWS.slice(0, 5)}
          getRowKey={(r) => r.id}
          ariaLabel="Angosta"
          columnWidths={widths}
          onColumnResize={(key, width) => setWidths((previous) => ({ ...previous, [key]: width }))}
        />
      </div>
    );
  };

  for (const [name, columns] of [
    ['plain', NARROW],
    ['with a fill column', NARROW.map((column, i) => (i === 0 ? { ...column, fill: true } : column))],
  ]) {
    it(`${name}: never stretched to the container, and the last column narrows the table`, async () => {
      await page.viewport(1366, 700);
      const screen = await render(<Resizable columns={columns} />);
      await frame();
      const table = document.querySelector('table');
      expect(rect(table).width).toBeCloseTo(530, 0);
      expect(rect(table).width).toBeLessThan(rect(scrollerOf()).width - 100);
      const grip = document.querySelector('th[data-column="c"] [role="separator"]');
      grip.focus();
      for (let i = 0; i < 5; i += 1) await userEvent.keyboard('{ArrowLeft}');
      await frame();
      expect(rect(document.querySelector('th[data-column="c"]')).width).toBeCloseTo(130, 0);
      expect(rect(table).width).toBeCloseTo(480, 0);
      screen.unmount();
    });
  }

  // The last column at its minimum ends where the table ends: its label is cut with "…" inside the cell instead of
  // running into the empty room on the right (as "WEB TARJETA" did in Tienda).
  it('a header label stays inside its narrowed column, the last one too', async () => {
    await page.viewport(1366, 700);
    const columns = NARROW.map((column) => (column.key === 'c' ? { ...column, header: 'Encabezado largo de la última' } : column));
    const screen = await render(<Resizable columns={columns} />);
    await frame();
    const grip = document.querySelector('th[data-column="c"] [role="separator"]');
    grip.focus();
    for (let i = 0; i < 12; i += 1) await userEvent.keyboard('{ArrowLeft}');
    await frame();
    const head = document.querySelector('th[data-column="c"]');
    expect(rect(head).width).toBeCloseTo(60, 0);
    const range = document.createRange();
    range.selectNodeContents(head.querySelector('button') ?? head);
    const visibleRight = Math.min(range.getBoundingClientRect().right, ...[...head.querySelectorAll('*'), head]
      .filter((el) => getComputedStyle(el).overflow !== 'visible')
      .map((el) => rect(el).right));
    expect(visibleRight).toBeLessThanOrEqual(rect(head).right + 1);
    screen.unmount();
  });

  // #2532 verifier: a narrowed sortable header shows "…" on its label and keeps its sort arrow whole, inside the cell.
  it('a narrowed sortable header ellipsizes its label and keeps its sort arrow visible', async () => {
    await page.viewport(1366, 700);
    const columns = NARROW.map((column) =>
      column.key === 'c' ? { ...column, header: 'Encabezado largo ordenable', sortable: true } : column,
    );
    const Sorted = () => {
      const [widths, setWidths] = useState({ c: 60 });
      return (
        <div style={{ width: 1200 }}>
          <TableShell
            columns={columns}
            rows={ROWS.slice(0, 5)}
            getRowKey={(r) => r.id}
            ariaLabel="Ordenada"
            sort={{ key: 'c', dir: 'asc' }}
            columnWidths={widths}
            onColumnResize={(key, width) => setWidths((previous) => ({ ...previous, [key]: width }))}
          />
        </div>
      );
    };
    const screen = await render(<Sorted />);
    await frame();
    const head = document.querySelector('th[data-column="c"]');
    expect(rect(head).width).toBeCloseTo(60, 0);
    const button = head.querySelector('button');
    const label = button.firstElementChild;
    expect(label.textContent).toBe('Encabezado largo ordenable');
    expect(getComputedStyle(label).textOverflow).toBe('ellipsis');
    expect(label.scrollWidth).toBeGreaterThan(label.clientWidth);
    const arrow = rect(head.querySelector('[data-testid="sort-arrow-asc"]'));
    expect(arrow.width).toBeGreaterThan(0);
    expect(arrow.left).toBeGreaterThanOrEqual(rect(head).left - 0.5);
    expect(arrow.right).toBeLessThanOrEqual(rect(head).right + 0.5);
    expect(arrow.right).toBeLessThanOrEqual(rect(button).right + 0.5);
    screen.unmount();
  });

  // A table the user cannot resize (Ventas por fuera) never cuts a header: its cells keep main's `overflow: visible`
  // and a long label is drawn whole, exactly as before #2532.
  it('a table the user cannot resize never cuts a header', async () => {
    await page.viewport(1366, 700);
    const columns = [
      { key: 'a', header: 'A', width: 200, render: (r) => r.title },
      { key: 'c', header: 'Encabezado larguísimo que no entra', width: 60, sortable: true, render: (r) => r.id },
    ];
    const screen = await render(
      <div style={{ width: 1200 }}>
        <TableShell columns={columns} rows={ROWS.slice(0, 5)} getRowKey={(r) => r.id} ariaLabel="Fija" sort={{ key: 'c', dir: 'asc' }} />
      </div>,
    );
    await frame();
    const head = document.querySelector('th[data-column="c"]');
    const button = head.querySelector('button');
    expect(getComputedStyle(head).overflow).toBe('visible');
    expect(getComputedStyle(head).textOverflow).toBe('clip');
    expect(getComputedStyle(button).overflow).toBe('visible');
    expect(getComputedStyle(button.firstElementChild).overflow).toBe('visible');
    const label = button.firstElementChild;
    expect(label.scrollWidth).toBeLessThanOrEqual(label.clientWidth + 1);
    expect(head.hasAttribute('title')).toBe(false);
    screen.unmount();
  });
});
