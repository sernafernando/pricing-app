/**
 * The board is as wide as its columns (#2528): a column narrowed to its minimum cuts its header label with "…".
 * A cut label must still be readable in full: every header (leaf and group) carries its whole text as a tooltip,
 * the column's explanation after it when it has one, and a sortable label sits in its own span so the "…" cuts the
 * label, never the sort arrow.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import BoardTable from './BoardTable';
import { buildBoardColumns, COSTO_SI_HINT } from './metricasMlColumns';
import { TP_MARKUP_HINT } from '../../utils/metricasMlTp';

const row = {
  key: '11', product_item_id: 11, title: 'Router AX55', sku: 'SKU-11', marca: 'TP-Link', publications_count: 1,
  units: 1, units_24h: 0, units_3d: 0, units_7d: 0, units_15d: 0, units_30d: 1, gross: 200, total_gauss: 30,
  markup_pct: 30, series_units_90d: [], series_markup_90d: [], alerts: [], costo_si: null,
};

function renderBoard(columnOptions = {}) {
  render(
    <BoardTable
      rows={[row]}
      columns={buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', ...columnOptions })}
      groupBy="product"
      canSeeMargin
      expanded={new Set()}
      subRows={{}}
      onToggleExpand={() => {}}
      sort="gross"
      sortDesc
      onSort={() => {}}
      now={new Date('2026-09-30T18:00:00Z')}
    />,
  );
}

const leafHeads = () => [...document.querySelectorAll('thead tr:last-child th')];
const groupHeads = () => [...document.querySelectorAll('thead tr:first-child th')];

describe('BoardTable: a cut header says its whole text in a tooltip', () => {
  it('every leaf header without an explanation carries its plain header text as its title', () => {
    renderBoard();
    // A column with its own explanation (`title`) says "Header — explanation" instead: the next case.
    const explained = new Set(
      buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product' }).filter((c) => c.title).map((c) => c.header),
    );
    const plain = leafHeads().filter((th) => !explained.has(th.textContent));
    expect(plain.length).toBeGreaterThan(5);
    for (const th of plain) expect(th).toHaveAttribute('title', th.textContent);
    expect(screen.getByRole('columnheader', { name: 'Markup c/ SO' })).toHaveAttribute('title', 'Markup c/ SO');
  });

  it('a header with an explanation says "Header — explanation"', () => {
    renderBoard({ tpOn: true });
    expect(screen.getByRole('columnheader', { name: 'Costo SI unit.' })).toHaveAttribute('title', `Costo SI unit. — ${COSTO_SI_HINT}`);
    expect(screen.getByRole('columnheader', { name: 'Markup act.' })).toHaveAttribute('title', `Markup act. — ${TP_MARKUP_HINT}`);
    const cobertura = screen.getByRole('columnheader', { name: 'Cobertura 30D a hoy' });
    expect(cobertura.getAttribute('title')).toMatch(/^Cobertura 30D a hoy — \S/);
  });

  it('every group header with a label carries it as its title, inside its own label span', () => {
    renderBoard();
    const labelled = groupHeads().filter((th) => th.textContent);
    expect(labelled.map((th) => th.getAttribute('title'))).toEqual(['Producto', 'Ventas (unidades)', 'Markup', 'Resultado financiero', 'Rotación', 'Sell out']);
    for (const th of labelled) expect(th.querySelector('span')).toHaveTextContent(th.getAttribute('title'));
  });

  it("a sortable header's label sits in its own span inside the button, the sort arrow after it", () => {
    renderBoard();
    const button = screen.getByRole('columnheader', { name: /^Facturado mes/ }).querySelector('button');
    const label = button.firstElementChild;
    expect(label.tagName).toBe('SPAN');
    expect(label).toHaveTextContent('Facturado mes');
    expect(label.nextElementSibling.tagName.toLowerCase()).toBe('svg');
    // The button's name is still just the header.
    expect(screen.getByRole('button', { name: 'Facturado mes' })).toBe(button);
  });
});
