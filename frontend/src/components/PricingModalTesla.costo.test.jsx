import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const permisos = { verCostos: false };
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo === 'productos.ver_costos' && permisos.verCostos }),
}));

vi.mock('../services/api', () => ({
  default: {
    get: vi.fn(async () => ({ data: { con_oferta: 0, total_publicaciones: 0, publicaciones: [] } })),
    post: vi.fn(),
  },
}));

import PricingModalTesla from './PricingModalTesla';

// The ERP list cost is not costo SI: the endpoints blank it without `productos.ver_costos` (#2519). The modal's
// subtitle shows it hidden (***) instead of "—", as the listings do; with the permission it is the cost, or "—".
const producto = (costo) => ({
  item_id: 7, descripcion: 'Router', marca: 'TP-LINK', categoria: 'Redes', stock: 12, costo, moneda_costo: 'USD',
});
const open = (costo) =>
  render(<PricingModalTesla isOpen producto={producto(costo)} onClose={() => {}} onSave={() => {}} />);

describe('PricingModalTesla: the list cost in the subtitle', () => {
  beforeEach(() => { permisos.verCostos = false; });

  it('shows *** without productos.ver_costos', async () => {
    open(null);
    expect(await screen.findByText('TP-LINK · Redes · Stock 12 · Costo USD ***')).toBeInTheDocument();
    expect(screen.queryByText(/undefined|NaN/)).not.toBeInTheDocument();
  });

  it('shows the cost with productos.ver_costos, and "—" when the ERP has none', async () => {
    permisos.verCostos = true;
    const { unmount } = open(95.5);
    expect(await screen.findByText('TP-LINK · Redes · Stock 12 · Costo USD 95,50')).toBeInTheDocument();
    unmount();
    open(null);
    expect(await screen.findByText('TP-LINK · Redes · Stock 12 · Costo USD —')).toBeInTheDocument();
  });
});
