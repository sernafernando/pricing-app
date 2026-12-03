/**
 * Tienda Nube operations: the manual cost needs `ventas.editar_costo` (owner L0212-gbp-14, audited by the backend).
 * Without it the cost cell is read-only; with it a click opens the input. Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import DashboardTiendaNube from './DashboardTiendaNube';
import api from '../services/api';

const { permisos } = vi.hoisted(() => ({ permisos: { actuales: new Set() } }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [...permisos.actuales],
    tienePermiso: (codigo) => permisos.actuales.has(codigo),
    tieneAlgunPermiso: (codigos) => codigos.some((c) => permisos.actuales.has(c)),
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

const OPERACION = {
  id_operacion: 1,
  metrica_id: 1,
  fecha: '2026-11-18T12:00:00',
  sucursal: 'Sucursal Ejemplo',
  cliente: 'Cliente Ejemplo SA',
  marca: 'MARCA EJEMPLO',
  categoria: 'Notebooks',
  subcategoria: 'Notebooks Gamer',
  codigo_item: 'NB-001',
  descripcion: 'NOTEBOOK EJEMPLO 15',
  cantidad: 1,
  precio_unitario_sin_iva: 1250000,
  iva_porcentaje: 21,
  precio_final_sin_iva: 1250000,
  monto_iva: 262500,
  precio_final_con_iva: 1512500,
  costo_unitario: 860000,
  costo_pesos_sin_iva: 860000,
  comision_tn_porcentaje: 1,
  comision_tn_pesos: 12500,
  monto_limpio: 1237500,
  ganancia: 377500,
  markup: null,
  vendedor: 'Vendedor Ejemplo',
  tipo_comprobante: 'Fc',
  numero_comprobante: 'A-0001-00012345',
};

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/ventas-tienda-nube') return Promise.resolve({ data: [OPERACION] });
    if (url === '/pricing-constants/actual') return Promise.resolve({ data: { comision_tienda_nube: 1 } });
    if (url === '/ventas-tienda-nube/top-productos' || url === '/ventas-tienda-nube/por-marca') {
      return Promise.resolve({ data: [] });
    }
    return Promise.resolve({ data: url.startsWith('/ventas-tienda-nube') ? {} : [] });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

async function abrirCosto(codigos) {
  permisos.actuales = new Set(codigos);
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={['/dashboard-tienda-nube?tab=operaciones&fecha_desde=2026-11-01&fecha_hasta=2026-11-20']}>
      <DashboardTiendaNube />
    </MemoryRouter>,
  );
  await screen.findByText('NOTEBOOK EJEMPLO 15');
  await user.click(screen.getByText((_, el) => el?.textContent?.replace(/\u00a0/g, ' ') === '$ 860.000' && el.children.length === 0));
}

describe('Tienda Nube operations: manual cost needs ventas.editar_costo', () => {
  it('without the permission the cost cell does not open an input', async () => {
    await abrirCosto(['ventas_tn.ver_dashboard', 'ventas_tn.ver_ganancia']);
    expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument();
  });

  it('with the permission a click on the cost opens its input', async () => {
    await abrirCosto(['ventas_tn.ver_dashboard', 'ventas_tn.ver_ganancia', 'ventas.editar_costo']);
    expect(await screen.findByRole('spinbutton')).toHaveValue(860000);
  });
});
