/**
 * Owner 29/12 ("cada vez que elegís un filtro tarda largos segundos"): each seller ticked asked the board and the brand
 * ranking again, and nobody dropped the previous ones. Several ticks ask once when they stop, one tick asks at once,
 * and what is no longer wanted is aborted (the server then stops its queries).
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const BOARD = '/ml-metricas/board';
const RANKING = '/ml-metricas/board/ranking-marcas';
const calls = (url) => api.get.mock.calls.filter(([called]) => called === url).map(([, config]) => config);

beforeEach(() => {
  seedTiendasOficiales();
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === BOARD) return Promise.resolve({ data: BOARD_RESPONSE });
    if (url === RANKING) return Promise.resolve({ data: { rows: [] } });
    if (url === '/usuarios/pms') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const open = async () => {
  const view = await renderWithRouter(<MetricasML />, { initialEntries: ['/metricas-ml'] });
  await screen.findByText('Impresora Multifunción Epson EcoTank L3250 Color Negro');
  await waitFor(() => expect(calls(RANKING).length).toBeGreaterThan(0));
  api.get.mockClear();
  return view;
};
const tick = (name) => fireEvent.click(screen.getByRole('button', { name }));

describe('MetricasML: what a filter change asks', () => {
  it('one change asks the board and the ranking once, without waiting', async () => {
    await open();
    tick(/Pausada/);
    expect(calls(BOARD)).toHaveLength(1);
    await waitFor(() => expect(calls(RANKING)).toHaveLength(1));
    expect(calls(BOARD)[0].params.pub_status).toBe('paused');
  });

  it('several changes in a row ask for the first and the last one only, and abort what they replace', async () => {
    await open();
    tick(/Pausada/);
    const first = calls(BOARD)[0];
    tick(/Activa/);
    tick(/Cerrada/);
    expect(first.signal.aborted).toBe(true);

    await waitFor(() => expect(calls(BOARD)).toHaveLength(2));
    await waitFor(() => expect(calls(RANKING)).toHaveLength(2));

    expect(calls(BOARD)[1].params.pub_status.split(',').sort()).toEqual(['active', 'closed', 'paused']);
    expect(calls(RANKING)[1].params.pub_status).toBe(calls(BOARD)[1].params.pub_status);
    expect(calls(RANKING)[0].signal.aborted).toBe(true);
    expect(calls(BOARD)[1].signal.aborted).toBe(false);
  });

  it('leaving the page aborts the request in flight', async () => {
    const { unmount } = await open();
    tick(/Pausada/);
    unmount();
    expect(calls(BOARD).at(-1).signal.aborted).toBe(true);
  });
});
