/**
 * Tienda's new view (tienda-a-pubml S8): column picker, order and widths saved per user on the server (vista
 * `tienda`), personal and shared presets with Tienda's own URL filters, and "Filas finas". The old table has none of
 * them and keeps its Normal/Cuotas toggle.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const permisos = vi.hoisted(() => ({ denegados: new Set() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    rol: null,
    cargandoPermisos: false,
    tienePermiso: (codigo) => !permisos.denegados.has(codigo),
  }),
  PermisosProvider: ({ children }) => children,
}));

const LAYOUT_URL = '/ml-publications/layouts/tienda';
const PRESETS_URL = '/ml-publications/presets';

const PRODUCTO = {
  item_id: 1,
  codigo: 'SKU-COL',
  descripcion: 'Producto columnas',
  marca: 'BRAND_X',
  stock: 5,
  moneda_costo: 'USD',
  costo: 10,
  precio_lista_ml: 90000,
  markup: 10,
  precio_sugerido_sin_iva: 13845,
  precio_sugerido_con_iva: 16752.45,
  markup_sugerido_total: 30,
  precio_gremio_sin_iva: 12780,
  precio_gremio_con_iva: 15463.8,
  markup_gremio: 20,
  precio_web_transferencia: 16000,
  precio_3_cuotas: 99000,
  markup_3_cuotas: 1,
};

let savedLayout;
let presets;

const preset = (fields) => ({
  id: 7,
  vista: 'tienda',
  nombre: 'Con stock',
  compartido: false,
  editable: true,
  payload: { columns: { visibility: {}, order: [] }, params: {} },
  updated_at: '2026-12-02T12:00:00Z',
  ...fields,
});

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('tienda.vistaNueva', '1');
  permisos.denegados = new Set();
  savedLayout = { columns: null, preset_activo_id: null };
  presets = [];
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRODUCTO], total: 1 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    if (url === LAYOUT_URL) return Promise.resolve({ data: savedLayout });
    if (url === PRESETS_URL) return Promise.resolve({ data: config?.params?.vista === 'tienda' ? presets : [] });
    return Promise.resolve({ data: {} });
  });
  api.put.mockReset();
  api.put.mockImplementation((url, body) => {
    if (url === LAYOUT_URL) savedLayout = body;
    return Promise.resolve({ data: body });
  });
  api.post.mockReset();
  api.post.mockImplementation((url, body) => Promise.resolve({ data: preset({ id: 9, ...body }) }));
});

const tabla = () => screen.getByRole('table', { name: 'Productos de Tienda' });
const header = (name) => within(tabla()).queryByRole('columnheader', { name });
const layoutPuts = () => api.put.mock.calls.filter(([url]) => url === LAYOUT_URL);
const lastListParams = () => productosAPI.listarTienda.mock.calls.at(-1)[0];
const headersMeasure100 = () =>
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ width: 100, height: 20, top: 0, left: 0, right: 100, bottom: 20 });

async function renderTienda(initialEntries) {
  await act(async () => {
    renderWithRouter(<Tienda />, initialEntries ? { initialEntries } : undefined);
  });
  await waitFor(() => expect(screen.getByText(PRODUCTO.descripcion)).toBeInTheDocument());
}

async function abrirPicker() {
  await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
  return within(screen.getByRole('group', { name: 'Elegir columnas visibles' }));
}

describe('Tienda new view: columns', () => {
  it('hides a column from the picker and saves it for the user under vista tienda', async () => {
    await renderTienda();
    expect(header('Marca')).toBeInTheDocument();

    const picker = await abrirPicker();
    await userEvent.click(picker.getByRole('checkbox', { name: 'Marca' }));

    expect(header('Marca')).toBeNull();
    await waitFor(() => expect(layoutPuts().at(-1)?.[1].columns.visibility.marca).toBe(false), { timeout: 2000 });

    await userEvent.click(picker.getByRole('checkbox', { name: 'Marca' }));
    expect(header('Marca')).toBeInTheDocument();
  });

  it('lists the cuotas off by default and shows them once turned on', async () => {
    await renderTienda();
    for (const n of [3, 6, 9, 12]) expect(header(`${n} Cuotas`)).toBeNull();

    const picker = await abrirPicker();
    expect(picker.getByRole('checkbox', { name: '3 Cuotas' })).not.toBeChecked();
    expect(picker.getByRole('checkbox', { name: 'Precio Sugerido ARS' })).toBeChecked();
    await userEvent.click(picker.getByRole('checkbox', { name: '3 Cuotas' }));

    expect(header('3 Cuotas')).toBeInTheDocument();
    expect(within(tabla()).getByText('$99.000')).toBeInTheDocument();
    expect(header('6 Cuotas')).toBeNull();
  });

  it('does not offer Web Tarjeta without its permission', async () => {
    permisos.denegados = new Set(['tienda.ver_web_tarjeta']);
    await renderTienda();

    const picker = await abrirPicker();
    expect(picker.queryByRole('checkbox', { name: 'Web Tarjeta' })).toBeNull();
    expect(picker.getByRole('checkbox', { name: 'Web Transf.' })).toBeInTheDocument();
  });

  it('keeps the Código column fixed: the picker cannot hide it', async () => {
    await renderTienda();
    const picker = await abrirPicker();
    expect(picker.queryByRole('checkbox', { name: 'Código' })).toBeNull();
  });

  it('shows the columns in the order saved for the user, and Restablecer goes back to the default', async () => {
    savedLayout = { columns: { visibility: {}, order: ['codigo', 'descripcion', 'stock', 'marca'] }, preset_activo_id: null };
    await renderTienda();
    const nombres = () => within(tabla()).getAllByRole('columnheader').map((th) => th.textContent);
    await waitFor(() => expect(nombres().indexOf('Stock')).toBeLessThan(nombres().indexOf('Marca')));

    await abrirPicker();
    await userEvent.click(screen.getByRole('button', { name: 'Restablecer' }));

    await waitFor(() => expect(nombres().indexOf('Marca')).toBeLessThan(nombres().indexOf('Stock')));
    expect(layoutPuts().at(-1)[1]).toEqual({ columns: null, preset_activo_id: null });
  });

  it('saves a resized column width', async () => {
    headersMeasure100();
    try {
      await renderTienda();
      const grip = screen.getByRole('separator', { name: 'Ajustar ancho de Stock' });
      act(() => grip.focus());
      fireEvent.keyDown(grip, { key: 'ArrowRight' });

      // TableShell sizes columns through <col>: Stock is the fourth (Código, Descripción, Marca, Stock).
      expect(tabla().querySelectorAll('col')[3].style.width).toBe('110px');
      await waitFor(() => expect(layoutPuts().at(-1)?.[1].columns.widths).toEqual({ stock: 110 }), { timeout: 2000 });
    } finally {
      vi.restoreAllMocks();
    }
  });
});

describe('Tienda new view: presets', () => {
  it('applying a preset sets its filters on the page and its columns on the table', async () => {
    presets = [
      preset({
        payload: {
          columns: { visibility: { marca: false, precio_3_cuotas: true }, order: [] },
          params: { stock: 'con_stock', marcas: '5,8', otro: 'x' },
        },
      }),
    ];
    await renderTienda();

    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Aplicar Con stock' }));

    await waitFor(() => expect(lastListParams()).toMatchObject({ con_stock: true, marcas: '5,8' }));
    expect(header('Marca')).toBeNull();
    expect(header('3 Cuotas')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Preset: Con stock' })).toBeInTheDocument();
    // The page's own Stock filter shows it: no second filter state.
    expect(screen.getByDisplayValue('Con stock')).toBeInTheDocument();
  });

  it('Predeterminado clears the filters and shows the default columns', async () => {
    savedLayout = { columns: { visibility: { marca: false }, order: [] }, preset_activo_id: 7 };
    presets = [preset({ payload: { columns: { visibility: { marca: false }, order: [] }, params: { stock: 'con_stock' } } })];
    await renderTienda(['/?stock=con_stock']);
    expect(await screen.findByRole('button', { name: 'Preset: Con stock' })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Preset: Con stock' }));
    await userEvent.click(screen.getByRole('button', { name: 'Aplicar Predeterminado' }));

    await waitFor(() => expect(lastListParams().con_stock).toBeUndefined());
    expect(header('Marca')).toBeInTheDocument();
    expect(header('3 Cuotas')).toBeNull();
  });

  it('the remembered preset gives its filters when the link has none', async () => {
    savedLayout = { columns: null, preset_activo_id: 7 };
    presets = [preset({ payload: { columns: { visibility: {}, order: [] }, params: { precio: 'sin_precio' } } })];
    await renderTienda();

    await waitFor(() => expect(lastListParams().con_precio).toBe(false));
  });

  it('a link with filters wins over the remembered preset', async () => {
    savedLayout = { columns: null, preset_activo_id: 7 };
    presets = [preset({ payload: { columns: { visibility: {}, order: [] }, params: { precio: 'sin_precio' } } })];
    await renderTienda(['/?stock=con_stock']);

    await screen.findByRole('button', { name: /^Preset: Con stock/ });
    expect(lastListParams()).toMatchObject({ con_stock: true });
    expect(productosAPI.listarTienda.mock.calls.some(([params]) => params.con_precio === false)).toBe(false);
  });

  it('saves a personal preset with vista tienda and only Tienda\'s filters of the URL', async () => {
    await renderTienda(['/?stock=con_stock&pms=3&otro=1']);
    await waitFor(() => expect(lastListParams()).toMatchObject({ con_stock: true }));

    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: /Guardar como nuevo/ }));
    await userEvent.type(screen.getByRole('textbox', { name: /Nombre/ }), 'Mis filtros');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith(PRESETS_URL, expect.anything()));
    const [, body] = api.post.mock.calls.find(([url]) => url === PRESETS_URL);
    expect(body.vista).toBe('tienda');
    expect(body.compartido).toBe(false);
    expect(body.payload.params).toEqual({ stock: 'con_stock', pms: '3' });
  });

  it('offers a shared preset only with tienda.presets_compartidos', async () => {
    await renderTienda();
    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: /Guardar como nuevo/ }));
    expect(screen.getByRole('radio', { name: 'Compartido' })).toBeInTheDocument();
  });

  it('has no shared option without tienda.presets_compartidos', async () => {
    permisos.denegados = new Set(['tienda.presets_compartidos']);
    await renderTienda();
    await userEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    await userEvent.click(screen.getByRole('button', { name: /Guardar como nuevo/ }));

    expect(screen.getByRole('textbox', { name: /Nombre/ })).toBeInTheDocument();
    expect(screen.queryByRole('radio', { name: 'Compartido' })).toBeNull();
  });
});

describe('Tienda entry: one listing request', () => {
  // Past the search debounce (500 ms): a late second request would show up here.
  const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 700)));
  const listCalls = () => productosAPI.listarTienda.mock.calls.map(([params]) => params);
  const statsCalls = () => productosAPI.statsDinamicos.mock.calls.map(([params]) => params);

  beforeEach(() => {
    productosAPI.statsDinamicos.mockClear();
  });

  it('a remembered preset with filters: one request, already with its filters', async () => {
    savedLayout = { columns: null, preset_activo_id: 7 };
    presets = [preset({ payload: { columns: { visibility: {}, order: [] }, params: { stock: 'con_stock', search: 'mouse' } } })];
    await renderTienda();
    await settle();

    expect(listCalls()).toHaveLength(1);
    expect(listCalls()[0]).toMatchObject({ con_stock: true, search: 'mouse' });
    expect(statsCalls()).toHaveLength(1);
    expect(statsCalls()[0]).toMatchObject({ con_stock: true, search: 'mouse' });
  });

  it('no remembered preset: one request', async () => {
    await renderTienda();
    await settle();

    expect(listCalls()).toHaveLength(1);
    expect(listCalls()[0].con_stock).toBeUndefined();
    expect(statsCalls()).toHaveLength(1);
  });

  it('a link with filters and a remembered preset: one request, with the link\'s filters', async () => {
    savedLayout = { columns: null, preset_activo_id: 7 };
    presets = [preset({ payload: { columns: { visibility: {}, order: [] }, params: { precio: 'sin_precio' } } })];
    await renderTienda(['/?stock=con_stock']);
    await settle();

    expect(listCalls()).toHaveLength(1);
    expect(listCalls()[0]).toMatchObject({ con_stock: true });
    expect(listCalls()[0].con_precio).toBeUndefined();
  });

  it('the old view: one request, as always', async () => {
    localStorage.setItem('tienda.vistaNueva', '0');
    savedLayout = { columns: null, preset_activo_id: 7 };
    presets = [preset({ payload: { columns: { visibility: {}, order: [] }, params: { stock: 'con_stock' } } })];
    await renderTienda();
    await settle();

    expect(listCalls()).toHaveLength(1);
    expect(listCalls()[0].con_stock).toBeUndefined();
  });

  it('turning the new view on without a remembered preset asks for no second list', async () => {
    localStorage.setItem('tienda.vistaNueva', '0');
    await renderTienda();
    await settle();
    await userEvent.click(screen.getByRole('switch', { name: /Probar vista nueva/ }));
    await screen.findByRole('table', { name: 'Productos de Tienda' });
    await settle();

    expect(listCalls()).toHaveLength(1);
  });
});

describe('Tienda new view: filas finas and the toolbar', () => {
  it('"Filas finas" turns the thin rows on and off, remembered per viewer', async () => {
    await renderTienda();
    const scroller = () => tabla().closest('[data-table-shell-scroller]');
    expect(scroller()).toHaveAttribute('data-density', 'normal');

    await userEvent.click(screen.getByRole('button', { name: /Filas finas/ }));
    expect(scroller()).toHaveAttribute('data-density', 'dense');
    expect(screen.getByRole('button', { name: /Filas finas/ })).toHaveAttribute('aria-pressed', 'true');
    expect(localStorage.getItem('tienda.densidad')).toBe('true');

    await userEvent.click(screen.getByRole('button', { name: /Filas finas/ }));
    expect(scroller()).toHaveAttribute('data-density', 'normal');
  });

  it('has no Normal/Cuotas toggle: the picker chooses the columns', async () => {
    await renderTienda();
    expect(screen.queryByRole('button', { name: 'Normal' })).toBeNull();
  });
});

describe('Tienda old view', () => {
  beforeEach(() => {
    localStorage.setItem('tienda.vistaNueva', '0');
  });

  it('has no picker, presets or Filas finas, asks for no layout, and keeps the Normal/Cuotas toggle', async () => {
    await renderTienda();

    expect(screen.queryByRole('button', { name: /Columnas/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /^Preset:/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Filas finas/ })).toBeNull();
    expect(api.get.mock.calls.some(([url]) => url === LAYOUT_URL || url === PRESETS_URL)).toBe(false);

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Normal' }));
    });
    expect(screen.getByRole('button', { name: '📊 Cuotas' })).toBeInTheDocument();
    expect(screen.getAllByRole('columnheader').some((th) => th.textContent.includes('3 Cuotas'))).toBe(true);
  });

  it('still reads every filter of the link', async () => {
    await renderTienda(['/?stock=con_stock&precio=sin_precio&marcas=5&pms=3&colores=rojo&nuevos=ultimos_7_dias&audit_usuarios=2']);

    await waitFor(() =>
      expect(lastListParams()).toMatchObject({
        con_stock: true, con_precio: false, marcas: '5', pms: '3', colores: 'rojo', nuevos_ultimos_7_dias: true, audit_usuarios: '2',
      }),
    );
  });
});
