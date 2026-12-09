/**
 * The order detail follows the server (#2496): for a list-cost sale and a user without `productos.ver_costos`, the
 * server nulls the list cost, the goods cost, the markup and the Total Gauss and flags them `costo_oculto`; the
 * panel shows those as "***" (never "$undefined", NaN, 0 or "unknown"). A costo SI item, or a costo SI sale, renders
 * exactly as for a permitted user.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import SaleDetailPanel from './SaleDetailPanel';
import api from '../../services/api';

const item = (itemId, costo, { oculto = false, fuente = 'costo_si_pub' } = {}) => ({
  item_id: itemId,
  title: `Producto ${itemId}`,
  quantity: 2,
  conocido: true,
  moneda: 'USD',
  costo_origen: costo,
  tipo_cambio: 1000,
  costo_unitario_ars: costo === null ? null : costo * 1000,
  fuente,
  costo_oculto: oculto,
});

const detail = (cadena) => ({
  order: { order_id: 3001, pack_id: null },
  items: [],
  shipment: null,
  breakdown: { monto_operacion: 1000, neto: 800, incompleto: false, incomplete_reasons: [], lines: [] },
  iva_decomposicion: { neto_sin_iva: 661.16, componentes: [], razones: [], reconcilia: true },
  total_gauss: cadena.total_gauss,
  cadena_total_gauss: { provisional: false, provisional_falta: null, ...cadena },
});

function mockDetail(data) {
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-ventas-ops/orders/3001' ? data : {} }));
}

beforeEach(() => {
  api.get.mockReset();
});

async function chain() {
  render(<SaleDetailPanel orderId={3001} onClose={vi.fn()} />);
  return screen.findByRole('region', { name: 'Total Gauss' });
}

describe('SaleDetailPanel and costo_oculto', () => {
  it('hides a list-cost sale: the list item, the goods cost, the Total Gauss and the markup as ***', async () => {
    mockDetail(
      detail({
        total_gauss: null,
        markup: null,
        lineas: [{ code: 'costo_mercaderia', monto: null }],
        costo_oculto: true,
        costo_mercaderia_items: [item('MLA1', null, { oculto: true, fuente: 'erp_sku' }), item('MLA2', 0.2)],
      }),
    );
    const region = await chain();
    // The list item, the goods-cost link, the Total Gauss and the markup.
    expect(screen.getAllByText('***')).toHaveLength(4);
    // MLA2 is costo SI: it stays.
    expect(region).toHaveTextContent('USD 0,20 × 1.000,00 = $ 200,00');
    expect(region).not.toHaveTextContent(/undefined|NaN|Costo desconocido|Sin costo de mercadería conocido/);
  });

  it('renders a costo SI sale exactly as for a permitted user', async () => {
    mockDetail(
      detail({
        total_gauss: 461.16,
        markup: 23.05,
        lineas: [{ code: 'costo_mercaderia', monto: 400 }],
        costo_oculto: false,
        costo_mercaderia_items: [item('MLA2', 0.2)],
      }),
    );
    const region = await chain();
    expect(screen.queryByText('***')).not.toBeInTheDocument();
    expect(region).toHaveTextContent('USD 0,20 × 1.000,00 = $ 200,00');
    expect(region).toHaveTextContent('461,16');
    expect(region).toHaveTextContent('23,05%');
  });
});
