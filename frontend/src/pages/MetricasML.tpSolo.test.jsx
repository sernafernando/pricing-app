/**
 * Métricas ML for a `tplink.solo` user (metricas-ml-tplink-mode P6b): the board the backend locks to the TP
 * store group (P5b), with TP costs always on, no Total Gauss anywhere, Markup TP, and only the groupings the
 * backend takes (Producto, Publicación, Agrupado by tienda).
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE, GROUP_BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';
import { withTpSolo } from '../components/metricasMl/tpFixtures';

const mockPermisos = vi.hoisted(() => ({ current: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: mockPermisos.current,
    tienePermiso: (code) => mockPermisos.current.includes(code),
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../utils/ventasMlExport', async (importOriginal) => ({
  ...(await importOriginal()),
  exportMetricasCsv: vi.fn().mockResolvedValue(undefined),
}));
const { exportMetricasCsv } = await import('../utils/ventasMlExport');

let boardFailure;

beforeEach(() => {
  seedTiendasOficiales();
  // With the profit view too: TP mode, not a missing permission, is what hides the toggle.
  mockPermisos.current = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'tplink.solo'];
  boardFailure = null;
  exportMetricasCsv.mockClear();
  api.get.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') {
      if (boardFailure) return Promise.reject({ response: { status: boardFailure, data: { detail: 'x' } } });
      const group = config?.params?.group_by === 'group';
      return Promise.resolve({ data: withTpSolo(group ? GROUP_BOARD_RESPONSE : undefined) });
    }
    return Promise.resolve({ data: { rows: [], total: 0 } });
  });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const boardCalls = () => api.get.mock.calls.filter(([url]) => url === '/ml-metricas/board');
const lastBoardParams = () => boardCalls().at(-1)[1].params;

describe('MetricasML for a tplink.solo user', () => {
  it('always asks for TP costs, with no toggle to turn them off', async () => {
    await renderWithRouter(<MetricasML />);
    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(lastBoardParams().costos_tp).toBe(true);
    expect(lastBoardParams()).not.toHaveProperty('pms');
    expect(screen.queryByRole('switch', { name: 'Costos TP' })).not.toBeInTheDocument();
  });

  it('shows Total and Markup (no TP wording), and Total Gauss nowhere: card, column or column picker', async () => {
    await renderWithRouter(<MetricasML />);
    expect(await screen.findByRole('columnheader', { name: 'Total' })).toBeInTheDocument();
    expect(screen.getAllByRole('columnheader', { name: 'Markup' }).length).toBeGreaterThan(0);
    // The KPI card's own label (the column header's label is a span too).
    expect(within(screen.getByRole('region', { name: 'Indicadores del período' })).getByText('Markup', { selector: 'span' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    const picker = within(screen.getByRole('group', { name: 'Elegir columnas visibles' }));
    expect(picker.getByText('Total')).toBeInTheDocument();
    expect(picker.queryByText(/TP/)).not.toBeInTheDocument();
    expect(picker.queryByText(/Total Gauss/)).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /Total Gauss/ })).not.toBeInTheDocument();
    const kpis = within(screen.getByRole('region', { name: 'Indicadores del período' }));
    expect(kpis.queryByText(/Total Gauss/)).not.toBeInTheDocument();
  });

  it('has no PM filter button, and keeps the other product filters', async () => {
    await renderWithRouter(<MetricasML />);
    expect(await screen.findByRole('button', { name: 'Categoría' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'PM' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Marca' })).not.toBeInTheDocument();
  });

  it('describes the ads positions in terms of Total, without TP', async () => {
    await renderWithRouter(<MetricasML />);
    expect(await screen.findByText('No se resta publicidad de Total ni del markup.')).toBeInTheDocument();
    expect(screen.queryByText(/Total Gauss/)).not.toBeInTheDocument();
  });

  it('sorts by Total from its column header', async () => {
    await renderWithRouter(<MetricasML />);
    await userEvent.click(await screen.findByRole('button', { name: 'Total' }));
    await waitFor(() => expect(lastBoardParams().sort).toBe('total_tp'));
    expect(screen.getByRole('columnheader', { name: /Total/ })).toHaveAttribute('aria-sort', 'descending');
  });

  it('reads an unknown Total TP as an incomplete dash, with the warning count', async () => {
    await renderWithRouter(<MetricasML />);
    const cells = await screen.findAllByTestId('total-tp-cell');
    expect(within(cells[2]).getByText('—')).toBeInTheDocument();
    expect(within(cells[2]).getByText('incompleto')).toBeInTheDocument();
    expect(within(cells[1]).getByTitle('2 ventas sin costo: el Total está incompleto')).toBeInTheDocument();
  });

  it('shows no TP wording on the KPI strip, the board or the ads hint, and no TP-only hint line', async () => {
    await renderWithRouter(<MetricasML />);
    await screen.findAllByTestId('total-tp-cell');
    const kpis = screen.getByRole('region', { name: 'Indicadores del período' });
    expect(kpis.textContent).not.toMatch(/TP/);
    expect(screen.queryByText(/Usa el costo/)).not.toBeInTheDocument();
    for (const header of screen.getAllByRole('columnheader')) expect(header.textContent).not.toMatch(/TP/);
    for (const cell of screen.getAllByTestId('total-tp-cell')) {
      for (const el of cell.querySelectorAll('[title]')) expect(el.getAttribute('title')).not.toMatch(/TP/);
    }
    expect(screen.getByText(/No se resta publicidad/).textContent).not.toMatch(/TP/);
    expect(screen.getAllByText(/sin costo/).length).toBeGreaterThan(0);
  });

  it('offers no store filter at all: no "Todas" and no store chip', async () => {
    await renderWithRouter(<MetricasML />);
    await screen.findAllByTestId('total-tp-cell');
    expect(screen.queryByRole('group', { name: 'Filtrar por tienda oficial' })).not.toBeInTheDocument();
    expect(screen.queryByText('Tienda:')).not.toBeInTheDocument();
  });

  it('groups "Agrupado" only by tienda', async () => {
    await renderWithRouter(<MetricasML />);
    await userEvent.click(within(await screen.findByRole('group', { name: 'Agrupar por' })).getByRole('button', { name: 'Agrupado' }));
    await waitFor(() => expect(lastBoardParams().group_by).toBe('group'));
    expect(lastBoardParams().dimension).toBe('tienda');
    const dimensions = within(screen.getByRole('group', { name: 'Dimensión' })).getAllByRole('button');
    expect(dimensions.map((button) => button.textContent)).toEqual(['Tienda']);
    const groups = within(screen.getByRole('group', { name: 'Agrupar por' })).getAllByRole('button');
    expect(groups.map((button) => button.textContent)).toEqual(['Producto', 'Publicación', 'Agrupado']);
  });

  it('exports the CSV with TP costs and without PMs', async () => {
    await renderWithRouter(<MetricasML />);
    await userEvent.click(await screen.findByRole('button', { name: /Exportar CSV/ }));
    await waitFor(() => expect(exportMetricasCsv).toHaveBeenCalled());
    const params = exportMetricasCsv.mock.calls[0][0];
    expect(params.costos_tp).toBe(true);
    expect(params).not.toHaveProperty('pms');
    expect(params.sort).not.toBe('total_gauss');
  });

  it('a 503 is a board error, never the "Costos TP" toggle note', async () => {
    boardFailure = 503;
    await renderWithRouter(<MetricasML />);
    expect(await screen.findByText('Error al cargar las métricas.')).toBeInTheDocument();
    expect(screen.queryByText(/Se desactivó "Costos TP"/)).not.toBeInTheDocument();
    expect(boardCalls().every(([, config]) => config.params.costos_tp === true)).toBe(true);
  });
});

describe('MetricasML for a tplink.solo user without ml_metricas.ver_ganancia', () => {
  // The backend gives a TP-only user its TP figures and the ads toggle without the profit permission (`_viewer`).
  beforeEach(() => {
    mockPermisos.current = ['ml_metricas.ver', 'tplink.solo'];
  });

  it('shows the Total card and column, the Markup value and the margin columns', async () => {
    await renderWithRouter(<MetricasML />);
    expect(await screen.findByRole('columnheader', { name: 'Total' })).toBeInTheDocument();
    for (const name of ['Markup', 'vs anterior', 'Tendencia 90D', 'Mín / Máx 90D']) {
      expect(screen.getAllByRole('columnheader', { name }).length).toBeGreaterThan(0);
    }
    const kpis = within(screen.getByRole('region', { name: 'Indicadores del período' }));
    expect(kpis.getByText('Total')).toBeInTheDocument();
    expect(kpis.getByText('Markup')).toBeInTheDocument();
    expect(screen.queryByText('Sin permiso para ver ganancia')).not.toBeInTheDocument();
  });

  it('offers the ads toggle and asks for the chosen position', async () => {
    await renderWithRouter(<MetricasML />);
    await userEvent.click(await screen.findByRole('button', { name: 'Restar Ads de publicaciones' }));
    await waitFor(() => expect(lastBoardParams().publicidad).toBe('mla'));
  });
});

describe('MetricasML for a tplink.solo user opening a link with store and brand filters', () => {
  // The store and Marca filters are hidden for him: a link's stores= / marcas= must not narrow the board unseen.
  it('drops them from the board request', async () => {
    mockPermisos.current = ['ml_metricas.ver', 'tplink.solo'];

    await renderWithRouter(<MetricasML />, { initialEntries: ['/metricas-ml?stores=57997&marcas=EPSON'] });

    await waitFor(() => expect(lastBoardParams()).not.toHaveProperty('stores'));
    expect(lastBoardParams()).not.toHaveProperty('marcas');
  });
});

describe('MetricasML for a tplink.solo user without any dashboard_tplink permission', () => {
  // Owner 21/12 (prod): "al sacarle dashboard tp no entra a métricas el usuario de tp". The board opens with one of
  // its own canal=ml permissions alone: the TP-Link dashboard's permissions play no part.
  it.each([['ml_metricas.ver'], ['ventas_ml.ver_dashboard']])('opens the board with %s and tplink.solo', async (vista) => {
    mockPermisos.current = [vista, 'tplink.solo'];

    await renderWithRouter(<MetricasML />);

    expect(await screen.findByRole('columnheader', { name: 'Total' })).toBeInTheDocument();
    expect(lastBoardParams()).toBeTruthy();
  });
});

describe('MetricasML sort once tplink.solo arrives', () => {
  // The permissions load after the first render: a Total Gauss sort picked before then must not reach a TP board.
  it('turns a Total Gauss sort into a Total TP sort on the board, the group nodes and the CSV', async () => {
    mockPermisos.current = ['ml_metricas.ver', 'ml_metricas.ver_ganancia'];
    api.get.mockImplementation((url, config) => {
      if (url !== '/ml-metricas/board') return Promise.resolve({ data: { rows: [], total: 0 } });
      const group = config?.params?.group_by === 'group';
      const board = group ? GROUP_BOARD_RESPONSE : BOARD_RESPONSE;
      return Promise.resolve({ data: config.params.costos_tp ? withTpSolo(board) : board });
    });
    const { rerender } = await renderWithRouter(<MetricasML />);
    await userEvent.click(await screen.findByRole('button', { name: /Total Gauss/ }));
    await waitFor(() => expect(lastBoardParams().sort).toBe('total_gauss'));

    mockPermisos.current = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'tplink.solo'];
    rerender(
      <MemoryRouter>
        <MetricasML />
      </MemoryRouter>,
    );
    await waitFor(() => expect(lastBoardParams().costos_tp).toBe(true));
    expect(lastBoardParams().sort).toBe('total_tp');

    await userEvent.click(within(screen.getByRole('group', { name: 'Agrupar por' })).getByRole('button', { name: 'Agrupado' }));
    await waitFor(() => expect(lastBoardParams().group_by).toBe('group'));
    expect(lastBoardParams().sort).toBe('total_tp');
    await userEvent.click((await screen.findAllByRole('button', { name: /^Ver .+ de / }))[0]);
    const nodeCall = api.get.mock.calls.find(([url]) => url === '/ml-metricas/board/group-nodes');
    expect(nodeCall[1].params.sort).toBe('total_tp');

    await userEvent.click(screen.getByRole('button', { name: /Exportar CSV/ }));
    await waitFor(() => expect(exportMetricasCsv).toHaveBeenCalled());
    expect(exportMetricasCsv.mock.calls.at(-1)[0].sort).toBe('total_tp');
    const sorts = api.get.mock.calls.filter(([, config]) => config?.params?.costos_tp).map(([, config]) => config.params.sort);
    expect(sorts).not.toContain('total_gauss');
  });

  it('flips the direction on the first Total header click, instead of resetting the sort', async () => {
    mockPermisos.current = ['ml_metricas.ver', 'ml_metricas.ver_ganancia'];
    api.get.mockImplementation((url, config) => {
      if (url !== '/ml-metricas/board') return Promise.resolve({ data: { rows: [], total: 0 } });
      return Promise.resolve({ data: config.params.costos_tp ? withTpSolo(BOARD_RESPONSE) : BOARD_RESPONSE });
    });
    const { rerender } = await renderWithRouter(<MetricasML />);
    await userEvent.click(await screen.findByRole('button', { name: /Total Gauss/ }));
    await waitFor(() => expect(lastBoardParams().sort).toBe('total_gauss'));
    expect(lastBoardParams().sort_dir).toBe('desc');

    mockPermisos.current = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'tplink.solo'];
    rerender(
      <MemoryRouter>
        <MetricasML />
      </MemoryRouter>,
    );
    await waitFor(() => expect(lastBoardParams().costos_tp).toBe(true));
    expect(screen.getByRole('columnheader', { name: /Total/ })).toHaveAttribute('aria-sort', 'descending');

    await userEvent.click(screen.getByRole('button', { name: 'Total' }));
    await waitFor(() => expect(lastBoardParams().sort_dir).toBe('asc'));
    expect(lastBoardParams().sort).toBe('total_tp');
    expect(screen.getByRole('columnheader', { name: /Total/ })).toHaveAttribute('aria-sort', 'ascending');
  });
});

describe('MetricasML without tplink.solo', () => {
  it('still offers the Costos TP toggle and every dimension', async () => {
    mockPermisos.current = ['ml_metricas.ver', 'ml_metricas.ver_ganancia'];
    api.get.mockImplementation((url, config) =>
      Promise.resolve({ data: config?.params?.group_by === 'group' ? GROUP_BOARD_RESPONSE : BOARD_RESPONSE }),
    );
    await renderWithRouter(<MetricasML />);
    expect(await screen.findByRole('switch', { name: 'Costos TP' })).toBeInTheDocument();
    // The store filter stays for everyone else.
    expect(screen.getByRole('button', { name: 'Marca' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Filtrar por tienda oficial' })).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole('group', { name: 'Agrupar por' })).getByRole('button', { name: 'Agrupado' }));
    const dimensions = within(await screen.findByRole('group', { name: 'Dimensión' })).getAllByRole('button');
    expect(dimensions.map((button) => button.textContent)).toContain('PM');
    // The PM filter button, besides the PM dimension.
    expect(screen.getAllByRole('button', { name: 'PM' })).toHaveLength(2);
    expect(screen.getByText('No se resta publicidad de Total Gauss ni del markup.')).toBeInTheDocument();
  });
});
