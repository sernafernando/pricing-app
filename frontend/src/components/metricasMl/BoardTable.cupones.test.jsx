import { describe, it, expect, vi } from 'vitest';
import { render, fireEvent } from '@testing-library/react';
import BoardTable, { BOARD_SORT_KEYS } from './BoardTable';
import { buildBoardColumns } from './metricasMlColumns';
import { formatSignedMoney } from '../../utils/ventasMlTone';

// ml-coupon-campaigns S5b: `cupones` = the coupon campaigns' aportes added to Total Gauss (which already has the
// seller-funded coupon taken off) and the markup with them.
const CUPONES = { cupon_aportes: 10, total_gauss: 40, markup_pct: 40 };

const row = (cupones) => ({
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
  total_gauss: 30,
  markup_pct: 30,
  series_units_90d: [],
  series_markup_90d: [],
  alerts: [],
  cupones,
});

function renderRow(cupones, onSort = () => {}) {
  const columns = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product' });
  render(
    <BoardTable
      rows={[row(cupones)]}
      columns={columns}
      groupBy="product"
      canSeeMargin
      expanded={new Set()}
      subRows={{}}
      onToggleExpand={() => {}}
      sort="gross"
      sortDesc
      onSort={onSort}
      now={new Date('2026-09-30T18:00:00Z')}
    />,
  );
}

const cell = (id) => document.querySelector(`td[data-col-id="${id}"]`);

describe('BoardTable: total and markup c/ SO y cupones', () => {
  it('shows Total Gauss plus the aportes and the markup with them', () => {
    renderRow(CUPONES);

    expect(cell('total_gauss')).toHaveTextContent(formatSignedMoney(30));
    expect(cell('total_gauss_cupones')).toHaveTextContent(formatSignedMoney(40));
    expect(cell('markup_cupones')).toHaveTextContent('40,0%');
  });

  it('shows dashes without the figures, never a made-up zero', () => {
    renderRow(null);

    expect(cell('total_gauss_cupones')).toHaveTextContent('—');
    expect(cell('markup_cupones')).toHaveTextContent('—');
  });

  it('sorts by both columns', () => {
    const onSort = vi.fn();
    renderRow(CUPONES, onSort);

    expect(BOARD_SORT_KEYS.has('total_gauss_cupones')).toBe(true);
    expect(BOARD_SORT_KEYS.has('markup_cupones')).toBe(true);
    for (const label of ['Total c/ SO y cupones', 'Markup c/ SO y cupones']) {
      const header = [...document.querySelectorAll('th')].find((th) => th.textContent.includes(label));
      fireEvent.click(header.querySelector('button') ?? header);
    }
    expect(onSort.mock.calls.map((call) => call[0])).toEqual(['total_gauss_cupones', 'markup_cupones']);
  });
});
