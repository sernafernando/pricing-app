/**
 * Owner 21/12: "No agregaron la columna de Costo tp como costo a la vista de métricas tp". A `tplink.solo` user's
 * board shows the TP cost (`rows[].costo_tp`, the cost its Total and Markup use) as a column named just "Costo",
 * with no "TP" wording; an unknown cost is a dash, never 0. Every other user keeps today's columns.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import BoardTable from './BoardTable';
import { buildBoardColumns } from './metricasMlColumns';

const row = (fields) => ({
  key: '11',
  product_item_id: 11,
  title: 'Router AX55',
  sku: 'SKU-11',
  marca: 'TP-Link',
  publications_count: 1,
  units: 1,
  units_24h: 0,
  units_3d: 0,
  units_7d: 0,
  units_15d: 0,
  units_30d: 1,
  gross: 200,
  markup_pct: 146.3,
  total_tp: 73.17,
  tp_incompletos: 0,
  series_units_90d: [],
  series_markup_90d: [],
  alerts: [],
  ...fields,
});

const soloColumns = () => buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', tpOn: true, tpSolo: true });

function renderSolo(rows) {
  render(
    <BoardTable
      rows={rows}
      columns={soloColumns()}
      groupBy="product"
      canSeeMargin
      tpSolo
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

const cells = (id) => [...document.querySelectorAll(`td[data-col-id="${id}"]`)];

describe('Métricas for a tplink.solo user: the TP cost as "Costo"', () => {
  it('has a Costo column right before Total, and no column says TP', () => {
    const order = soloColumns().map((col) => col.id);
    expect(order.indexOf('costo_tp')).toBe(order.indexOf('total_tp') - 1);
    expect(soloColumns().find((col) => col.id === 'costo_tp').header).toBe('Costo');
    expect(soloColumns().some((col) => /TP/.test(String(col.header)) || /TP/.test(String(col.title ?? '')))).toBe(false);
  });

  it('shows each row TP cost, and a dash when the row has none', () => {
    renderSolo([row({ costo_tp: 50 }), row({ key: '12', product_item_id: 12, total_tp: null, tp_incompletos: 1 })]);

    expect(screen.getByRole('columnheader', { name: 'Costo' })).toBeInTheDocument();
    expect(cells('costo_tp')[0]).toHaveTextContent('$ 50,00');
    expect(cells('costo_tp')[1]).toHaveTextContent('—');
    expect(cells('costo_tp')[1]).not.toHaveTextContent('0,00');
    expect(document.querySelector('thead').textContent).not.toMatch(/TP/);
  });

  it('is a numeric column, aligned like Total next to it', () => {
    renderSolo([row({ costo_tp: 50 })]);

    expect(cells('costo_tp')[0].className).toMatch(/numeric/);
  });

  it('is not a column for any other user, Costos TP on or off', () => {
    for (const options of [{}, { tpOn: true }, { canSeeMargin: false }]) {
      const ids = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', ...options }).map((c) => c.id);
      expect(ids).not.toContain('costo_tp');
    }
  });
});
