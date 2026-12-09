/**
 * The pack panel follows the server (#2496): a pack flagged `costo_oculto` (a list-cost member, user without
 * `productos.ver_costos`) shows its Total Gauss and markup as "***"; a costo SI pack renders as usual.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import PackDetailPanel from './PackDetailPanel';
import api from '../../services/api';

const pack = (over) => ({
  pack_id: 555,
  monto_operacion: 1000,
  item_lines: [],
  item_lines_reconcilia: true,
  item_lines_razon: null,
  total_gauss: 300,
  costo_mercaderia: 150,
  markup: 100,
  member_order_ids: [111],
  costo_oculto: false,
  ...over,
});

function mockPack(data) {
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-ventas-ops/packs/555' ? data : {} }));
}

beforeEach(() => {
  api.get.mockReset();
});

async function section() {
  render(<PackDetailPanel packId={555} onClose={vi.fn()} onSelectOrder={vi.fn()} />);
  return screen.findByRole('region', { name: 'Total Gauss del pack' });
}

describe('PackDetailPanel and costo_oculto', () => {
  it('shows the Total Gauss and the markup as *** when the server hid them', async () => {
    mockPack(pack({ total_gauss: null, costo_mercaderia: null, markup: null, costo_oculto: true }));
    const region = await section();
    expect(region.textContent.match(/\*\*\*/g)).toHaveLength(2);
    expect(region).not.toHaveTextContent('—');
  });

  it('renders a costo SI pack as usual', async () => {
    mockPack(pack({}));
    const region = await section();
    expect(region).toHaveTextContent('300,00');
    expect(region).toHaveTextContent('100,00%');
    expect(region).not.toHaveTextContent('***');
  });
});
