/**
 * metricas-auditoria S7 on the other Métricas screens (Tienda Nube, Ventas por Fuera anterior, TP-Link): each reads
 * and saves its own panel layout, and every block but the period (and, on Operaciones, the search) is a panel.
 * Invented data: the screens answer with empty sets.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../../services/api';
import DashboardTiendaNube from '../../pages/DashboardTiendaNube';
import DashboardVentasFuera from '../../pages/DashboardVentasFuera';
import DashboardTPLink from '../../pages/DashboardTPLink';
import topBarStyles from './MetricasTopBar.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: () => true,
    tieneAlgunPermiso: () => true,
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

const SCREENS = [
  ['Tienda Nube', DashboardTiendaNube, 'paneles_tienda_nube'],
  ['Ventas por Fuera (anterior)', DashboardVentasFuera, 'paneles_ventas_fuera'],
  ['TP-Link', DashboardTPLink, 'paneles_tplink'],
];

const panels = () => [...document.querySelectorAll('[data-panel]')].map((el) => el.dataset.panel);

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, 'get').mockImplementation((url) =>
    Promise.resolve({ data: url.startsWith('/ml-publications/layouts/') ? { columns: null } : [] }),
  );
  vi.spyOn(api, 'put').mockResolvedValue({ data: {} });
  vi.spyOn(api, 'post').mockResolvedValue({ data: {} });
});

describe.each(SCREENS)('%s panels', (_name, Screen, vista) => {
  it('reads its own layout and lets the user fold a panel', async () => {
    render(
      <MemoryRouter>
        <Screen />
      </MemoryRouter>,
    );
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(`/ml-publications/layouts/${vista}`));
    expect(screen.getByRole('button', { name: /Paneles/ })).toBeInTheDocument();
    await waitFor(() => expect(panels()).toContain('kpis'));
    await userEvent.click(screen.getByRole('button', { name: 'Ocultar Resumen' }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith(
        `/ml-publications/layouts/${vista}`,
        expect.objectContaining({ columns: expect.objectContaining({ plegados: ['kpis'] }) }),
      ),
    );
  });

  it('keeps the Operaciones search in the fixed top bar, highlighted', async () => {
    render(
      <MemoryRouter initialEntries={['/?tab=operaciones']}>
        <Screen />
      </MemoryRouter>,
    );
    const top = await screen.findByRole('region', { name: 'Período y búsqueda' });
    expect(top.closest('[data-panel]')).toBeNull();
    expect(top.querySelector('input')).toHaveClass(topBarStyles.searchInput);
  });
});
