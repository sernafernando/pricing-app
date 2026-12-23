import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const permisos = { verCostos: false };
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo === 'productos.ver_costos' && permisos.verCostos }),
}));

const productos = [];
vi.mock('../services/api', () => ({
  default: { get: vi.fn(async () => ({ data: { productos, total: productos.length } })) },
}));

import PreciosListas from './PreciosListas';

// The ERP list cost is not costo SI: the endpoint blanks it without `productos.ver_costos` (as Tienda, #2519). The
// cell shows it hidden (***), and "—" when the user may see costs but the ERP has none; never "$undefined".
const fila = (costo) => ({
  item_id: 1, codigo: 'PLCP-1', descripcion: 'Producto', marca: 'MARCA', stock: 3,
  costo, moneda_costo: 'USD', precios_listas: {},
});

describe('Precios por Lista: Costo column', () => {
  beforeEach(() => { productos.length = 0; permisos.verCostos = false; });

  it('shows *** without productos.ver_costos', async () => {
    productos.push(fila(null));
    render(<PreciosListas />);
    expect(await screen.findByText('***')).toBeInTheDocument();
    expect(screen.queryByText(/undefined/)).not.toBeInTheDocument();
  });

  it('shows the cost with productos.ver_costos, and "—" when the ERP has none', async () => {
    permisos.verCostos = true;
    productos.push(fila(123.45), { ...fila(null), item_id: 2, codigo: 'PLCP-2' });
    render(<PreciosListas />);
    expect(await screen.findByText(/USD \$123\.45/)).toBeInTheDocument();
    expect(screen.getByText('—')).toBeInTheDocument();
    expect(screen.queryByText('***')).not.toBeInTheDocument();
  });
});
