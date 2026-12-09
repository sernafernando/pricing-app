import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const permisos = { verCostos: true };
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo === 'productos.ver_costos' && permisos.verCostos }),
}));

import { CostoListaCell, CostoSiListaCell } from './TiendaCells';

// Owner 09/12: "los vendedores deben ver el costo SI". The list cost is not costo SI: the endpoint blanks it without
// `productos.ver_costos`, and the cell shows it hidden (***), not as "no cost".
const fila = (costo) => ({
  costo,
  moneda_costo: 'ARS',
  costo_si: { costo: 50000, moneda: 'ARS', fuente: 'lista', costo_ars: 50000 },
});

describe('Tienda list cost cell', () => {
  beforeEach(() => { permisos.verCostos = true; });

  it('hides the list cost as *** without productos.ver_costos, and costo SI stays', () => {
    permisos.verCostos = false;
    render(<><CostoListaCell p={fila(null)} /><CostoSiListaCell p={fila(null)} /></>);
    expect(screen.getByText('***')).toBeInTheDocument();
    expect(screen.getByText(/50000\.00/)).toBeInTheDocument();
  });

  it('shows "-" for a product with no list cost when the user can see costs', () => {
    render(<CostoListaCell p={fila(null)} />);
    expect(screen.getByText('-')).toBeInTheDocument();
    expect(screen.queryByText('***')).not.toBeInTheDocument();
  });
});
