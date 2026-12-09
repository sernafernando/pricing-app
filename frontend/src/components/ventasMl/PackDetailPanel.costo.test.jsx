/**
 * The pack's markup without `productos.ver_costos` (#2496): `GET /packs/{id}` sends it null, and the panel shows
 * it hidden (***), never as an unknown "—" or a 0%. The Total Gauss stays.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const permisos = { verCostos: true };
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo === 'productos.ver_costos' && permisos.verCostos }),
}));

import PackDetailPanel from './PackDetailPanel';
import api from '../../services/api';

const pack = (markup) => ({
  pack_id: 555,
  monto_operacion: 1000,
  item_lines: [],
  item_lines_reconcilia: true,
  item_lines_razon: null,
  total_gauss: 300,
  costo_mercaderia: markup === null ? null : 150,
  markup,
  member_order_ids: [111],
});

function mockPack(data) {
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-ventas-ops/packs/555' ? data : {} }));
}

beforeEach(() => {
  api.get.mockReset();
  permisos.verCostos = true;
});

describe('PackDetailPanel, markup and productos.ver_costos', () => {
  it('hides the markup as *** without the permission, and the Total Gauss stays', async () => {
    permisos.verCostos = false;
    mockPack(pack(null));
    render(<PackDetailPanel packId={555} onClose={vi.fn()} onSelectOrder={vi.fn()} />);
    const section = await screen.findByRole('region', { name: 'Total Gauss del pack' });
    expect(section).toHaveTextContent('***');
    expect(section).toHaveTextContent('300,00');
  });

  it('shows the markup with the permission', async () => {
    mockPack(pack(100));
    render(<PackDetailPanel packId={555} onClose={vi.fn()} onSelectOrder={vi.fn()} />);
    const section = await screen.findByRole('region', { name: 'Total Gauss del pack' });
    expect(section).toHaveTextContent('100,00%');
    expect(section).not.toHaveTextContent('***');
  });
});
