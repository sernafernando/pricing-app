/**
 * Métricas ML column layout and presets (owner L60/L61): the board's columns -- which are shown and how wide -- are
 * saved per user on the server (`/ml-publications/layouts/metricas`), and a preset keeps them with the board's
 * filters; a preset whose layout changed can be overwritten after a confirmation.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

// Without the stock audit: its panels have their own tests (MetricasML.auditoria.test.jsx).
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (code) => code !== 'ml_publicaciones.ver_auditoria_stock', cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const LAYOUT_URL = '/ml-publications/layouts/metricas';
const PRESETS_URL = '/ml-publications/presets';

let savedLayout;
let presets;

beforeEach(() => {
  seedTiendasOficiales();
  savedLayout = { columns: null, preset_activo_id: null };
  presets = [];
  api.get.mockReset();
  api.put.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') return Promise.resolve({ data: BOARD_RESPONSE });
    if (url === LAYOUT_URL) return Promise.resolve({ data: savedLayout });
    if (url === PRESETS_URL) return Promise.resolve({ data: config?.params?.vista === 'metricas' ? presets : [] });
    return Promise.resolve({ data: {} });
  });
  api.put.mockImplementation((url, body) => {
    if (url === LAYOUT_URL) savedLayout = body;
    const id = Number(url.split('/').at(-1));
    const preset = presets.find((item) => item.id === id);
    return Promise.resolve({ data: preset ? { ...preset, ...body } : body });
  });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const boardCalls = () => api.get.mock.calls.filter(([url]) => url === '/ml-metricas/board');
const layoutPuts = () => api.put.mock.calls.filter(([url]) => url === LAYOUT_URL);
const header = (name) => screen.getByRole('columnheader', { name });
const grip = (name) => screen.getByRole('separator', { name: `Ajustar ancho de ${name}` });
// jsdom lays nothing out: every header measures 100px, so a keyboard step lands on 90 / 110.
const headersMeasure100 = () =>
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ width: 100, height: 20, top: 0, left: 0, right: 100, bottom: 20 });

const preset = (fields) => ({
  id: 7,
  vista: 'metricas',
  nombre: 'Rotación',
  compartido: false,
  editable: true,
  payload: { columns: { visibility: {}, order: [] }, params: {} },
  updated_at: '2026-11-30T12:00:00Z',
  ...fields,
});

describe('MetricasML column layout (L60)', () => {
  it('a hidden column is saved for the user and stays hidden on the next visit', async () => {
    const { unmount } = await renderWithRouter(<MetricasML />);
    expect(await screen.findByRole('columnheader', { name: 'Ageing' })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    const picker = within(screen.getByRole('group', { name: 'Elegir columnas visibles' }));
    await userEvent.click(picker.getByRole('checkbox', { name: 'Ageing' }));

    expect(screen.queryByRole('columnheader', { name: 'Ageing' })).toBeNull();
    await waitFor(() => expect(layoutPuts().at(-1)?.[1].columns.visibility.ageing).toBe(false), { timeout: 2000 });

    unmount();
    await renderWithRouter(<MetricasML />);
    await screen.findByRole('columnheader', { name: 'Stock' });
    expect(screen.queryByRole('columnheader', { name: 'Ageing' })).toBeNull();
  });

  it('a saved width sizes its column; the keyboard resizes it and a double click gives it back its width', async () => {
    savedLayout = { columns: { visibility: {}, order: [], widths: { stock: 150 } }, preset_activo_id: null };
    headersMeasure100();
    await renderWithRouter(<MetricasML />);

    await screen.findByRole('columnheader', { name: 'Stock' });
    await waitFor(() => expect(header('Stock').style.width).toBe('150px'));
    expect(header('Ageing').style.width).toBe('');

    act(() => grip('Ageing').focus());
    fireEvent.keyDown(grip('Ageing'), { key: 'ArrowLeft' });
    expect(header('Ageing').style.width).toBe('90px');
    await waitFor(() => expect(layoutPuts().at(-1)?.[1].columns.widths).toEqual({ stock: 150, ageing: 90 }), { timeout: 2000 });

    fireEvent.doubleClick(grip('Stock'));
    expect(header('Stock').style.width).toBe('');
    await waitFor(() => expect(layoutPuts().at(-1)?.[1].columns.widths).toEqual({ ageing: 90 }), { timeout: 2000 });
    vi.restoreAllMocks();
  });

  it('the product column has a grip too, and a width never goes under its minimum', async () => {
    savedLayout = { columns: { visibility: {}, order: [], widths: { producto: 40 } }, preset_activo_id: null };
    headersMeasure100();
    await renderWithRouter(<MetricasML />);

    await screen.findByRole('columnheader', { name: 'Stock' });
    expect(grip('Detalle / SKU / Marca')).toBeInTheDocument();
    fireEvent.keyDown(grip('Detalle / SKU / Marca'), { key: 'ArrowLeft' });
    await waitFor(() => expect(layoutPuts().at(-1)?.[1].columns.widths.producto).toBe(200), { timeout: 2000 });
    vi.restoreAllMocks();
  });
});

describe('MetricasML presets (L60/L61)', () => {
  it('applying a preset shows its columns and widths and asks the board with its filters', async () => {
    presets = [
      preset({
        payload: {
          columns: { visibility: { ageing: false }, order: [], widths: { stock: 180 } },
          params: { agrupar: 'publication', solo_ventas: '0' },
        },
      }),
    ];
    await renderWithRouter(<MetricasML />);
    await screen.findByRole('columnheader', { name: 'Ageing' });

    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Aplicar Rotación' }));

    await waitFor(() => expect(boardCalls().at(-1)[1].params.group_by).toBe('publication'));
    expect(screen.queryByRole('columnheader', { name: 'Ageing' })).toBeNull();
    expect(header('Stock').style.width).toBe('180px');
    expect(screen.getByRole('button', { name: 'Preset: Rotación' })).toBeInTheDocument();
  });

  it('a preset keeps the coupon columns and sorts by Total c/ SO y cupones (ml-coupon-campaigns S5b)', async () => {
    presets = [
      preset({
        payload: {
          columns: { visibility: { total_gauss_cupones: true, markup_cupones: false }, order: [] },
          params: { orden: 'total_gauss_cupones', dir: 'asc' },
        },
      }),
    ];
    await renderWithRouter(<MetricasML />);
    // Offered in the picker, hidden until shown: the default table keeps its width.
    await screen.findByRole('columnheader', { name: /Total Gauss/ });
    expect(screen.queryByRole('columnheader', { name: /Total c\/ SO y cupones/ })).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Aplicar Rotación' }));

    await waitFor(() => expect(boardCalls().at(-1)[1].params.sort).toBe('total_gauss_cupones'));
    expect(boardCalls().at(-1)[1].params.sort_dir).toBe('asc');
    expect(screen.getByRole('columnheader', { name: /Total c\/ SO y cupones/ })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Markup c/ SO y cupones' })).toBeNull();
  });

  it('a preset saved before widths existed applies with every column at its own width', async () => {
    presets = [preset({ payload: { columns: { visibility: {}, order: [] }, params: {} } })];
    savedLayout = { columns: { visibility: {}, order: [], widths: { stock: 150 } }, preset_activo_id: null };
    await renderWithRouter(<MetricasML />);
    await waitFor(() => expect(header('Stock').style.width).toBe('150px'));

    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Aplicar Rotación' }));

    await waitFor(() => expect(header('Stock').style.width).toBe(''));
    expect(screen.getByRole('button', { name: 'Preset: Rotación' })).toBeInTheDocument();
  });

  it('a resized preset shows as modified and is overwritten, widths included, after the confirmation', async () => {
    presets = [preset({ payload: { columns: { visibility: {}, order: [] }, params: {} } })];
    savedLayout = { columns: { visibility: {}, order: [] }, preset_activo_id: 7 };
    headersMeasure100();
    await renderWithRouter(<MetricasML />);
    expect(await screen.findByRole('button', { name: 'Preset: Rotación' })).toBeInTheDocument();

    fireEvent.keyDown(grip('Stock'), { key: 'ArrowRight' });
    expect(await screen.findByRole('button', { name: 'Preset: Rotación (modificado)' })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Preset: Rotación (modificado)' }));
    await userEvent.click(screen.getByRole('button', { name: 'Guardar cambios en Rotación' }));
    expect(screen.getByText(/con las columnas, anchos y filtros que ves ahora\?/).textContent).toBe(
      '¿Sobrescribir Rotación con las columnas, anchos y filtros que ves ahora?',
    );
    expect(api.put.mock.calls.some(([url]) => url === `${PRESETS_URL}/7`)).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: 'Sobrescribir' }));

    await waitFor(() => expect(api.put.mock.calls.some(([url]) => url === `${PRESETS_URL}/7`)).toBe(true));
    const [, body] = api.put.mock.calls.find(([url]) => url === `${PRESETS_URL}/7`);
    expect(body.payload.columns.widths).toEqual({ stock: 110 });
    expect(body.payload.params).toEqual({});
    vi.restoreAllMocks();
  });

  it('saves a new preset with the board filters of the URL and nothing of another page', async () => {
    api.post.mockReset();
    api.post.mockImplementation((url, body) => Promise.resolve({ data: preset({ id: 9, ...body }) }));
    await renderWithRouter(<MetricasML />, { initialEntries: ['/?agrupar=publication&otro=1'] });
    await screen.findByRole('columnheader', { name: 'Stock' });

    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: /Guardar como nuevo/ }));
    await userEvent.type(screen.getByRole('textbox', { name: /Nombre/ }), 'Por publicación');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));

    await waitFor(() => expect(api.post).toHaveBeenCalled());
    const [url, body] = api.post.mock.calls[0];
    expect(url).toBe(PRESETS_URL);
    expect(body.vista).toBe('metricas');
    expect(body.payload.params).toEqual({ agrupar: 'publication' });
  });
});
