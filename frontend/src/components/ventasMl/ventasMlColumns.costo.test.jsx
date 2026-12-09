/**
 * The listing's Total Gauss cell follows the server (#2496): a row the server flags `costo_oculto` (a list-cost sale,
 * user without `productos.ver_costos`) shows "***"; a costo SI row renders its Total Gauss, markup and cost as usual.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { COLUMNS } from './ventasMlColumns';

const totalGauss = COLUMNS.find((c) => c.id === 'total_gauss');

function renderCell(ctx) {
  render(<div data-testid="cell">{totalGauss.cell(ctx)}</div>);
  return screen.getByTestId('cell');
}

const order = (over) => ({ order_id: 1, currency_id: 'ARS', metrics_state: 'ok', ...over });

describe('Total Gauss cell and costo_oculto', () => {
  it('shows *** for a row the server hid, never a dash, an amount or the cost', () => {
    const hidden = order({ total_gauss: null, markup: null, costo_mercaderia: null, costo_oculto: true });
    const cell = renderCell({ kind: 'group', group: { ...hidden }, metricsState: 'ok', loneOrder: hidden, orders: [hidden] });
    expect(cell).toHaveTextContent('***');
    expect(cell).not.toHaveTextContent(/costo|—|\$/);
  });

  it('renders a costo SI row as usual: Total Gauss, markup and cost', () => {
    const visible = order({ total_gauss: 2132.23, markup: 106.61, costo_mercaderia: 2012.5, costo_oculto: false });
    const cell = renderCell({ kind: 'member', order: visible });
    expect(cell).toHaveTextContent('2.132,23');
    expect(cell).toHaveTextContent('costo $ 2.012,50');
    expect(cell).not.toHaveTextContent('***');
  });
});
