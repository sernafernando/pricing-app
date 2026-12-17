/**
 * TP-Link's top products tables: the money column is "Monto", not "Ventas" (owner, on the brand ranking: "tiene el
 * total de plata de las ventas no la cantidad de ventas"). Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import DashboardTPLink from './DashboardTPLink';

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const TOP = [{ codigo: 'TL-AX55', descripcion: 'Router AX55', total_ventas: 1500, total_ganancia: 300, markup_porcentaje: 25, cantidad_unidades: 3 }];

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url.startsWith('/ml-publications/layouts/')) return Promise.resolve({ data: { columns: null } });
    return Promise.resolve({ data: url.includes('/top-productos') ? TOP : [] });
  });
  vi.spyOn(api, 'put').mockResolvedValue({ data: {} });
});

describe('DashboardTPLink top products', () => {
  it('labels the money column Monto in both top tables, next to the units', async () => {
    render(
      <MemoryRouter>
        <DashboardTPLink />
      </MemoryRouter>,
    );
    const tablas = await screen.findAllByRole('table');
    const tops = tablas.filter((t) => within(t).queryByText('TL-AX55'));
    expect(tops).toHaveLength(2);
    for (const tabla of tops) {
      const headers = within(tabla).getAllByRole('columnheader').map((th) => th.textContent);
      expect(headers).toContain('Monto');
      expect(headers).toContain('Unids');
      expect(headers).not.toContain('Ventas');
    }
  });
});
