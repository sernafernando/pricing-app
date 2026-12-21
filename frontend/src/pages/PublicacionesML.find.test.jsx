/**
 * buscar-en-tabla in Publicaciones ML: the find asks where the matches sit in the WHOLE list (Publicación and
 * Producto views, same filters and sort), goes to the page that holds one and marks its row -- it never filters.
 * Preamble shared with the other PublicacionesML.*.test.jsx files (one describe per PR, docs/vitest-unit-oom-diagnosis.md).
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import PublicacionesML from './PublicacionesML';
import { publicacionesMlAPI } from '../services/api';
import { openInMlPanel } from '../utils/mlSidePanel';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';
import {
  BRAND_NODES,
  FACETS,
  ITEMS,
  ITEMS_RESPONSE,
  DETAIL_RESPONSE,
  groupsResponse,
  KPIS_RESPONSE,
  VARIATIONS_RESPONSE,
  productsResponse,
} from '../test/visual/publicacionesMlFixtures';

vi.mock('../services/api', () => ({
  default: {
    get: vi.fn(() => Promise.resolve({ data: [] })),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    patch: vi.fn(() => Promise.resolve({ data: {} })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
  productosPropiosAPI: { get: vi.fn(() => new Promise(() => {})), save: vi.fn() },
  // The publication panel opens on Promos (owner, 2026-11-02): its promotions never answer here, these tests are
  // about the panel's opening and closing.
  promocionesAPI: { getPromocionesItem: vi.fn(() => new Promise(() => {})), refreshItemPromociones: vi.fn(() => new Promise(() => {})) },
  // `/view/facets` (pubml-lentitud T2) answers the facets the current `items` mock carries, without counting as an
  // `items` call: the counts of the screen are those `/items?facets=true` answered before the split.
  publicacionesMlAPI: ((api) =>
    Object.assign(api, {
      facets: vi.fn((params, config) =>
        Promise.resolve(api.items.getMockImplementation()?.({ ...params, facets: true }, config)).then((r) => ({ data: r?.data?.facets ?? null })),
      ),
    }))({ items: vi.fn(), products: vi.fn(), itemsFind: vi.fn(), productsFind: vi.fn(), variations: vi.fn(), groups: vi.fn(), detail: vi.fn(), enqueue: vi.fn(), kpis: vi.fn(), productIds: vi.fn(), stats: vi.fn(), statusItemIds: vi.fn(), statusItemIdsChecked: vi.fn(), statusBulk: vi.fn(), paintColors: vi.fn() }),
  productosAPI: {
    // The product panel's publication tree (Productos' `ProductoMLAsPanel`): the product's publication.
    getProductoTree: vi.fn(() =>
      Promise.resolve({
        data: {
          item_id: 4101,
          tree: { level: 0, kind: 'producto', label: 'Router Archer AX55', children: [{ level: 1, kind: 'publicacion', mla: 'MLA1100000001', label: 'Router Archer AX55', children: [] }] },
        },
      }),
    ),
    marcas: vi.fn(() => Promise.resolve({ data: { marcas: ['TP,LINK', 'EPSON'] } })),
    categorias: vi.fn(() => Promise.resolve({ data: { categorias: ['REDES'] } })),
    subcategorias: vi.fn(() => Promise.resolve({ data: { categorias: [] } })),
    pms: vi.fn(() => Promise.resolve({ data: [{ id: 7, nombre: 'Ana' }] })),
    // The product panel's last purchases: no purchase, these tests are about the panel's opening and closing.
    detalle: vi.fn(() => Promise.resolve({ data: { producto: {}, pricing: {}, ultimas_compras: [] } })),
    listar: vi.fn(() => Promise.resolve({ data: { productos: [], total: 0 } })),
  },
  equiposAPI: {
    listar: vi.fn(() =>
      Promise.resolve({ data: [{ id: 1, nombre: 'U', es_global: true }, { id: 12, nombre: 'Ventas', es_global: false }] }),
    ),
  },
  preciosAPI: {
    calcularMarkup: vi.fn(() => Promise.resolve({ data: { markup: 10 } })),
    setRapido: vi.fn(() => Promise.resolve({ data: {} })),
    setCuota: vi.fn(() => Promise.resolve({ data: {} })),
    setRebate: vi.fn(() => Promise.resolve({ data: {} })),
    setWebTransferencia: vi.fn(() => Promise.resolve({ data: {} })),
    setOutOfCards: vi.fn(() => Promise.resolve({ data: {} })),
    tipoCambioActual: vi.fn(() => Promise.resolve({ data: { venta: 1000 } })),
    // The panel's Precios tab (`ProductPrices`) reads the product on its own.
    obtenerProducto: vi.fn(() => Promise.resolve({ data: { item_id: 4101, codigo: 'ARCHER-AX55', descripcion: 'Router Archer AX55' } })),
  },
  // No current offset unless a test says so: Productos' "markup con offsets" stays out of the cells.
  offsetsGananciaAPI: { vigentes: vi.fn(() => Promise.resolve({ data: [] })), grupoFiltros: vi.fn(() => Promise.resolve({ data: [] })) },
  registerAuthFailureHandler: vi.fn(),
}));

// jsdom lays nothing out: a test that needs the end of a long list in view says so (`virtualView.all`), and the
// virtualizer then shows every row; otherwise it is the real one.
const virtualView = vi.hoisted(() => ({ all: false }));
vi.mock('@tanstack/react-virtual', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    useVirtualizer: (options) => {
      const real = actual.useVirtualizer(options);
      if (!virtualView.all) return real;
      const items = Array.from({ length: options.count }, (_, index) => ({
        index,
        key: options.getItemKey(index),
        start: index * 56,
        end: (index + 1) * 56,
      }));
      return Object.assign(Object.create(real), {
        getVirtualItems: () => items,
        getTotalSize: () => options.count * 56,
        measureElement: () => {},
      });
    },
  };
});

// Team management has its own tests; here only that the page opens it and reloads its teams after.
vi.mock('../components/EquiposModal', () => ({
  default: ({ isOpen, onClose }) =>
    isOpen ? (
      <div role="dialog" aria-label="Gestión de equipos">
        <button type="button" onClick={onClose}>
          Cerrar equipos
        </button>
      </div>
    ) : null,
}));

// The color events (`producto_color:changed`, and a publication's own `publicacion_color:changed`) are pushed by
// each test through the captured listeners.
const sse = { listener: null, own: null };
vi.mock('../hooks/useSSEChannel', () => ({
  useSSEChannel: (channel, callback) => {
    if (channel === 'producto_color:changed') sse.listener = callback;
    if (channel === 'publicacion_color:changed') sse.own = callback;
  },
}));

vi.mock('../utils/mlSidePanel', async (importOriginal) => ({
  ...(await importOriginal()),
  openInMlPanel: vi.fn(),
}));

vi.mock('../utils/publicacionesMlExport', async (importOriginal) => ({
  ...(await importOriginal()),
  exportPublicacionesCsv: vi.fn(),
  exportPublicacionesSheets: vi.fn(),
}));
vi.mock('../utils/googleSheetsExport', async (importOriginal) => ({
  ...(await importOriginal()),
  loadGoogleIdentity: vi.fn(() => Promise.resolve(true)),
}));

// Everything is allowed except the margin, which each test grants on purpose.
let canSeeMargin = false;
let canSeeKpis = true;
// Productos' prices (S11): `productos.ver` or a price-edit code (`canViewProductPrices`).
let canSeePrices = true;
// Writing them (S11c): the Productos and Tienda edit codes (`pricePermissions`).
let canEditPrices = true;
let denied = new Set();
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: (permiso) => {
      if (denied.has(permiso)) return false;
      if (permiso === 'ml_metricas.ver_ganancia') return canSeeMargin;
      if (permiso === 'ml_metricas.ver') return canSeeKpis;
      if (/^(productos\.(editar|toggle)|tienda\.editar)/.test(permiso)) return canSeePrices && canEditPrices;
      if (permiso.startsWith('productos.') || permiso.startsWith('tienda.')) return canSeePrices;
      return true;
    },
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

const respond = (body) => publicacionesMlAPI.items.mockResolvedValue({ data: body });

const STATS_RESPONSE = {
  stats: { total: 40, con_stock: 30, con_precio: 35, con_stock_sin_precio: 3, nuevos: 5, nuevos_sin_precio: 2, oferta_sin_rebate: 4 },
  can_see_margin: false,
};

beforeEach(() => {
  canSeeMargin = false;
  canSeeKpis = true;
  canSeePrices = true;
  canEditPrices = true;
  denied = new Set();
  publicacionesMlAPI.kpis.mockReset();
  publicacionesMlAPI.kpis.mockResolvedValue({ data: KPIS_RESPONSE });
  publicacionesMlAPI.stats.mockReset();
  publicacionesMlAPI.stats.mockResolvedValue({ data: STATS_RESPONSE });
  seedTiendasOficiales([
    { store_id: 471846, nombre: 'TP-Link', clave: null, orden: 0, activa: true },
    { store_id: 57997, nombre: 'Gauss', clave: null, orden: 1, activa: true },
  ]);
  publicacionesMlAPI.items.mockReset();
  publicacionesMlAPI.variations.mockReset();
  publicacionesMlAPI.variations.mockResolvedValue({ data: VARIATIONS_RESPONSE });
  publicacionesMlAPI.groups.mockReset();
  publicacionesMlAPI.groups.mockResolvedValue({ data: groupsResponse('marca', BRAND_NODES) });
  publicacionesMlAPI.detail.mockReset();
  publicacionesMlAPI.detail.mockImplementation((itemId) =>
    Promise.resolve({ data: { ...DETAIL_RESPONSE, row: ITEMS.find((item) => item.item_id === itemId) ?? ITEMS[0] } }),
  );
  openInMlPanel.mockReset();
  publicacionesMlAPI.productIds.mockReset();
  publicacionesMlAPI.productIds.mockResolvedValue({ data: { item_ids: [4101, 4102], count: 2, sin_producto: 1 } });
  respond({ ...ITEMS_RESPONSE, facets: FACETS });
});

afterAll(resetTiendasOficiales);

const openFind = async (text) => {
  await userEvent.click(screen.getByRole('button', { name: /buscar en la tabla/i }));
  await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' }), `${text}{Enter}`);
};
const paramsOf = (mock) => mock.mock.calls.map(([params]) => params);
const withoutPage = ({ limit, offset, facets, ...rest }) => (void limit, offset, facets, rest);

describe('Publicaciones ML: buscar en la tabla', () => {
  it('Publicación: asks the whole list with its own filters and sort, goes to the match page and marks the row', async () => {
    const FAR = { ...ITEMS[0], item_id: 'MLA1100000999', title: 'Publicación lejana' };
    publicacionesMlAPI.items.mockImplementation((params) =>
      Promise.resolve({ data: params.offset === 100 ? { ...ITEMS_RESPONSE, offset: 100, items: [FAR] } : { ...ITEMS_RESPONSE, facets: FACETS } }),
    );
    publicacionesMlAPI.itemsFind.mockResolvedValue({ data: { total: 1, matches: [{ index: 120, key: 'MLA1100000999' }] } });
    const { container } = renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones'] });
    await screen.findByText('MLA1100000001');

    await openFind('lejana');

    await waitFor(() => expect(publicacionesMlAPI.itemsFind).toHaveBeenCalledTimes(1));
    const [listed] = paramsOf(publicacionesMlAPI.items);
    expect(publicacionesMlAPI.itemsFind.mock.calls[0][0]).toEqual({ ...withoutPage(listed), find: 'lejana' });
    expect(await screen.findByText('1 de 1')).toBeInTheDocument();
    await waitFor(() => expect(container.querySelector('[data-find-match]')).toHaveTextContent('MLA1100000999'));
    // It never filters: the list was never asked with the text.
    expect(paramsOf(publicacionesMlAPI.items).every((params) => !('find' in params))).toBe(true);
  });

  it('Producto: asks the products find and marks the product row', async () => {
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse() });
    publicacionesMlAPI.productsFind.mockResolvedValue({ data: { total: 1, matches: [{ index: 1, key: '0' }] } });
    const { container } = renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto'] });
    await screen.findByText('Sin producto');

    await openFind('sin producto');

    await waitFor(() => expect(publicacionesMlAPI.productsFind).toHaveBeenCalledTimes(1));
    const [listed] = paramsOf(publicacionesMlAPI.products);
    expect(publicacionesMlAPI.productsFind.mock.calls[0][0]).toEqual({ ...withoutPage(listed), find: 'sin producto' });
    await waitFor(() => expect(container.querySelector('[data-find-match]')).toHaveTextContent('Sin producto'));
    expect(publicacionesMlAPI.itemsFind).not.toHaveBeenCalled();
  });
});

// Returns whether the page let the browser have the key (false: it took it).
const ctrlF = (target, extra = {}) => {
  let notCancelled;
  act(() => {
    notCancelled = fireEvent.keyDown(target, { key: 'f', code: 'KeyF', ctrlKey: true, ...extra });
  });
  return notCancelled;
};
const findBox = () => screen.queryByRole('searchbox', { name: 'Buscar en toda la tabla' });
const pageSearch = () => screen.getByPlaceholderText('Buscar título, MLA, SKU/EAN o producto');

describe('Publicaciones ML: Ctrl+F opens "Buscar en la tabla"', () => {
  it('from the page, the table or the search box (Cmd+F too) it opens focused; Esc closes it', async () => {
    publicacionesMlAPI.items.mockResolvedValue({ data: { ...ITEMS_RESPONSE, facets: FACETS } });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones'] });
    const cell = await screen.findByText('MLA1100000001');

    expect(ctrlF(document.body)).toBe(false);
    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');
    expect(findBox()).not.toBeInTheDocument();

    ctrlF(cell);
    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');

    pageSearch().focus();
    ctrlF(pageSearch());
    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');

    ctrlF(document.body, { ctrlKey: false, metaKey: true });
    expect(findBox()).toHaveFocus();
    // A second one inside the find is the browser's.
    expect(ctrlF(findBox())).toBe(true);
    expect(findBox()).toHaveFocus();
  });

  it('Agrupado (no find): Ctrl+F goes to the search box', async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await screen.findByText('EPSON');

    expect(ctrlF(document.body)).toBe(false);

    expect(pageSearch()).toHaveFocus();
    expect(findBox()).not.toBeInTheDocument();
  });
});
