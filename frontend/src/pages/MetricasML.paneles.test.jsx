/**
 * metricas-auditoria S7 on Métricas: the period and the search sit in a top bar that is never a panel (it cannot be
 * moved, folded nor removed, and its search stands out), every other block is a panel the user arranges, saved for
 * him under `paneles_metricas`.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import topBarStyles from '../components/metricasPaneles/MetricasTopBar.module.css';

// Without the stock audit: its panels have their own tests (MetricasML.auditoria.test.jsx).
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (code) => code !== 'ml_publicaciones.ver_auditoria_stock', cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const PRODUCTO = 'Impresora Multifunción Epson EcoTank L3250 Color Negro';
const LAYOUT = '/ml-publications/layouts/paneles_metricas';
const panels = () => [...document.querySelectorAll('[data-panel]')].map((el) => el.dataset.panel);

beforeEach(() => {
  api.get.mockReset();
  api.put.mockReset();
  api.put.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-metricas/board' ? BOARD_RESPONSE : {} }));
});

describe('MetricasML panels', () => {
  it('keeps the period and the search out of the panels, with the search highlighted', async () => {
    await renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    const top = screen.getByRole('region', { name: 'Período y búsqueda' });
    expect(top.closest('[data-panel]')).toBeNull();
    const search = within(top).getByPlaceholderText('Buscar título, MLA, SKU/EAN o producto');
    expect(search).toHaveClass(topBarStyles.searchInput);
    expect(within(top).queryByRole('button', { name: /Quitar|Ocultar|Subir|Bajar/ })).not.toBeInTheDocument();
    expect(panels()).toEqual(['filtros', 'kpis', 'ranking_marcas', 'ventas_dia', 'envios', 'tabla']);
  });

  it('opens with the order the user saved and the filters panel removed', async () => {
    api.get.mockImplementation((url) =>
      Promise.resolve({
        data:
          url === '/ml-metricas/board'
            ? BOARD_RESPONSE
            : url === LAYOUT
              ? { columns: { order: ['tabla', 'kpis', 'filtros'], visibility: { filtros: false } } }
              : {},
      }),
    );
    await renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    await waitFor(() => expect(panels()[0]).toBe('tabla'));
    expect(panels()).not.toContain('filtros');
    expect(screen.queryByRole('region', { name: 'Filtros' })).not.toBeInTheDocument();
    // The top bar stays.
    expect(screen.getByPlaceholderText('Buscar título, MLA, SKU/EAN o producto')).toBeInTheDocument();
  });

  it('folds the filters panel and saves it for the user', async () => {
    await renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    await userEvent.click(screen.getByRole('button', { name: 'Ocultar Filtros' }));
    expect(screen.queryByRole('region', { name: 'Filtros' })).not.toBeInTheDocument();
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(LAYOUT, expect.objectContaining({ columns: expect.objectContaining({ plegados: ['filtros'] }) })));
  });
});
