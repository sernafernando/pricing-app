/**
 * The sale's costs without `productos.ver_costos` (#2496): the endpoint sends the goods cost, each item's frozen
 * cost and the markup as null, and the panel shows them hidden (***), never as an unknown, "$undefined", NaN or 0.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const permisos = { verCostos: true };
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo === 'productos.ver_costos' && permisos.verCostos }),
}));

import SaleDetailPanel from './SaleDetailPanel';
import api from '../../services/api';

const item = (costo) => ({
  item_id: 'MLA1',
  title: 'Router',
  quantity: 2,
  conocido: true,
  moneda: 'USD',
  costo_origen: costo,
  tipo_cambio: 1000,
  costo_unitario_ars: costo === null ? null : costo * 1000,
  fuente: 'costo_si_pub',
});

const detail = ({ costo, markup }) => ({
  order: { order_id: 3001, pack_id: null },
  items: [],
  shipment: null,
  breakdown: { monto_operacion: 1000, neto: 800, incompleto: false, incomplete_reasons: [], lines: [] },
  iva_decomposicion: { neto_sin_iva: 661.16, componentes: [], razones: [], reconcilia: true },
  total_gauss: 461.16,
  cadena_total_gauss: {
    total_gauss: 461.16,
    lineas: [{ code: 'costo_mercaderia', monto: costo === null ? null : costo * 2000 }],
    markup: markup,
    provisional: false,
    provisional_falta: null,
    costo_mercaderia_items: [item(costo)],
  },
});

function mockDetail(data) {
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-ventas-ops/orders/3001' ? data : {} }));
}

beforeEach(() => {
  api.get.mockReset();
  permisos.verCostos = true;
});

describe('SaleDetailPanel, sale costs and productos.ver_costos', () => {
  it('hides the goods cost, each item cost and the markup as *** without the permission', async () => {
    permisos.verCostos = false;
    mockDetail(detail({ costo: null, markup: null }));

    render(<SaleDetailPanel orderId={3001} onClose={vi.fn()} />);

    const section = await screen.findByRole('region', { name: 'Total Gauss' });
    expect(screen.getAllByText('***')).toHaveLength(3);
    expect(section).toHaveTextContent('461,16');
    expect(section).not.toHaveTextContent(/undefined|NaN|USD/);
    expect(section).not.toHaveTextContent('Costo desconocido');
  });

  it('shows the costs and the markup with the permission', async () => {
    mockDetail(detail({ costo: 0.2, markup: 23.05 }));

    render(<SaleDetailPanel orderId={3001} onClose={vi.fn()} />);

    const section = await screen.findByRole('region', { name: 'Total Gauss' });
    expect(screen.queryByText('***')).not.toBeInTheDocument();
    expect(section).toHaveTextContent('USD 0,20 × 1.000,00 = $ 200,00');
    expect(section).toHaveTextContent('23,05%');
  });
});
