/**
 * buscar-en-tabla in Métricas ML: the find asks where the matches sit in the WHOLE board (same filters and sort), goes
 * to the page that holds one and marks its row -- it never filters the board.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE, BOARD_ROWS } from '../test/visual/metricasMlFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const row = (key) => ({ ...BOARD_ROWS[0], key: String(key), product_item_id: key, title: `Producto ${key}` });
const FOUND = { total: 2, matches: [{ index: 120, key: '777' }, { index: 3, key: String(BOARD_ROWS[3].key) }] };

beforeEach(() => {
  seedTiendasOficiales();
  api.get.mockReset();
  api.get.mockImplementation((url, { params } = {}) => {
    if (url === '/ml-metricas/board/find') return Promise.resolve({ data: FOUND });
    if (url === '/ml-metricas/board') {
      if (params.offset === 100) return Promise.resolve({ data: { ...BOARD_RESPONSE, offset: 100, rows: [row(776), row(777)] } });
      return Promise.resolve({ data: BOARD_RESPONSE });
    }
    if (url === '/usuarios/pms') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});
afterAll(resetTiendasOficiales);

const calls = (wanted) => api.get.mock.calls.filter(([url]) => url === wanted).map(([, { params }]) => params);

describe('Métricas ML: buscar en la tabla', () => {
  it('asks the whole board with its own filters and sort, goes to the match page and marks the row', async () => {
    const { container } = await renderWithRouter(<MetricasML />);
    await screen.findByText(BOARD_ROWS[0].title);

    await userEvent.click(screen.getByRole('button', { name: /buscar en la tabla/i }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' }), 'router{Enter}');

    await waitFor(() => expect(calls('/ml-metricas/board/find')).toHaveLength(1));
    const [board] = calls('/ml-metricas/board');
    const [find] = calls('/ml-metricas/board/find');
    const { limit, offset, stock_anywhere_count, ...boardQuery } = board;
    void limit, offset, stock_anywhere_count;
    expect(find).toEqual({ ...boardQuery, find: 'router' });

    expect(await screen.findByText('1 de 2')).toBeInTheDocument();
    await waitFor(() => expect(calls('/ml-metricas/board').at(-1)).toMatchObject({ offset: 100 }));
    await waitFor(() => expect(container.querySelector('[data-find-match]')).toHaveTextContent('Producto 777'));
    // It never filters: the board was asked without the find text.
    expect(calls('/ml-metricas/board').every((params) => !('find' in params))).toBe(true);
  });

  it('Shift+Enter goes to the previous match, back on the first page', async () => {
    const { container } = await renderWithRouter(<MetricasML />);
    await screen.findByText(BOARD_ROWS[0].title);
    await userEvent.click(screen.getByRole('button', { name: /buscar en la tabla/i }));
    const box = screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' });
    await userEvent.type(box, 'router{Enter}');
    await screen.findByText('1 de 2');

    await userEvent.type(box, '{Shift>}{Enter}{/Shift}');

    expect(screen.getByText('2 de 2')).toBeInTheDocument();
    await waitFor(() => expect(calls('/ml-metricas/board').at(-1)).toMatchObject({ offset: 0 }));
    await waitFor(() => expect(container.querySelector('[data-find-match]')).toHaveTextContent(BOARD_ROWS[3].title));
  });
});

describe('Métricas ML: Ctrl+F opens "Buscar en la tabla"', () => {
  const ctrlF = (target, extra = {}) => {
    let notCancelled;
    act(() => {
      notCancelled = fireEvent.keyDown(target, { key: 'f', code: 'KeyF', ctrlKey: true, ...extra });
    });
    return notCancelled;
  };
  const findBox = () => screen.queryByRole('searchbox', { name: 'Buscar en toda la tabla' });

  it('from the page or the table (Cmd+F too) it opens focused; Esc closes it', async () => {
    await renderWithRouter(<MetricasML />);
    const cell = await screen.findByText(BOARD_ROWS[0].title);

    expect(ctrlF(document.body)).toBe(false);
    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');
    expect(findBox()).not.toBeInTheDocument();

    ctrlF(cell);
    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');

    ctrlF(document.body, { ctrlKey: false, metaKey: true });
    expect(findBox()).toHaveFocus();
    expect(ctrlF(findBox())).toBe(true);
  });
});
