/**
 * Publicaciones ML page wiring (publicaciones-ml-vista P11a.T5): what it asks
 * `/ml-publications/view/items` for and what it does with the answer. Layout is
 * the visual suite's job (`src/test/visual/publicacionesMl.visual.test.jsx`).
 */
import { describe, it, expect, vi, beforeEach, afterEach, afterAll } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import PublicacionesML from './PublicacionesML';
import api, {
  equiposAPI,
  nubimetricsAPI,
  offsetsGananciaAPI,
  preciosAPI,
  productoMaestroAPI,
  productosAPI,
  publicacionesMlAPI,
} from '../services/api';
import { openInMlPanel } from '../utils/mlSidePanel';
import { exportPublicacionesCsv, exportPublicacionesSheets } from '../utils/publicacionesMlExport';
import { loadGoogleIdentity } from '../utils/googleSheetsExport';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';
import {
  BRAND_NODES,
  DATA_STATE_OK,
  FACETS,
  ITEMS,
  ITEMS_RESPONSE,
  DETAIL_RESPONSE,
  DETAIL_LINKED,
  ITEMS_RESPONSE_EVENTS_OFF,
  groupsResponse,
  itemsResponse,
  KPIS_RESPONSE,
  KPIS_RESPONSE_MARGIN,
  makeItem,
  VARIATIONS_RESPONSE,
  VARIATION_ITEM,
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
  promocionesAPI: {
    getPromocionesItem: vi.fn(() => new Promise(() => {})),
    refreshItemPromociones: vi.fn(() => new Promise(() => {})),
    getCompetenciaCatalogo: vi.fn(() => new Promise(() => {})),
    getHayMejoresCriterios: vi.fn(() => Promise.resolve({ data: { sellers_excluidos: [] } })),
    putHayMejoresCriterios: vi.fn((mlaId, body) => Promise.resolve({ data: body })),
  },
  // `/view/facets` (pubml-lentitud T2) answers the facets the current `items` mock carries, without counting as an
  // `items` call: the counts of the screen are those `/items?facets=true` answered before the split.
  publicacionesMlAPI: ((api) =>
    Object.assign(api, {
      facets: vi.fn((params, config) =>
        Promise.resolve(api.items.getMockImplementation()?.({ ...params, facets: true }, config)).then((r) => ({ data: r?.data?.facets ?? null })),
      ),
    }))({ items: vi.fn(), products: vi.fn(), variations: vi.fn(), groups: vi.fn(), detail: vi.fn(), enqueue: vi.fn(), kpis: vi.fn(), productIds: vi.fn(), stats: vi.fn(), statusItemIds: vi.fn(), statusItemIdsChecked: vi.fn(), statusBulk: vi.fn(), paintColors: vi.fn() }),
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
    misPreferencias: vi.fn(),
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
  // The Mercado modal (Nubimetrics, PR4) reads the product's master; Nubimetrics only on Buscar.
  productoMaestroAPI: { leer: vi.fn(() => new Promise(() => {})) },
  nubimetricsAPI: { mercado: vi.fn() },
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
const calls = () => publicacionesMlAPI.items.mock.calls.map(([params]) => params);
const lastParams = () => calls().at(-1);
// The `/view/facets` requests (pubml-lentitud T2): asked next to the rows' request, only when the filters change.
const facetCalls = () => publicacionesMlAPI.facets.mock.calls.map(([params]) => params);
const withoutPage = ({ limit, offset, orden, dir, ...filters }) => (void limit, void offset, void orden, void dir, filters);
const httpError = (status, data = {}) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
// A filter's name in the filter card ("Markup", "Tienda"): sentence case, no colon.
const filterLabel = (name) => within(screen.getByRole('region', { name: 'Filtros' })).queryByText(name, { selector: 'span' });

const STATS_RESPONSE = {
  stats: { total: 40, con_stock: 30, con_precio: 35, con_stock_sin_precio: 3, nuevos: 5, nuevos_sin_precio: 2, oferta_sin_rebate: 4 },
  can_see_margin: false,
};

const page = async (entry = '/ml-publicaciones') => {
  renderWithRouter(<PublicacionesML />, { initialEntries: [entry] });
  await screen.findByText('MLA1100000001');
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

describe('the list', () => {
  it('asks for the first page of 50 and, next to it, the facets of its filters; renders one row per MLA', async () => {
    await page();
    expect(lastParams()).toEqual({ orden: 'tipo,facturado_30d', dir: 'asc,desc', limit: 50, offset: 0 });
    expect(facetCalls()).toEqual([{}]);
    expect(screen.getByText(/Router TP-Link Archer AX55/)).toBeInTheDocument();
    expect(screen.getByText('MLA1100000004')).toBeInTheDocument();
    expect(screen.getByText('mostrando 1-50 de 235 publicaciones')).toBeInTheDocument();
  });

  it('reads the filters from the URL (S9.1)', async () => {
    await page('/ml-publicaciones?q=router&estado=active&tiendas=57997&orden=precio&dir=asc&pagina=2');
    expect(lastParams()).toEqual({
      q: 'router',
      estado: 'active',
      tiendas: '57997',
      orden: 'precio',
      dir: 'asc',
      limit: 50,
      offset: 50,
    });
    // The counts are of the filters alone: no page, no sort.
    expect(facetCalls()).toEqual([{ q: 'router', estado: 'active', tiendas: '57997' }]);
  });

  it('shows "—" for every nullable, never an empty cell or a made-up 0 (S4.1)', async () => {
    await page();
    const row = screen.getByText('MLA1100000003').closest('tr');
    expect(within(row).getByText('Sin título')).toBeInTheDocument();
    // status, price, stock, link (no_evaluado is a label, not a dash), tienda, actividad, evento
    expect(within(row).getAllByText('—').length).toBeGreaterThanOrEqual(5);
    expect(within(row).queryByText('0')).not.toBeInTheDocument();
  });

  it('has no "Último evento" column while the events flag is off, not even in the picker (S56.2)', async () => {
    respond({ ...ITEMS_RESPONSE_EVENTS_OFF, facets: FACETS });
    await page();
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    expect(screen.queryByRole('checkbox', { name: 'Último evento' })).not.toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Última actividad' })).toBeInTheDocument();
  });

  it('offers the last event column while events are on: hidden at first, the picker shows it', async () => {
    await page();
    expect(screen.queryByRole('columnheader', { name: /Último evento/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Último evento' }));
    expect(screen.getByRole('columnheader', { name: /Último evento/ })).toBeInTheDocument();
    expect(screen.getByText('Precio modificado')).toBeInTheDocument();
  });
});

describe('facets', () => {
  it('are asked for on a filter change, not on a page or sort change', async () => {
    await page();
    expect(facetCalls()).toEqual([{}]);

    await userEvent.click(screen.getByRole('button', { name: 'Página 2' }));
    await waitFor(() => expect(lastParams().offset).toBe(50));
    await userEvent.click(screen.getByRole('button', { name: /^Precio(?!s)/ }));
    await waitFor(() => expect(lastParams().orden).toBe('precio'));
    expect(facetCalls()).toHaveLength(1);
    expect(calls().every((params) => !('facets' in params))).toBe(true);

    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Pausadas/ }));
    await waitFor(() => expect(lastParams().estado).toBe('paused'));
    expect(facetCalls()).toEqual([{}, { estado: 'paused' }]);
  });

  it('paint the rows without waiting for the counts', async () => {
    publicacionesMlAPI.facets.mockImplementationOnce(() => new Promise(() => {}));
    await page();
    expect(screen.getByText('MLA1100000004')).toBeInTheDocument();
  });

  it('three chips clicked in a row ask once for the rows and once for the counts, with the three of them', async () => {
    await page();
    const before = { rows: calls().length, facets: facetCalls().length };
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Activas/ }));
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por tipo' })).getByRole('button', { name: /Premium/ }));
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por tienda oficial' })).getByRole('button', { name: /Sin tienda/ }));
    await waitFor(() => expect(calls().length).toBe(before.rows + 1));
    await act(async () => new Promise((resolve) => setTimeout(resolve, 400)));
    expect(calls()).toHaveLength(before.rows + 1);
    expect(facetCalls()).toHaveLength(before.facets + 1);
    expect(lastParams()).toMatchObject({ estado: 'active', offset: 0 });
    expect(facetCalls().at(-1)).toMatchObject({ estado: 'active' });
    expect(facetCalls().at(-1)).toEqual(withoutPage(lastParams()));
  });

  it('a newer filter aborts the rows request still in flight', async () => {
    await page();
    publicacionesMlAPI.items.mockImplementationOnce(() => new Promise(() => {}));
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(lastParams().estado).toBe('active'));
    const pendingSignal = publicacionesMlAPI.items.mock.calls.at(-1)[1].signal;
    expect(pendingSignal.aborted).toBe(false);
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Pausadas/ }));
    await waitFor(() => expect(lastParams().estado).toBe('paused'));
    expect(pendingSignal.aborted).toBe(true);
  });

  it('keep showing the last counts while a page without facets loads', async () => {
    await page();
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    expect(within(estado).getByRole('button', { name: /Activas.*180/ })).toBeInTheDocument();
    respond(itemsResponse());
    await userEvent.click(screen.getByRole('button', { name: 'Página 2' }));
    await waitFor(() => expect(lastParams().offset).toBe(50));
    expect(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Activas.*180/ })).toBeInTheDocument();
  });

  it('are asked for again with the next rows request after a failure', async () => {
    publicacionesMlAPI.facets.mockRejectedValueOnce(httpError(500));
    await page();
    await waitFor(() => expect(facetCalls()).toHaveLength(1));
    await userEvent.click(screen.getByRole('button', { name: 'Página 2' }));
    await waitFor(() => expect(lastParams().offset).toBe(50));
    await waitFor(() => expect(facetCalls()).toEqual([{}, {}]));
    expect(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Activas.*180/ })).toBeInTheDocument();
  });
});

describe('chip counts', () => {
  // The owner's case: with "Eliminadas" chosen the list holds 5, yet "Todas" still counts the 300 there are.
  const FILTERED = {
    ...ITEMS_RESPONSE,
    items: [ITEMS[0]],
    total: 5,
    facets: { ...FACETS, totals: { status: 300, stores: 310, listing: 320, link: 330, stock: 340 }, total: 5 },
  };

  it.each([
    ['Filtrar por estado', /Eliminadas/, 300, /Activas.*180/],
    ['Filtrar por tipo', /Premium/, 320, /Clásica.*120/],
    ['Filtrar por vínculo', /Manual/, 330, /Automático.*150/],
    ['Filtrar por stock', /Sin stock ERP/, 340, /Full sin stock.*6/],
    ['Filtrar por tienda oficial', /Sin tienda/, 310, /Sin tienda.*35/],
  ])('%s: "Todas" counts what there is, not what its own chip leaves', async (group, chip, total, sibling) => {
    await page();
    respond(FILTERED);
    await userEvent.click(within(screen.getByRole('group', { name: group })).getByRole('button', { name: chip }));
    const chips = await screen.findByRole('group', { name: group });
    await waitFor(() => expect(within(chips).getByRole('button', { name: new RegExp(`^Tod[ao]s · ${total}$`) })).toBeInTheDocument());
    expect(within(chips).getByRole('button', { name: sibling })).toBeInTheDocument();
    expect(within(chips).queryByRole('button', { name: /^Tod[ao]s · 5$/ })).not.toBeInTheDocument();
  });
});

describe('filters', () => {
  it('a status chip filters by estado and goes back to page 1', async () => {
    await page('/ml-publicaciones?pagina=3');
    expect(lastParams().offset).toBe(100);
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(lastParams().estado).toBe('active'));
    expect(lastParams().offset).toBe(0);
  });

  it('"Sin tienda" is sent as the backend\'s `none`', async () => {
    await page();
    const tienda = screen.getByRole('group', { name: 'Filtrar por tienda oficial' });
    await userEvent.click(within(tienda).getByRole('button', { name: /Sin tienda/ }));
    await waitFor(() => expect(lastParams().tiendas).toBe('none'));
  });

  it('counts the "Sin tienda" chip from the backend\'s `none` facet', async () => {
    await page();
    const tienda = screen.getByRole('group', { name: 'Filtrar por tienda oficial' });
    expect(within(tienda).getByRole('button', { name: /Sin tienda.*35/ })).toBeInTheDocument();
  });

  it('search is debounced and sent as q', async () => {
    await page();
    await userEvent.type(screen.getByRole('searchbox'), 'archer');
    await waitFor(() => expect(lastParams().q).toBe('archer'), { timeout: 2000 });
  });

  it('"Limpiar filtros" appears with a filter active and clears it', async () => {
    await page('/ml-publicaciones?estado=active');
    await userEvent.click(screen.getByRole('button', { name: /Limpiar filtros/ }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('estado'));
  });
});

describe('the product filter options (pubml-filtros S2)', () => {
  it('the Marca list comes from the facets of the current filters, not from the catalog', async () => {
    respond({ ...ITEMS_RESPONSE, facets: { ...FACETS, product: { marcas: ['Gauss'], subcategorias: [] } } });
    await page('/ml-publicaciones?estado=paused');
    await userEvent.click(screen.getByRole('button', { name: 'Marca' }));
    expect(await screen.findByLabelText('Gauss')).toBeInTheDocument();
    expect(screen.queryByLabelText('EPSON')).not.toBeInTheDocument();
  });

  it('without the product facet the Marca list is the catalog one', async () => {
    await page();
    await userEvent.click(screen.getByRole('button', { name: 'Marca' }));
    expect(await screen.findByLabelText('EPSON')).toBeInTheDocument();
  });
});

describe('stat cards (S12d4, Productos; the Precios view)', () => {
  const statsParams = () => publicacionesMlAPI.stats.mock.calls.at(-1)[0];

  it("count over the list's filters, without paging or sort", async () => {
    await page('/ml-publicaciones?vista=precios&marcas=TP-Link&q=router');
    await waitFor(() => expect(publicacionesMlAPI.stats).toHaveBeenCalled());
    expect(statsParams()).toMatchObject({ marcas: 'TP-Link', q: 'router' });
    expect(statsParams()).not.toHaveProperty('limit');
    expect(statsParams()).not.toHaveProperty('orden');
    expect(await screen.findByRole('button', { name: 'Stock sin $: 3' })).toBeInTheDocument();
  });

  it("a card applies its filter and clears the other card filters, keeping the search and brands", async () => {
    await page('/ml-publicaciones?vista=precios&marcas=TP-Link&q=router&oferta=con_oferta');
    await userEvent.click(await screen.findByRole('button', { name: 'Stock sin $: 3' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ stock: 'erp_con_stock', con_precio: false, marcas: 'TP-Link', q: 'router' }));
    expect(lastParams()).not.toHaveProperty('con_oferta');
    expect(screen.getByRole('button', { name: 'Stock sin $: 3' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('Total Productos clears the filters', async () => {
    await page('/ml-publicaciones?vista=precios&estado=active&precio=sin_precio');
    await userEvent.click(await screen.findByRole('button', { name: 'Total Productos: 40' }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('estado'));
    expect(lastParams()).not.toHaveProperty('con_precio');
  });

  it('the Producto view asks mejor oferta of the product, as its rows', async () => {
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse() });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto&oferta=con_oferta'] });
    expect(await screen.findByRole('button', { name: 'Total Productos: 40' })).toBeInTheDocument();
    expect(statsParams()).toMatchObject({ con_oferta: true, oferta_por_producto: true });
  });

  it("in the Producto view the Oferta sin Rebate card counts a product's offer on any of its publications, with no offer filter set", async () => {
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse() });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto'] });
    expect(await screen.findByRole('button', { name: 'Total Productos: 40' })).toBeInTheDocument();
    expect(statsParams()).toMatchObject({ oferta_por_producto: true });
    expect(statsParams()).not.toHaveProperty('con_oferta');
  });
});

describe('sorting and paging', () => {
  it('clicking a sortable header sorts by it, its default direction first', async () => {
    await page();
    await userEvent.click(screen.getByRole('button', { name: /^Precio(?!s)/ }));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'precio', dir: 'asc' }));
    await userEvent.click(screen.getByRole('button', { name: /^Precio(?!s)/ }));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'precio', dir: 'desc' }));
  });

  it('Shift+click adds any column to the sort, a figure included, numbered in the header', async () => {
    await page('/ml-publicaciones?orden=precio&dir=asc');
    const header = (name) => screen.getByRole('columnheader', { name });
    const shiftClick = (name) => fireEvent.click(within(header(name)).getByRole('button'), { shiftKey: true });
    shiftClick(/^Total(?! Gauss)/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'precio,stock_total', dir: 'asc,desc' }));
    expect(within(header(/^Total(?! Gauss)/)).getByTestId('sort-order')).toHaveTextContent('2');
    expect(within(header(/^Precio(?!s| [A-Z])/)).getByTestId('sort-order')).toHaveTextContent('1');
    shiftClick(/^Total(?! Gauss)/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'precio,stock_total', dir: 'asc,asc' }));
    shiftClick(/^Facturado 30D/);
    await waitFor(() =>
      expect(lastParams()).toMatchObject({ orden: 'precio,stock_total,facturado_30d', dir: 'asc,asc,desc' }),
    );
    expect(within(header(/^Facturado 30D/)).getByTestId('sort-order')).toHaveTextContent('3');
  });

  // Owner, 2026-11-04: "el orden también cuando estan varias publis del mismo producto juntas". Sorted by Código, a
  // product's publications sit together and come by listing type within it, as in the Producto view.
  for (const [view, entry] of [
    ['Publicación', '/ml-publicaciones?orden=codigo&dir=asc'],
    ['Precios', '/ml-publicaciones?vista=precios&orden=codigo&dir=asc'],
  ]) {
    it(`${view} view sorted by Código: a product's publications come by listing type, Tipo numbered second`, async () => {
      await page(entry);
      await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'codigo,tipo', dir: 'asc,asc' }));
      expect(within(screen.getByRole('columnheader', { name: /^Tipo/ })).getByTestId('sort-order')).toHaveTextContent('2');
    });
  }

  it('sorted by Código highest first, Tipo still goes Clásica first within the product', async () => {
    await page('/ml-publicaciones?orden=codigo&dir=desc');
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'codigo,tipo', dir: 'desc,asc' }));
  });

  it("a sort that names Tipo keeps the user's own direction and order, Tipo never twice", async () => {
    await page('/ml-publicaciones?orden=codigo,tipo&dir=asc,desc');
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'codigo,tipo', dir: 'asc,desc' }));
  });

  it('a plain click on the Tipo header while sorted by Código sorts by Tipo alone', async () => {
    await page('/ml-publicaciones?orden=codigo&dir=asc');
    await userEvent.click(within(screen.getByRole('columnheader', { name: /^Tipo/ })).getByRole('button'));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'tipo', dir: 'asc' }));
  });

  it('a sort by any other column is not given the listing type after it', async () => {
    await page('/ml-publicaciones?orden=marca&dir=asc');
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'marca', dir: 'asc' }));
  });

  // Owner, 2026-11-02: "primero ordene las clásicas, después las 3 cuotas, después las 6, etc".
  it('defaults to the listing type, then Facturado 30D highest first: the whole set ranked by the backend', async () => {
    await page();
    expect(lastParams()).toMatchObject({ orden: 'tipo,facturado_30d', dir: 'asc,desc' });
    expect(screen.getByRole('columnheader', { name: /Tipo/ })).toHaveAttribute('aria-sort', 'ascending');
    const facturado = screen.getByRole('columnheader', { name: /^Facturado 30D/ });
    expect(within(facturado).getByTestId('sort-order')).toHaveTextContent('2');
  });

  it('without ml_metricas.ver the default is the listing type, then the activity, newest first', async () => {
    canSeeKpis = false;
    await page();
    expect(lastParams()).toMatchObject({ orden: 'tipo,actividad', dir: 'asc,desc' });
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Última actividad' }));
    expect(within(screen.getByRole('columnheader', { name: /Última actividad/ })).getByTestId('sort-order')).toHaveTextContent('2');
  });

  it('each Métricas figure sorts the list, highest first', async () => {
    canSeeMargin = true;
    await page();
    const sortBy = (header) => userEvent.click(within(screen.getByRole('columnheader', { name: header })).getByRole('button'));
    await sortBy(/^7D/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'unidades_7d', dir: 'desc' }));
    await sortBy(/^30D/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'unidades_30d', dir: 'desc' }));
    await sortBy(/^Real 30D(?! c\/ SO)/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'markup_30d', dir: 'desc' }));
    await sortBy(/^Total Gauss 30D/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'total_gauss_30d', dir: 'desc' }));
    await sortBy(/^Facturado 30D/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'facturado_30d', dir: 'desc' }));
    await sortBy(/^Facturado 30D/);
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'facturado_30d', dir: 'asc' }));
  });

  it('a shared link with a margin sort opens with the default sort for who cannot see margins', async () => {
    await page('/ml-publicaciones?orden=markup_30d&dir=asc');
    expect(lastParams()).toMatchObject({ orden: 'tipo,facturado_30d', dir: 'asc,desc' });
    expect(screen.getByRole('columnheader', { name: /Tipo/ })).toHaveAttribute('aria-sort', 'ascending');
  });
});

describe('stock: our own, Full and the ERP, three columns never summed', () => {
  const cellUnder = (key, itemId) => screen.getByText(itemId).closest('tr').querySelector(`td[data-column="${key}"]`);
  const sortButton = (name) => within(screen.getByRole('columnheader', { name })).getByRole('button');

  it('shows the ERP stock, the Full stock and their total under STOCK, never our own (published) quantity', async () => {
    respond({
      ...ITEMS_RESPONSE,
      facets: FACETS,
      // `stock_total` is the backend's ERP + Full (`filters.stock_total_of`).
      items: ITEMS.map((item, i) => ({ ...item, erp_stock: { quantity: i === 0 ? 12 : null }, stock_total: i === 0 ? 32 : null })),
    });
    await page();
    expect(screen.getByRole('columnheader', { name: 'Stock' })).toHaveAttribute('colspan', '3');
    expect(screen.queryByRole('columnheader', { name: /Propio/ })).not.toBeInTheDocument();
    expect(cellUnder('stock_erp', 'MLA1100000001')).toHaveTextContent('12');
    expect(cellUnder('stock_full', 'MLA1100000001')).toHaveTextContent('20');
    expect(cellUnder('stock_total', 'MLA1100000001')).toHaveTextContent('32');
    // Neither ML's available sum (34) nor our own quantity (14).
    expect(screen.getByText('MLA1100000001').closest('tr')).not.toHaveTextContent('34');
    expect(screen.getByText('MLA1100000001').closest('tr')).not.toHaveTextContent(/\b14\b/);
    // The cartridge: no Full figure, no product, no total.
    expect(cellUnder('stock_full', ITEMS[1].item_id)).toHaveTextContent('—');
    expect(cellUnder('stock_erp', ITEMS[1].item_id)).toHaveTextContent('—');
    expect(cellUnder('stock_total', ITEMS[1].item_id)).toHaveTextContent('—');
    expect(screen.queryByRole('columnheader', { name: /Stock ML/ })).not.toBeInTheDocument();
  });

  it('each stock column sorts by its own figure, highest first', async () => {
    await page();
    await userEvent.click(sortButton(/^Total(?! Gauss)/));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'stock_total', dir: 'desc' }));
    await userEvent.click(sortButton(/^Full/));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'stock_full', dir: 'desc' }));
    await userEvent.click(sortButton(/^ERP/));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'stock_erp', dir: 'desc' }));
  });

  it('offers "Full sin stock" and "Sin stock ERP", each with its count, and no "Sin stock propio"', async () => {
    respond({ ...ITEMS_RESPONSE, facets: { ...FACETS, stock: { full_sin_stock: 6, erp_sin_stock: 9 } } });
    await page();
    const stock = screen.getByRole('group', { name: 'Filtrar por stock' });
    expect(within(stock).queryByRole('button', { name: /Sin stock ML/ })).not.toBeInTheDocument();
    expect(within(stock).queryByRole('button', { name: /Sin stock propio/ })).not.toBeInTheDocument();
    expect(within(stock).getByRole('button', { name: /Sin stock ERP.*9/ })).toBeInTheDocument();
    await userEvent.click(within(stock).getByRole('button', { name: /Full sin stock.*6/ }));
    await waitFor(() => expect(lastParams().stock).toBe('full_sin_stock'));
  });

  it('offers "Con stock ERP" (Productos\' "Con stock") with its count and asks for it (P6)', async () => {
    respond({ ...ITEMS_RESPONSE, facets: { ...FACETS, stock: { ...FACETS.stock, erp_con_stock: 4 } } });
    await page();
    const stock = screen.getByRole('group', { name: 'Filtrar por stock' });
    await userEvent.click(within(stock).getByRole('button', { name: /Con stock ERP.*4/ }));
    await waitFor(() => expect(lastParams().stock).toBe('erp_con_stock'));
  });

  it('an old link with "Sin stock ML" or "Sin stock propio" and their sort opens without them, never an error', async () => {
    await page('/ml-publicaciones?stock=sin_stock,propio_sin_stock,erp_sin_stock&orden=stock_propio');
    expect(lastParams().stock).toBe('erp_sin_stock');
    expect(lastParams().orden).not.toContain('stock_propio');
    const stock = screen.getByRole('group', { name: 'Filtrar por stock' });
    expect(within(stock).getByRole('button', { name: /Sin stock ERP/ })).toHaveAttribute('aria-pressed', 'true');
  });
});

describe('Métricas ML figures (the owner-approved layout)', () => {
  const METRICS = {
    units_7d: 14,
    units_30d: 1234,
    series_units_90d: Array.from({ length: 90 }, () => 1),
    gross_30d: 98500.5,
    last_sale_at: '2026-10-14T13:05:00Z',
    ageing_days: 45,
    total_gauss_30d: 15000,
    markup_30d: 18.5,
    markup_delta_pp: 1.2,
    series_markup_90d: Array.from({ length: 90 }, () => 18.5),
  };
  const cellUnder = (key, itemId) => screen.getByText(itemId).closest('tr').querySelector(`td[data-column="${key}"]`);
  const withMetrics = () => respond({ ...ITEMS_RESPONSE, facets: FACETS, items: [{ ...ITEMS[0], metrics: METRICS }, ...ITEMS.slice(1)] });

  it('groups the columns under Métricas’ own headings', async () => {
    canSeeMargin = true;
    withMetrics();
    await page();
    for (const name of ['Ventas (unidades)', 'Markup', 'Resultado financiero', 'Rotación', 'Stock']) {
      expect(screen.getByRole('columnheader', { name })).toHaveAttribute('scope', 'colgroup');
    }
  });

  it('shows the row’s Métricas figures, and "—" for a publication Métricas has no row for', async () => {
    canSeeMargin = true;
    withMetrics();
    await page();
    expect(cellUnder('unidades_7d', 'MLA1100000001')).toHaveTextContent('14');
    expect(cellUnder('unidades_30d', 'MLA1100000001')).toHaveTextContent('1.234');
    expect(cellUnder('markup_30d', 'MLA1100000001')).toHaveTextContent('18,5%');
    expect(cellUnder('facturado_30d', 'MLA1100000001')).toHaveTextContent('$ 98.500,50');
    expect(cellUnder('total_gauss_30d', 'MLA1100000001')).toHaveTextContent('$ 15.000,00');
    expect(cellUnder('ageing', 'MLA1100000001')).toHaveTextContent('45 d');
    for (const key of ['unidades_30d', 'markup_30d', 'facturado_30d', 'last_sale', 'ageing']) {
      expect(cellUnder(key, ITEMS[1].item_id)).toHaveTextContent('—');
    }
  });

  it('without ml_metricas.ver there are no Métricas figures at all', async () => {
    canSeeKpis = false;
    withMetrics();
    await page();
    expect(screen.queryByRole('columnheader', { name: 'Ventas (unidades)' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Rotación' })).not.toBeInTheDocument();
  });
});

describe('page size', () => {
  it('comes from the URL, so a reload keeps the rows per page and the page', async () => {
    await page('/ml-publicaciones?limite=100&pagina=2');
    expect(lastParams()).toMatchObject({ limit: 100, offset: 100 });
  });

  it('changing it asks for the first page with the new size', async () => {
    await page('/ml-publicaciones?pagina=3');
    await userEvent.selectOptions(screen.getByLabelText('Filas por página'), '25');
    await waitFor(() => expect(lastParams()).toMatchObject({ limit: 25, offset: 0 }));
  });

  it('"Todos" goes back to the first page and asks its first part, not 9999 rows at once', async () => {
    await page('/ml-publicaciones?pagina=3');
    await userEvent.selectOptions(screen.getByLabelText('Filas por página'), 'Todos');
    await waitFor(() => expect(lastParams()).toMatchObject({ limit: 500, offset: 0 }));
  });
});

describe('"Todos" in parts of 500 as the list scrolls (filtros S4)', () => {
  // A part of the list: 500 asked, out of 1200. The first part answers 101 rows (with the fixture's, past
  // VIRTUALIZE_FROM: only a virtualized table asks the next part) and carries the fixture's rows, so the page shows
  // MLA1100000001; the others answer two rows of their own offset, enough to see each part appended. Every row is
  // rendered here (`virtualView.all`), so a few hundred rows of the full table would make each part's render slow
  // enough in jsdom to brush the test timeout on a loaded runner.
  const part = (offset, prefix = 'MLA13') =>
    Array.from({ length: offset === 0 ? 101 : 2 }, (_, i) =>
      makeItem({ item_id: `${prefix}${String(offset + i).padStart(8, '0')}` }),
    );
  const answer = (params) => ({
    data: {
      ...ITEMS_RESPONSE,
      ...(params.facets && { facets: FACETS }),
      total: 1200,
      items: params.offset === 0 ? [...ITEMS, ...part(0)] : part(params.offset),
    },
  });
  // Here the scroller shows every row, so the end of each part is in view as soon as it renders.
  beforeEach(() => {
    virtualView.all = true;
    publicacionesMlAPI.items.mockImplementation((params) => Promise.resolve(answer(params)));
  });
  afterEach(() => {
    virtualView.all = false;
  });

  it('asks 500 at offset 0 with the facets, then the next parts with the same filters and sort, until the total', async () => {
    await page('/ml-publicaciones?limite=9999&estado=active');
    await waitFor(() => expect(calls()).toHaveLength(3));
    const first = calls()[0];
    expect(facetCalls()).toEqual([{ estado: 'active' }]);
    expect(first).toMatchObject({ estado: 'active', orden: 'tipo,facturado_30d', dir: 'asc,desc', limit: 500, offset: 0 });
    expect(calls()[1]).toEqual({ ...first, offset: 500 });
    expect(calls()[2]).toEqual({ ...first, offset: 1000, limit: 200 });
    expect(await screen.findByText('MLA1300001000')).toBeInTheDocument();
    expect(screen.getByText('MLA1300000500')).toBeInTheDocument();
    // The pager keeps the whole list's total, and the facets stay those of the first part.
    expect(screen.getByText('mostrando 1-1200 de 1200 publicaciones')).toBeInTheDocument();
    const tienda = screen.getByRole('group', { name: 'Filtrar por tienda oficial' });
    expect(within(tienda).getByRole('button', { name: /Sin tienda.*35/ })).toBeInTheDocument();
    await act(async () => {});
    expect(calls()).toHaveLength(3);
  });

  it('a filter change starts again at offset 0, and a part of the previous list is never appended', async () => {
    let releaseStale;
    publicacionesMlAPI.items.mockImplementation((params) =>
      !params.estado && params.offset === 500
        ? new Promise((resolve) => {
            releaseStale = () => resolve({ data: { ...ITEMS_RESPONSE, total: 1200, items: part(500, 'MLA19') } });
          })
        : Promise.resolve(answer(params)),
    );
    await page('/ml-publicaciones?limite=9999');
    await waitFor(() => expect(lastParams()).toMatchObject({ offset: 500 }));
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(calls().some((params) => params.estado === 'active' && params.offset === 0)).toBe(true));
    expect(calls().find((params) => params.estado === 'active')).toMatchObject({ limit: 500, offset: 0 });
    expect(facetCalls().at(-1)).toEqual({ estado: 'active' });
    await screen.findByText('MLA1300001000');
    await act(async () => releaseStale());
    expect(screen.queryByText('MLA1900000500')).not.toBeInTheDocument();
  });

  it('a failed part says so and "Reintentar" asks it again, so the list is never cut short in silence', async () => {
    let failOnce = true;
    publicacionesMlAPI.items.mockImplementation((params) => {
      if (params.offset === 500 && failOnce) {
        failOnce = false;
        return Promise.reject(httpError(503));
      }
      return Promise.resolve(answer(params));
    });
    await page('/ml-publicaciones?limite=9999');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('No se pudieron traer más publicaciones');
    expect(screen.queryByText('MLA1300000500')).not.toBeInTheDocument();
    await userEvent.click(within(alert).getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText('MLA1300000500')).toBeInTheDocument();
    expect(calls().filter((params) => params.offset === 500)).toHaveLength(2);
    expect(screen.queryByText('No se pudieron traer más publicaciones', { exact: false })).not.toBeInTheDocument();
  });

  it('while parts are still coming, the header checkbox checks the rows loaded so far, never the ones not in yet', async () => {
    const pick = (mla) => screen.getByRole('checkbox', { name: `Seleccionar la publicación ${mla}` });
    let releaseSecond;
    publicacionesMlAPI.items.mockImplementation((params) =>
      params.offset === 500
        ? new Promise((resolve) => {
            releaseSecond = () => resolve(answer(params));
          })
        : Promise.resolve(answer(params)),
    );
    await page('/ml-publicaciones?limite=9999');
    await waitFor(() => expect(lastParams()).toMatchObject({ offset: 500 }));
    const all = screen.getByRole('checkbox', { name: 'Seleccionar las filas de la página' });
    await userEvent.click(all);
    expect(all).toBeChecked();
    expect(pick('MLA1300000100')).toBeChecked();
    await act(async () => releaseSecond());
    expect(await screen.findByText('MLA1300000500')).toBeInTheDocument();
    expect(pick('MLA1300000500')).not.toBeChecked();
    expect(all).not.toBeChecked();
  });

  // Legitimately long: past 9999 rows takes 22 parts, each asked only once the previous one renders, and that
  // sequence is the rule under test. Its own wait already allowed 10 s, which the default 5 s test timeout cut short.
  it('has no 9999 cap: the parts go on until the whole total, in one page with no pager pages', async () => {
    publicacionesMlAPI.items.mockImplementation((params) => {
      const { data } = answer(params);
      return Promise.resolve({ data: { ...data, total: 10600 } });
    });
    await page('/ml-publicaciones?limite=9999');
    await waitFor(() => expect(calls()).toHaveLength(22), { timeout: 10000 });
    expect(calls()[20]).toMatchObject({ offset: 10000, limit: 500 });
    expect(calls()[21]).toMatchObject({ offset: 10500, limit: 100 });
    expect(await screen.findByText('MLA1300010500')).toBeInTheDocument();
    expect(screen.getByText('mostrando 1-10600 de 10600 publicaciones')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Página 2' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Siguiente' })).toBeDisabled();
    await act(async () => {});
    expect(calls()).toHaveLength(22);
  }, 15000);

  it('a page number from an old "Todos" link is ignored: the list starts at its first row', async () => {
    await page('/ml-publicaciones?limite=9999&pagina=2');
    await waitFor(() => expect(calls().length).toBeGreaterThan(0));
    expect(calls()[0]).toMatchObject({ limit: 500, offset: 0 });
  });

  it.each([50, 500])('a page of %i still asks one request of that size', async (size) => {
    await page(`/ml-publicaciones?limite=${size}`);
    await act(async () => {});
    expect(calls()).toEqual([expect.objectContaining({ limit: size, offset: 0 })]);
    expect(facetCalls()).toEqual([{}]);
  });
});

describe('columns', () => {
  it('Vínculo and Tienda start hidden: the store and the link sit in the Publicación cell', async () => {
    await page();
    expect(screen.queryByRole('columnheader', { name: 'Vínculo' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Tienda' })).not.toBeInTheDocument();
    const row = screen.getByText('MLA1100000001').closest('tr');
    expect(within(row).getByLabelText('Tienda: TP-Link')).toBeInTheDocument();
    expect(within(row).getByLabelText('Vínculo: Automático')).toHaveTextContent('ARCHER-AX55');
  });

  it('the picker shows and hides a column', async () => {
    await page();
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Tienda' }));
    expect(screen.getByRole('columnheader', { name: 'Tienda' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Tienda' }));
    expect(screen.queryByRole('columnheader', { name: 'Tienda' })).not.toBeInTheDocument();
  });

  it('the publication column cannot be hidden', async () => {
    await page();
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    expect(screen.queryByRole('checkbox', { name: 'Publicación' })).not.toBeInTheDocument();
  });
});

describe('SKU divergence', () => {
  it('the "SKU distinto del producto" chip filters by vinculo=sku_divergente', async () => {
    await page();
    const vinculo = screen.getByRole('group', { name: 'Filtrar por vínculo' });
    await userEvent.click(within(vinculo).getByRole('button', { name: /SKU distinto del producto/ }));
    await waitFor(() => expect(lastParams().vinculo).toBe('sku_divergente'));
  });

  it('with the filter on, each row shows its SKU, the product by SKU and the linked product', async () => {
    respond({
      ...itemsResponse({
        total: 1,
        items: [
          makeItem({
            item_id: 'MLA1100000001',
            seller_sku: 'SKU-71',
            link: { state: 'auto', producto_item_id: 70, codigo: 'MAP-70', descripcion: 'Router del mapa', marca: null },
            sku_divergence: { kind: 'otro_producto', producto_item_id: 71, codigo: 'SKU-71', descripcion: 'Switch del SKU' },
          }),
        ],
      }),
      facets: FACETS,
    });
    await page('/ml-publicaciones?vinculo=sku_divergente');
    expect(screen.getByRole('columnheader', { name: 'SKU distinto' })).toBeInTheDocument();
    const row = screen.getByText('MLA1100000001').closest('tr');
    expect(within(row).getByLabelText('Producto por SKU: SKU-71 Switch del SKU')).toBeInTheDocument();
    expect(within(row).getByLabelText('Producto vinculado: MAP-70 Router del mapa')).toBeInTheDocument();
  });

  it('without the filter there is no divergence column', async () => {
    await page();
    expect(screen.queryByRole('columnheader', { name: 'SKU distinto' })).not.toBeInTheDocument();
  });
});

describe('banner', () => {
  it('S67.1: an empty store is named, with a matching empty message', async () => {
    respond({ ...itemsResponse({ items: [], total: 0 }), data_state: { ...DATA_STATE_OK, store_empty: true } });
    renderWithRouter(<PublicacionesML />);
    expect(await screen.findByText('Todavía no hay publicaciones sincronizadas')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Todavía no se sincronizó ninguna publicación');
  });

  it('S67.2: core-only is named', async () => {
    respond(
      itemsResponse({
        data_state: {
          ...DATA_STATE_OK,
          degraded: true,
          degradations: [{ code: 'resource_not_collected', resource: 'stock', affects: ['stock.full', 'stock.own'] }],
        },
      }),
    );
    await page();
    expect(screen.getByText(/Solo se sincronizan los datos básicos/)).toBeInTheDocument();
  });

  it('S67.3: an unavailable status is neutral and the list still renders', async () => {
    respond(
      itemsResponse({
        data_state: { available: false, reason: 'status_unavailable', degraded: true, degradations: [], sections_failed: [] },
      }),
    );
    await page();
    expect(screen.getByText(/No pudimos verificar el estado de la sincronización/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('loading and errors', () => {
  it('S69.1: shows a skeleton while the first page loads', async () => {
    publicacionesMlAPI.items.mockReturnValue(new Promise(() => {}));
    renderWithRouter(<PublicacionesML />);
    expect(await screen.findByLabelText('Cargando publicaciones')).toBeInTheDocument();
  });

  it('S69.1: a 503 consulta_lenta says the query took too long and can be retried', async () => {
    publicacionesMlAPI.items.mockReset();
    publicacionesMlAPI.items.mockRejectedValueOnce(
      httpError(503, { error: { code: 'consulta_lenta', message: 'La consulta tardó demasiado; reintentá.' } }),
    );
    renderWithRouter(<PublicacionesML />);
    expect(await screen.findByRole('alert')).toHaveTextContent('La consulta tardó demasiado');
    expect(screen.queryByText('MLA1100000001')).not.toBeInTheDocument();

    respond({ ...ITEMS_RESPONSE, facets: FACETS });
    await userEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText('MLA1100000001')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('a 503 filtro_no_disponible shows the backend\'s message, not the slow-query text', async () => {
    publicacionesMlAPI.items.mockReset();
    publicacionesMlAPI.items.mockRejectedValue(
      httpError(503, {
        error: { code: 'filtro_no_disponible', message: 'Filtro de promociones no disponible temporalmente' },
      }),
    );
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?promo_tipos=DEAL'] });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Filtro de promociones no disponible temporalmente');
    expect(alert).not.toHaveTextContent('La consulta tardó demasiado');
  });

  it('says so when the filter is invalid (422), with the backend\'s message', async () => {
    publicacionesMlAPI.items.mockReset();
    publicacionesMlAPI.items.mockRejectedValue(
      httpError(422, { error: { code: 'validation_error', message: 'estado: unknown value', field: 'estado' } }),
    );
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?estado=zzz'] });
    expect(await screen.findByRole('alert')).toHaveTextContent('Filtro inválido');
  });

  it('a generic failure has a generic message', async () => {
    publicacionesMlAPI.items.mockReset();
    publicacionesMlAPI.items.mockRejectedValue(httpError(500));
    renderWithRouter(<PublicacionesML />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar las publicaciones');
  });

  it('a late answer to an old query never overwrites the newer one', async () => {
    let resolveOld;
    publicacionesMlAPI.items.mockReset();
    publicacionesMlAPI.items.mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
    renderWithRouter(<PublicacionesML />);
    await waitFor(() => expect(calls()).toHaveLength(1));
    respond({ ...ITEMS_RESPONSE, items: [ITEMS[3]], total: 1, facets: FACETS });
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Activas/ }));
    await screen.findByText('MLA1100000004');
    resolveOld({ data: { ...ITEMS_RESPONSE, facets: FACETS } });
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText('MLA1100000001')).not.toBeInTheDocument();
  });
});

describe('opening a publication', () => {
  it('Ctrl+click opens it in the ML panel (S66.1) and does not select the row', async () => {
    await page();
    const row = screen.getByText('MLA1100000001').closest('tr');
    fireEvent.click(row, { ctrlKey: true });
    expect(openInMlPanel).toHaveBeenCalledWith(ITEMS[0].permalink);
    expect(row).not.toHaveAttribute('aria-current');
  });

  // Alt and Shift go through the same side panel as Ctrl (owner: "el alt y el
  // shift en publicaciones ml hoy se abren en una ventana aparte en vez de usar
  // el sistema del side panel que usa el ctrl"), so these run the real helper.
  describe('Alt+click (seller listing) and Shift+click (promotions) use the ML side panel', () => {
    const LISTING = 'https://vendedores.mercadolibre.com.ar/publicaciones?page=1&sort=DEFAULT&search=1100000001';
    const PROMOS = 'https://vendedores.mercadolibre.com.ar/publicaciones/listado/promos?page=1&search=1100000001';
    let open;
    let post;

    beforeEach(async () => {
      const real = await vi.importActual('../utils/mlSidePanel');
      openInMlPanel.mockImplementation(real.openInMlPanel);
      open = vi.spyOn(window, 'open').mockImplementation(() => null);
      post = vi.spyOn(window, 'postMessage').mockImplementation(() => {});
    });

    afterEach(() => {
      delete document.documentElement.dataset.mlPanel;
      openInMlPanel.mockReset();
      open.mockRestore();
      post.mockRestore();
    });

    it.each([
      ['Alt', { altKey: true }, LISTING],
      ['Shift', { shiftKey: true }, PROMOS],
    ])('with the extension, %s+click posts ml-open with its URL, opens no window and does not select the row', async (_, keys, url) => {
      document.documentElement.dataset.mlPanel = '1';
      await page();
      const row = screen.getByText('MLA1100000001').closest('tr');
      fireEvent.click(row, keys);
      expect(post).toHaveBeenCalledWith({ type: 'ml-open', url }, window.location.origin);
      expect(open).not.toHaveBeenCalled();
      expect(row).not.toHaveAttribute('aria-current');
    });

    it.each([
      ['Alt', { altKey: true }, LISTING],
      ['Shift', { shiftKey: true }, PROMOS],
    ])('without the extension, %s+click falls back to a new tab', async (_, keys, url) => {
      await page();
      fireEvent.click(screen.getByText('MLA1100000001').closest('tr'), keys);
      expect(open).toHaveBeenCalledWith(url, '_blank', 'noopener,noreferrer');
      expect(post).not.toHaveBeenCalled();
    });

    it('Shift+click still clears the text selection it extends over the table', async () => {
      document.documentElement.dataset.mlPanel = '1';
      await page();
      const removeAllRanges = vi.fn();
      const getSelection = vi.spyOn(window, 'getSelection').mockReturnValue({ removeAllRanges });
      try {
        fireEvent.click(screen.getByText('MLA1100000001').closest('tr'), { shiftKey: true });
        expect(removeAllRanges).toHaveBeenCalled();
      } finally {
        getSelection.mockRestore();
      }
    });

    it.each([
      { modifier: 'Alt', keys: { altKey: true }, extension: 'with' },
      { modifier: 'Alt', keys: { altKey: true }, extension: 'without' },
      { modifier: 'Shift', keys: { shiftKey: true }, extension: 'with' },
      { modifier: 'Shift', keys: { shiftKey: true }, extension: 'without' },
    ])('a publication with no usable MLA opens nothing on $modifier+click, $extension the extension', async ({ keys, extension }) => {
      if (extension === 'with') document.documentElement.dataset.mlPanel = '1';
      respond({ ...ITEMS_RESPONSE, items: [ITEMS[0], { ...ITEMS[1], item_id: 'MLA' }], total: 2 });
      await page();
      fireEvent.click(screen.getByText(/Cartucho Epson 544/).closest('tr'), keys);
      expect(post).not.toHaveBeenCalled();
      expect(open).not.toHaveBeenCalled();
    });
  });

  it('Cmd+click does the same (S66.2)', async () => {
    await page();
    fireEvent.click(screen.getByText('MLA1100000002').closest('tr'), { metaKey: true });
    expect(openInMlPanel).toHaveBeenCalledWith(ITEMS[1].permalink);
  });

  it('a publication without a permalink opens nothing (S66.3)', async () => {
    await page();
    const row = screen.getByText('MLA1100000003').closest('tr');
    fireEvent.click(row, { ctrlKey: true });
    expect(openInMlPanel).toHaveBeenCalledWith(null);
    expect(row).not.toHaveAttribute('aria-current');
  });

  it('a plain click selects the row and does not open ML (S66.4)', async () => {
    await page();
    const row = screen.getByText('MLA1100000001').closest('tr');
    await userEvent.click(row);
    expect(openInMlPanel).not.toHaveBeenCalled();
    expect(row).toHaveAttribute('aria-current', 'true');
  });
});

describe('the detail panel (publicaciones-ml-vista P13a.T1)', () => {
  const panel = () => screen.queryByRole('complementary', { name: 'Detalle de la publicación' });

  it('is closed until a publication is selected', async () => {
    await page();
    expect(panel()).not.toBeInTheDocument();
    expect(publicacionesMlAPI.detail).not.toHaveBeenCalled();
  });

  it('a plain click opens it beside the table, which stays on screen (never an overlay)', async () => {
    await page();
    await userEvent.click(screen.getByText('MLA1100000001').closest('tr'));
    const opened = await screen.findByRole('complementary', { name: 'Detalle de la publicación' });
    await within(opened).findByRole('heading', { name: /Router TP-Link Archer AX55/ });
    expect(publicacionesMlAPI.detail).toHaveBeenCalledWith('MLA1100000001');
    expect(screen.getByRole('table', { name: 'Publicaciones de Mercado Libre' })).toBeInTheDocument();
    expect(opened.parentElement).toContainElement(screen.getByRole('table', { name: 'Publicaciones de Mercado Libre' }));
  });

  it('opens from the URL: sel and tab survive a reload', async () => {
    await page('/ml-publicaciones?sel=MLA1100000002&tab=resumen');
    const opened = await screen.findByRole('complementary', { name: 'Detalle de la publicación' });
    await within(opened).findByRole('heading', { name: /Cartucho Epson 544/ });
    expect(within(opened).getByRole('tab', { name: 'Resumen' })).toHaveAttribute('aria-selected', 'true');
  });

  it('selecting another row swaps the content', async () => {
    await page();
    await userEvent.click(screen.getByText('MLA1100000001').closest('tr'));
    await screen.findByRole('heading', { name: /Router TP-Link Archer AX55/ });
    await userEvent.click(screen.getByText('MLA1100000002').closest('tr'));
    expect(await screen.findByRole('heading', { name: /Cartucho Epson 544/ })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Router TP-Link Archer AX55/ })).not.toBeInTheDocument();
  });

  it('Escape closes it and focus goes back to the row it came from (S63.1)', async () => {
    await page();
    const row = screen.getByText('MLA1100000001').closest('tr');
    await userEvent.click(row);
    await screen.findByRole('heading', { name: /Router TP-Link Archer AX55/ });
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(panel()).not.toBeInTheDocument());
    expect(row).toHaveFocus();
    expect(row).not.toHaveAttribute('aria-current');
  });

  it('the close button clears the selection', async () => {
    await page('/ml-publicaciones?sel=MLA1100000002');
    await userEvent.click(await screen.findByRole('button', { name: 'Cerrar panel' }));
    await waitFor(() => expect(panel()).not.toBeInTheDocument());
  });

  it('changing a filter closes the selection', async () => {
    await page('/ml-publicaciones?sel=MLA1100000002');
    await screen.findByRole('heading', { name: /Cartucho Epson 544/ });
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Pausadas/ }));
    await waitFor(() => expect(panel()).not.toBeInTheDocument());
  });

  it('the panel still opens for a publication that is not on the current page', async () => {
    await page('/ml-publicaciones?sel=MLA9999999999');
    expect(await screen.findByRole('complementary', { name: 'Detalle de la publicación' })).toBeInTheDocument();
    expect(publicacionesMlAPI.detail).toHaveBeenCalledWith('MLA9999999999');
  });
});

describe('Ver competencia (owner, 2026-11-13: open by default, and the panel keeps its resize)', () => {
  const grid = () => document.querySelector('[data-split-grid]');
  const catalogDetail = (itemId) =>
    Promise.resolve({ data: { ...DETAIL_RESPONSE, row: { ...(ITEMS.find((item) => item.item_id === itemId) ?? ITEMS[0]), catalog_listing: true } } });

  beforeEach(() => publicacionesMlAPI.detail.mockImplementation(catalogDetail));

  it('a catalog listing opens with the ranking shown and the panel starts wider', async () => {
    await page('/ml-publicaciones?sel=MLA1100000002');
    expect(await screen.findByRole('button', { name: 'Ocultar competencia' })).toBeInTheDocument();
    expect(screen.getByText('Competencia del catálogo')).toBeInTheDocument();
    await waitFor(() => expect(grid()).toHaveAttribute('data-width', 'xl'));
    expect(grid()).toHaveAttribute('data-expanded', 'true');
  });

  it('closed, it stays closed on the next publication, and opens again on the next entry to the page', async () => {
    const { unmount } = renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?sel=MLA1100000001'] });
    await userEvent.click(await screen.findByRole('button', { name: 'Ocultar competencia' }));
    await waitFor(() => expect(grid()).toHaveAttribute('data-width', 'lg'));
    expect(grid()).not.toHaveAttribute('data-expanded');

    await userEvent.click(screen.getByText('MLA1100000002').closest('tr'));
    await screen.findByRole('heading', { name: /Cartucho Epson 544/ });
    expect(await screen.findByRole('button', { name: 'Ver competencia' })).toBeInTheDocument();
    expect(screen.queryByText('Competencia del catálogo')).not.toBeInTheDocument();
    expect(grid()).toHaveAttribute('data-width', 'lg');
    unmount();

    await page('/ml-publicaciones?sel=MLA1100000002');
    expect(await screen.findByRole('button', { name: 'Ocultar competencia' })).toBeInTheDocument();
  });

  it('a listing outside the catalog keeps the usual width', async () => {
    publicacionesMlAPI.detail.mockImplementation((itemId) =>
      Promise.resolve({ data: { ...DETAIL_RESPONSE, row: { ...(ITEMS.find((item) => item.item_id === itemId) ?? ITEMS[0]), catalog_listing: false } } }),
    );
    await page('/ml-publicaciones?sel=MLA1100000002');
    await screen.findByRole('heading', { name: /Cartucho Epson 544/ });
    expect(screen.queryByRole('button', { name: /competencia/ })).not.toBeInTheDocument();
    expect(grid()).toHaveAttribute('data-width', 'lg');
  });
});

describe('markup (publicaciones-ml-vista P11b.T2)', () => {
  const MARKUP = { min: -4, max: 12, worst: -4, any_negative: true, reason: 'ok', partial: 0, ads: null };
  const withMargin = (entry = '/ml-publicaciones') => {
    canSeeMargin = true;
    respond({
      ...ITEMS_RESPONSE,
      can_see_margin: true,
      facets: FACETS,
      items: [makeItem({ ...ITEMS[0], markup: MARKUP }), ...ITEMS.slice(1)],
    });
    return page(entry);
  };
  // MARKUP's "Actual": the markup at today's price, the worst variation (what the sort and the filters use).
  const WORST_HEADER = { name: /^Actual(?! c\/ SO)/ }; // not its "Actual c/ SO" neighbour

  it('without ver_ganancia there is no column, no controls, and no markup param (S68.1)', async () => {
    await page('/ml-publicaciones?markup_neg=1&markup_min=5&orden=markup');
    expect(screen.queryByRole('columnheader', { name: /Markup/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: /negativo/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Markup mínimo/)).not.toBeInTheDocument();
    for (const params of calls()) {
      expect(params).not.toHaveProperty('markup_neg');
      expect(params).not.toHaveProperty('markup_min');
      // The markup sort is dropped: the list asks for its default (the type, then Facturado 30D: the user sees the sales).
      expect(params.orden).toBe('tipo,facturado_30d');
    }
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    expect(screen.queryByRole('checkbox', { name: 'Markup actual' })).not.toBeInTheDocument();
  });

  it('with ver_ganancia MARKUP\'s "Actual" shows the range of today\'s markup, from the start', async () => {
    await withMargin();
    expect(screen.getByText('-4,0% – 12,0%')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', WORST_HEADER)).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /peor variación/ })).not.toBeInTheDocument();
  });

  it('clicking the header sorts by orden=markup, worst first', async () => {
    await withMargin();
    const sortButton = () => within(screen.getByRole('columnheader', WORST_HEADER)).getByRole('button');
    await userEvent.click(sortButton());
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'markup', dir: 'asc' }));
    await userEvent.click(sortButton());
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'markup', dir: 'desc' }));
  });

  it('the picker lists the markup column under a name that stands alone', async () => {
    await withMargin();
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Markup actual' }));
    expect(screen.queryByRole('columnheader', WORST_HEADER)).not.toBeInTheDocument();
  });

  it('"Solo negativos" sends markup_neg=true and goes back to page 1', async () => {
    await withMargin('/ml-publicaciones?pagina=3');
    await userEvent.click(screen.getByRole('switch', { name: /negativo/i }));
    await waitFor(() => expect(lastParams()).toMatchObject({ markup_neg: true, offset: 0 }));
    expect(screen.getByRole('switch', { name: /negativo/i })).toHaveAttribute('aria-checked', 'true');
    await userEvent.click(screen.getByRole('switch', { name: /negativo/i }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('markup_neg'));
  });

  it('mínimo and máximo are sent when committed, not on every keystroke', async () => {
    await withMargin();
    const before = calls().length;
    await userEvent.type(screen.getByLabelText('Markup mínimo (%)'), '-5');
    expect(calls()).toHaveLength(before);
    await userEvent.type(screen.getByLabelText('Markup máximo (%)'), '20{Enter}');
    await waitFor(() => expect(lastParams()).toMatchObject({ markup_min: '-5', markup_max: '20' }));
  });

  it('clearing a bound removes the param', async () => {
    await withMargin('/ml-publicaciones?markup_min=5');
    expect(screen.getByLabelText('Markup mínimo (%)')).toHaveValue('5');
    await userEvent.clear(screen.getByLabelText('Markup mínimo (%)'));
    await userEvent.tab();
    await waitFor(() => expect(lastParams()).not.toHaveProperty('markup_min'));
  });

  it('a shared link with markup_neg=true shows the switch on, as the request filters', async () => {
    await withMargin('/ml-publicaciones?markup_neg=true');
    expect(lastParams()).toMatchObject({ markup_neg: true });
    expect(screen.getByRole('switch', { name: /negativo/i })).toHaveAttribute('aria-checked', 'true');
  });

  it('typing a decimal comma that equals the bound in the URL leaves the field in the URL form', async () => {
    await withMargin('/ml-publicaciones?markup_min=-2.5');
    const before = calls().length;
    const field = screen.getByLabelText('Markup mínimo (%)');
    await userEvent.clear(field);
    await userEvent.type(field, '-2,5');
    await userEvent.tab();
    expect(calls()).toHaveLength(before);
    expect(field).toHaveValue('-2.5');
  });

  it('a markup filter counts as active: "Limpiar filtros" appears and clears it', async () => {
    await withMargin('/ml-publicaciones?markup_neg=1');
    expect(lastParams()).toMatchObject({ markup_neg: true });
    await userEvent.click(screen.getByRole('button', { name: /Limpiar filtros/ }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('markup_neg'));
    expect(screen.getByLabelText('Markup mínimo (%)')).toHaveValue('');
  });
});

describe('variation sub-rows (publicaciones-ml-vista P11b.T3)', () => {
  const ONE_VARIATION = makeItem({ ...ITEMS[0], item_id: 'MLA1100000009', variations_count: 1 });
  const withVariations = (entry = '/ml-publicaciones') => {
    respond({ ...ITEMS_RESPONSE, items: [VARIATION_ITEM, ONE_VARIATION, ...ITEMS] });
    renderWithRouter(<PublicacionesML />, { initialEntries: [entry] });
    return screen.findByText('MLA1100000005');
  };
  const toggle = () => screen.getByRole('button', { name: /variaciones de MLA1100000005/ });

  it('only a publication with more than one variation can be expanded', async () => {
    await withVariations();
    expect(screen.getAllByRole('button', { name: /^Ver las \d+ variaciones/ })).toHaveLength(2); // MLA...05 and the gone one with 3
    expect(screen.queryByRole('button', { name: /variaciones de MLA1100000009/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /variaciones de MLA1100000001/ })).not.toBeInTheDocument();
  });

  it('asks for nothing until a row is expanded (lazy)', async () => {
    await withVariations();
    expect(publicacionesMlAPI.variations).not.toHaveBeenCalled();
  });

  it('expanding fetches that publication\'s variations and shows its sub-rows', async () => {
    await withVariations();
    await userEvent.click(toggle());
    expect(publicacionesMlAPI.variations).toHaveBeenCalledTimes(1);
    expect(publicacionesMlAPI.variations).toHaveBeenCalledWith('MLA1100000005');
    expect(await screen.findByText('Router Archer AX55 negro')).toBeInTheDocument();
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  it('the sub-rows sit right under their publication', async () => {
    await withVariations();
    await userEvent.click(toggle());
    await screen.findByText('Router Archer AX55 negro');
    const rows = screen.getAllByRole('row');
    const parent = rows.findIndex((row) => within(row).queryByText('MLA1100000005'));
    expect(within(rows[parent + 1]).getByText('Variación 9001')).toBeInTheDocument();
    expect(within(rows[parent + 3]).getByText('Variación 9003')).toBeInTheDocument();
  });

  it('collapsing hides them again', async () => {
    await withVariations();
    await userEvent.click(toggle());
    await screen.findByText('Router Archer AX55 negro');
    await userEvent.click(toggle());
    expect(screen.queryByText('Router Archer AX55 negro')).not.toBeInTheDocument();
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
  });

  it('expanding does not select the row nor change the URL selection', async () => {
    await withVariations();
    await userEvent.click(toggle());
    await screen.findByText('Router Archer AX55 negro');
    expect(toggle().closest('tr')).not.toHaveAttribute('aria-current');
  });

  it('a failing fetch shows the error inside the row and the list stays', async () => {
    publicacionesMlAPI.variations.mockRejectedValue(httpError(500));
    await withVariations();
    await userEvent.click(toggle());
    expect(await screen.findByText('No se pudieron cargar las variaciones.')).toBeInTheDocument();
    expect(screen.getByText('MLA1100000001')).toBeInTheDocument();
  });

  it('without ver_ganancia the sub-rows carry no cost nor markup', async () => {
    await withVariations();
    await userEvent.click(toggle());
    await screen.findByText('Router Archer AX55 negro');
    expect(screen.queryByText('41.000,50')).not.toBeInTheDocument();
    expect(screen.queryByText('12,5%')).not.toBeInTheDocument();
  });

  it('with ver_ganancia they show cost and markup, the negative one highlighted', async () => {
    canSeeMargin = true;
    await withVariations();
    await userEvent.click(toggle());
    await screen.findByText('Router Archer AX55 negro');
    expect(screen.getByText('41.000,50')).toBeInTheDocument();
    expect(screen.getByText('-4,2%').closest('tr')).toHaveAttribute('data-negative');
  });
});

describe('open rows reset with the list (publicaciones-ml-vista P11b)', () => {
  it('going to another page and back shows the rows collapsed again', async () => {
    respond({ ...ITEMS_RESPONSE, items: [VARIATION_ITEM, ...ITEMS] });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones'] });
    await screen.findByText('MLA1100000005');
    await userEvent.click(screen.getByRole('button', { name: /variaciones de MLA1100000005/ }));
    await screen.findByText('Router Archer AX55 negro');
    await userEvent.click(screen.getByRole('button', { name: 'Página 2' }));
    await waitFor(() => expect(lastParams().offset).toBe(50));
    await waitFor(() => expect(screen.queryByText('Router Archer AX55 negro')).not.toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: 'Página 1' }));
    await waitFor(() => expect(lastParams().offset).toBe(0));
    expect(await screen.findByRole('button', { name: /^Ver las 3 variaciones de MLA1100000005/ })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Router Archer AX55 negro')).not.toBeInTheDocument();
  });
});

describe('the Agrupado view (P12a)', () => {
  const groupCalls = () => publicacionesMlAPI.groups.mock.calls.map(([params]) => params);
  const tree = async (entry = '/ml-publicaciones?vista=agrupado') => {
    renderWithRouter(<PublicacionesML />, { initialEntries: [entry] });
    await screen.findByText('EPSON');
  };

  it('shows the tree for vista=agrupado: the roots from /groups, 100 at a time, families off', async () => {
    await tree();
    expect(groupCalls()).toEqual([{ dimension: 'marca', familias: false, limit: 100, offset: 0 }]);
    expect(screen.getByRole('table', { name: /agrupadas/ })).toBeInTheDocument();
    expect(screen.queryByText('MLA1100000001')).not.toBeInTheDocument();
  });

  it('asks /items only for the state and the facet counts, not for a page of rows', async () => {
    await tree();
    await waitFor(() => expect(publicacionesMlAPI.items).toHaveBeenCalled());
    expect(lastParams()).toEqual({ limit: 1, offset: 0 });
    await waitFor(() => expect(facetCalls()).toHaveLength(1));
  });

  it('switches view from the header, in the URL, and back', async () => {
    const user = userEvent.setup();
    await page();
    await user.click(screen.getByRole('button', { name: 'Agrupado' }));
    await screen.findByText('EPSON');
    await user.click(screen.getByRole('button', { name: 'Publicaciones' }));
    await screen.findByText('MLA1100000001');
    expect(screen.queryByText('EPSON')).not.toBeInTheDocument();
  });

  it('keeps the filter bar: the store chips reach the tree', async () => {
    await tree('/ml-publicaciones?vista=agrupado&tiendas=57997&estado=active');
    expect(groupCalls()[0]).toMatchObject({ tiendas: '57997', estado: 'active' });
    expect(filterLabel('Tienda')).toBeInTheDocument();
  });

  it('has the family toggle only in the tree, off by default, and it asks for families', async () => {
    const user = userEvent.setup();
    await page();
    expect(screen.queryByRole('switch', { name: /familias/i })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Agrupado' }));
    await screen.findByText('EPSON');
    const toggle = screen.getByRole('switch', { name: /familias/i });
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    await user.click(toggle);
    await waitFor(() => expect(groupCalls().at(-1).familias).toBe(true));
    expect(screen.getByRole('switch', { name: /familias/i })).toHaveAttribute('aria-checked', 'true');
  });

  it('reads the family toggle from the URL', async () => {
    await tree('/ml-publicaciones?vista=agrupado&familias=1');
    expect(groupCalls()[0].familias).toBe(true);
  });

  it('does not offer the markup filters the tree does not apply, nor send them', async () => {
    canSeeMargin = true;
    await tree('/ml-publicaciones?vista=agrupado&markup_neg=1&markup_min=5');
    expect(filterLabel('Markup')).not.toBeInTheDocument();
    expect(groupCalls()[0]).not.toHaveProperty('markup_neg');
    expect(groupCalls()[0]).not.toHaveProperty('markup_min');
  });

  it('keeps the markup filters in the list view', async () => {
    canSeeMargin = true;
    await page();
    expect(filterLabel('Markup')).toBeInTheDocument();
  });

  it('shows the node figures only with ver_ganancia', async () => {
    await tree();
    expect(screen.queryByRole('columnheader', { name: /Negativos/ })).not.toBeInTheDocument();
  });

  it('clicking a publication of the tree selects it without asking /items again', async () => {
    const user = userEvent.setup();
    publicacionesMlAPI.groups.mockResolvedValue({
      data: groupsResponse('producto', [
        { kind: 'producto', key: '9', label: 'Router Z', count: 1, leaf: true, params: { producto: '9' } },
      ]),
    });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await user.click(await screen.findByRole('button', { name: /Abrir Router Z/ }));
    const leaf = (await screen.findByText(/Router TP-Link Archer AX55/)).closest('tr');
    await user.click(leaf);
    await waitFor(() => expect(leaf).toHaveAttribute('aria-current', 'true'));
    expect(publicacionesMlAPI.items.mock.calls.filter(([params]) => params.limit === 1)).toHaveLength(1);
    // ... and the detail panel opens beside the tree, like it does beside the list.
    const panel = await screen.findByRole('complementary', { name: 'Detalle de la publicación' });
    await within(panel).findByRole('heading', { name: /Router TP-Link Archer AX55/ });
    expect(publicacionesMlAPI.detail).toHaveBeenCalledWith('MLA1100000001');
  });

  it('"Limpiar filtros" keeps the tree and the family toggle', async () => {
    const user = userEvent.setup();
    await tree('/ml-publicaciones?vista=agrupado&familias=1&tiendas=57997');
    await user.click(screen.getByRole('button', { name: /Limpiar filtros/ }));
    await waitFor(() => expect(groupCalls().at(-1)).not.toHaveProperty('tiendas'));
    expect(groupCalls().at(-1).familias).toBe(true);
    expect(screen.getByRole('table', { name: /agrupadas/ })).toBeInTheDocument();
  });

  it('keeps the tree on screen when /items fails, and says so above it', async () => {
    const user = userEvent.setup();
    await tree();
    // A later /items failure (the facets of a changed filter) must not take the tree away.
    publicacionesMlAPI.items.mockRejectedValueOnce(httpError(503));
    await user.click(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Pausadas/ }));
    expect(await screen.findByText(/La consulta tardó demasiado/)).toBeInTheDocument();
    expect(screen.getByRole('table', { name: /agrupadas/ })).toBeInTheDocument();
    expect(screen.getByText('EPSON')).toBeInTheDocument();
  });

  describe('the dimension picker', () => {
    const picker = () => screen.queryByRole('group', { name: 'Agrupar por' });

    it('shows only in the tree, with the dimensions /groups takes, marca by default', async () => {
      const user = userEvent.setup();
      await page();
      expect(picker()).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'Agrupado' }));
      await screen.findByText('EPSON');
      const options = within(picker()).getAllByRole('button');
      expect(options.map((button) => button.textContent)).toEqual(['Marca', 'Categoría', 'Subcategoría', 'Tienda', 'PM']);
      expect(within(picker()).getByRole('button', { name: 'Marca' })).toHaveAttribute('aria-pressed', 'true');
    });

    it('changing it asks /groups again with the dimension and starts the tree over, collapsed', async () => {
      const user = userEvent.setup();
      await tree();
      await user.click(screen.getByRole('button', { name: /Abrir EPSON/ }));
      await waitFor(() => expect(groupCalls().some((params) => params.path)).toBe(true));
      publicacionesMlAPI.groups.mockResolvedValue({
        data: groupsResponse('categoria', [
          { kind: 'categoria', key: 'REDES', label: 'REDES', count: 4, leaf: false, params: { categorias: 'REDES' } },
        ]),
      });
      await user.click(within(picker()).getByRole('button', { name: 'Categoría' }));
      expect(await screen.findByText('REDES')).toBeInTheDocument();
      expect(groupCalls().at(-1)).toEqual({ dimension: 'categoria', familias: false, limit: 100, offset: 0 });
      expect(screen.queryByText('EPSON')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Abrir REDES/ })).toHaveAttribute('aria-expanded', 'false');
      expect(within(picker()).getByRole('button', { name: 'Categoría' })).toHaveAttribute('aria-pressed', 'true');
    });

    it('names the first column after the levels of the dimension, down to the publication', async () => {
      await tree();
      expect(
        screen.getByRole('columnheader', { name: /Marca › Categoría › Subcategoría › Producto › Publicación/ }),
      ).toBeInTheDocument();
    });

    it('names the family level too when families are on', async () => {
      await tree('/ml-publicaciones?vista=agrupado&familias=1');
      expect(
        screen.getByRole('columnheader', { name: /Producto › Familia › Publicación/ }),
      ).toBeInTheDocument();
    });

    it('reads the dimension from the URL and shows the subcategories by their backend title', async () => {
      publicacionesMlAPI.groups.mockResolvedValue({
        data: groupsResponse('subcategoria_categoria', [
          { kind: 'subcategoria_categoria', key: '12|REDES', label: 'Switches · REDES', count: 3, leaf: false, params: { subcategorias: '12' } },
        ]),
      });
      renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado&agrupar=subcategoria'] });
      expect(await screen.findByText('Switches · REDES')).toBeInTheDocument();
      expect(groupCalls()[0].dimension).toBe('subcategoria');
      expect(screen.getByRole('columnheader', { name: /^Subcategoría › Producto/ })).toBeInTheDocument();
      // The node's second line: its level, then its count ("Subcategoría · 2 publicaciones").
      expect(screen.getByText(/^Subcategoría · /, { selector: 'span' })).toBeInTheDocument();
    });

    it('groups by tienda: the stores on top, tagged Tienda, and the header starts at the store', async () => {
      publicacionesMlAPI.groups.mockResolvedValue({
        data: groupsResponse('tienda', [
          { kind: 'tienda', key: 'c:GAUSS', label: 'GAUSS', count: 5, leaf: false, params: { tiendas: '57997,61000' } },
          { kind: 'tienda', key: '__none__', label: 'Sin tienda', count: 2, leaf: false, params: { tiendas: 'none' } },
        ]),
      });
      renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado&agrupar=tienda'] });
      expect(await screen.findByText('GAUSS')).toBeInTheDocument();
      expect(groupCalls()[0].dimension).toBe('tienda');
      expect(
        screen.getByRole('columnheader', { name: /^Tienda › Marca › Categoría › Subcategoría › Producto › Publicación/ }),
      ).toBeInTheDocument();
      expect(screen.getAllByText(/^Tienda · /, { selector: 'span' })).toHaveLength(2);
    });

    it('groups by PM: the PMs on top, tagged PM, and the header starts at the PM', async () => {
      publicacionesMlAPI.groups.mockResolvedValue({
        data: groupsResponse('pm', [
          { kind: 'pm', key: '7', label: 'Ana Pérez', count: 5, leaf: false, params: { pm_grupo: '7' } },
          { kind: 'pm', key: '__none__', label: 'Sin PM', count: 2, leaf: false, params: { pm_grupo: '__none__' } },
        ]),
      });
      renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado&agrupar=pm&familias=1'] });
      expect(await screen.findByText('Ana Pérez')).toBeInTheDocument();
      expect(groupCalls()[0]).toMatchObject({ dimension: 'pm', familias: true });
      expect(
        screen.getByRole('columnheader', { name: /^PM › Marca › Categoría › Subcategoría › Producto › Familia › Publicación/ }),
      ).toBeInTheDocument();
      expect(screen.getAllByText(/^PM · /, { selector: 'span' })).toHaveLength(2);
    });

    it('keeps the family toggle working under another dimension', async () => {
      await tree('/ml-publicaciones?vista=agrupado&agrupar=categoria&familias=1');
      expect(groupCalls()[0]).toMatchObject({ dimension: 'categoria', familias: true });
    });
  });

  it('says the store is empty, like the list', async () => {
    respond({ ...ITEMS_RESPONSE, facets: FACETS, data_state: { ...DATA_STATE_OK, store_empty: true } });
    publicacionesMlAPI.groups.mockResolvedValue({ data: groupsResponse('marca', []) });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    expect(await screen.findByText('Todavía no hay publicaciones sincronizadas')).toBeInTheDocument();
  });
});

describe('the KPI strip (publicaciones-ml-vista P12b)', () => {
  const kpiCalls = () => publicacionesMlAPI.kpis.mock.calls;
  const kpiParams = () => kpiCalls().at(-1)[0];
  const strip = () => screen.findByRole('region', { name: 'Indicadores de las publicaciones' });

  it('asks /view/kpis for the list filters and the default 30-day period, never the paging or sort', async () => {
    await page('/ml-publicaciones?estado=active&orden=precio&dir=asc&pagina=2');
    const region = await strip();
    expect(kpiParams()).toEqual({ estado: 'active', periodo: 30 });
    expect(kpiCalls()[0][1].signal).toBeInstanceOf(AbortSignal);
    expect(within(region).getByText('Unidades vendidas')).toBeInTheDocument();
    expect(within(region).getByText('1.240')).toBeInTheDocument();
    expect(within(region).getByRole('button', { name: '30 días' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('renders no strip, and asks for nothing, without ml_metricas.ver; the table still renders (S34.2)', async () => {
    canSeeKpis = false;
    await page();
    expect(screen.queryByRole('region', { name: 'Indicadores de las publicaciones' })).not.toBeInTheDocument();
    expect(kpiCalls()).toHaveLength(0);
  });

  it('shows the profit tiles only with ver_ganancia', async () => {
    await page();
    const region = await strip();
    expect(within(region).queryByText('Total Gauss')).not.toBeInTheDocument();
    expect(within(region).queryByText('Markup promedio')).not.toBeInTheDocument();
  });

  it('shows Total Gauss and markup with ver_ganancia', async () => {
    canSeeMargin = true;
    publicacionesMlAPI.kpis.mockResolvedValue({ data: KPIS_RESPONSE_MARGIN });
    await page();
    const region = await strip();
    expect(await within(region).findByText('Total Gauss')).toBeInTheDocument();
    expect(within(region).getByText('Markup promedio')).toBeInTheDocument();
  });

  it('changing the period asks only the strip again, never the rows (S32.2)', async () => {
    const user = userEvent.setup();
    await page();
    const rowCalls = calls().length;
    await user.click(within(await strip()).getByRole('button', { name: '7 días' }));
    await waitFor(() => expect(kpiParams().periodo).toBe(7));
    expect(calls()).toHaveLength(rowCalls);
  });

  it('aborts the stale strip request when the filters change', async () => {
    const user = userEvent.setup();
    await page();
    await strip();
    const firstSignal = kpiCalls()[0][1].signal;
    await user.click(within(screen.getByRole('group', { name: 'Filtrar por estado' })).getByRole('button', { name: /Pausadas/ }));
    await waitFor(() => expect(kpiParams().estado).toBe('paused'));
    expect(firstSignal.aborted).toBe(true);
  });

  it('a slow strip (503) shows a strip-level error and leaves the table intact', async () => {
    publicacionesMlAPI.kpis.mockRejectedValue(httpError(503));
    await page();
    expect(await screen.findByText(/Los KPIs tardaron demasiado/)).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Publicaciones de Mercado Libre' })).toBeInTheDocument();
    expect(screen.getByText('MLA1100000001')).toBeInTheDocument();
  });

  it('with a markup filter, keeps the KPIs, warns they ignore it, and sends no markup param', async () => {
    canSeeMargin = true;
    publicacionesMlAPI.kpis.mockResolvedValue({ data: KPIS_RESPONSE_MARGIN });
    await page('/ml-publicaciones?markup_neg=1&markup_min=5');
    const region = await strip();
    expect(within(region).getByText('Los KPIs no aplican el filtro de markup')).toBeInTheDocument();
    expect(await within(region).findByText('Unidades vendidas')).toBeInTheDocument();
    for (const [params] of kpiCalls()) {
      expect(Object.keys(params).filter((key) => key.startsWith('markup_'))).toEqual([]);
    }
    expect(lastParams().markup_neg).toBe(true);
  });

  it('shows no markup notice without a markup filter', async () => {
    canSeeMargin = true;
    await page();
    await strip();
    expect(screen.queryByText(/no aplican el filtro de markup/)).not.toBeInTheDocument();
  });
});

describe('the Producto view', () => {
  const productCalls = () => publicacionesMlAPI.products.mock.calls.map(([params]) => params);
  const products = async (entry = '/ml-publicaciones?vista=producto') => {
    renderWithRouter(<PublicacionesML />, { initialEntries: [entry] });
    await screen.findByText('Router Archer AX55');
  };

  beforeEach(() => {
    publicacionesMlAPI.products.mockReset();
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(undefined, { total: 120 }) });
  });

  it('offers the views in Métricas ML order: Producto, Publicaciones, Precios, Agrupado', async () => {
    denied = new Set(['ml_publicaciones.ver_auditoria_stock']);
    await page();
    const views = within(screen.getByRole('group', { name: 'Vista' })).getAllByRole('button');
    expect(views.map((button) => button.textContent)).toEqual(['Producto', 'Publicaciones', 'Precios', 'Agrupado']);
    expect(screen.getByRole('button', { name: 'Publicaciones' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('has no Auditoría de stock view even with its permission: it moved to Métricas ML (metricas-auditoria S2)', async () => {
    denied = new Set();
    await page();
    const views = within(screen.getByRole('group', { name: 'Vista' })).getAllByRole('button');
    expect(views.map((button) => button.textContent)).toEqual(['Producto', 'Publicaciones', 'Precios', 'Agrupado']);
  });

  it('without the audit permission an old vista=auditoria link stays on Publicaciones ML', async () => {
    denied = new Set(['ml_publicaciones.ver_auditoria_stock']);
    function Landed() {
      const { pathname, search } = useLocation();
      return <p>{`landed ${pathname}${search}`}</p>;
    }
    const before = publicacionesMlAPI.items.mock.calls.length;
    render(
      <MemoryRouter initialEntries={['/publicaciones-ml?vista=auditoria&q=l3250']}>
        <Routes>
          <Route path="/publicaciones-ml" element={<PublicacionesML />} />
          <Route path="/auditoria-stock" element={<Landed />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => expect(publicacionesMlAPI.items.mock.calls.length).toBeGreaterThan(before));
    expect(screen.queryByText(/^landed/)).toBeNull();
  });

  it('sends an old vista=auditoria link to Auditoría de stock with its filters, even with Métricas ML too', async () => {
    denied = new Set(); // both the audit's and Métricas ML's permissions
    function Landed() {
      const { pathname, search } = useLocation();
      return <p>{`landed ${pathname}${search}`}</p>;
    }
    const before = publicacionesMlAPI.items.mock.calls.length;
    render(
      <MemoryRouter initialEntries={['/publicaciones-ml?vista=auditoria&q=l3250&marcas=EPSON,HP&pms=7&nivel=producto']}>
        <Routes>
          <Route path="/publicaciones-ml" element={<PublicacionesML />} />
          <Route path="/metricas-ml" element={<Landed />} />
          <Route path="/auditoria-stock" element={<Landed />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText('landed /auditoria-stock?q=l3250&marcas=EPSON%2CHP&pms=7')).toBeInTheDocument();
    expect(publicacionesMlAPI.items.mock.calls).toHaveLength(before); // the old screen never asked
  });

  it('shows the products for vista=producto, by Facturado 30D, the page in the URL', async () => {
    await products('/ml-publicaciones?vista=producto&estado=active&pagina=2');
    expect(productCalls()).toEqual([{ estado: 'active', orden: 'facturado_30d', dir: 'desc', limit: 50, offset: 50 }]);
    expect(screen.getByRole('table', { name: /por producto/ })).toBeInTheDocument();
    expect(screen.getByText(/de 120 productos/)).toBeInTheDocument();
  });

  it("asks the listed products' prearmadas once, as Productos does beside each product", async () => {
    await products();
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/prearmados/stats/batch', { items: [{ item_id: 4101 }, { item_id: 4102 }] }, undefined),
    );
  });

  it('asks /items only for the state and the facet counts', async () => {
    await products();
    await waitFor(() => expect(publicacionesMlAPI.items).toHaveBeenCalled());
    expect(lastParams()).toEqual({ limit: 1, offset: 0 });
    await waitFor(() => expect(facetCalls()).toHaveLength(1));
  });

  it('switches to it from the header, in the URL', async () => {
    const user = userEvent.setup();
    await page();
    await user.click(screen.getByRole('button', { name: 'Producto' }));
    await screen.findByText('Router Archer AX55');
    expect(screen.queryByText('MLA1100000001')).not.toBeInTheDocument();
  });

  it('sorts the products from a figure header', async () => {
    const user = userEvent.setup();
    await products();
    await user.click(screen.getByRole('button', { name: /^7D/ }));
    await waitFor(() => expect(productCalls().at(-1)).toMatchObject({ orden: 'unidades_7d', dir: 'desc' }));
  });

  it('Shift+click combines the figures of the products', async () => {
    await products();
    fireEvent.click(screen.getByRole('button', { name: /^7D/ }), { shiftKey: true });
    await waitFor(() =>
      expect(productCalls().at(-1)).toMatchObject({ orden: 'facturado_30d,unidades_7d', dir: 'desc,desc' }),
    );
  });

  it('opens a publication of a product in the side panel, as the list does', async () => {
    publicacionesMlAPI.detail.mockReturnValue(new Promise(() => {}));
    const user = userEvent.setup();
    await products();
    await user.click(screen.getByRole('button', { name: /Abrir Router Archer AX55/ }));
    await user.click(await screen.findByText('MLA1100000001'));
    expect(await screen.findByRole('complementary', { name: 'Detalle de la publicación' })).toBeInTheDocument();
  });

  it('does not offer the markup filters it does not apply', async () => {
    canSeeMargin = true;
    await products('/ml-publicaciones?vista=producto&markup_neg=1');
    expect(filterLabel('Markup')).not.toBeInTheDocument();
    expect(productCalls()[0]).not.toHaveProperty('markup_neg');
  });
});

describe('the product panel', () => {
  const productPanel = () => screen.queryByRole('complementary', { name: 'Detalle del producto' });
  const publicationPanel = () => screen.queryByRole('complementary', { name: 'Detalle de la publicación' });
  const products = async (entry = '/ml-publicaciones?vista=producto') => {
    renderWithRouter(<PublicacionesML />, { initialEntries: [entry] });
    await within(await screen.findByRole('table', { name: /por producto/ })).findByText('Router Archer AX55');
  };
  const rowOf = (text) => within(screen.getByRole('table', { name: /por producto/ })).getByText(text).closest('tr');

  beforeEach(() => {
    publicacionesMlAPI.products.mockReset();
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(undefined, { total: 120 }) });
  });

  it('a click on a product opens its panel, highlights its row and does not expand it', async () => {
    const user = userEvent.setup();
    await products();
    await user.click(rowOf('Router Archer AX55'));
    const opened = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    expect(await within(opened).findByRole('heading', { name: 'Router Archer AX55' })).toBeInTheDocument();
    expect(publicacionesMlAPI.products).toHaveBeenCalledWith(expect.objectContaining({ producto: '4101', limit: 1 }));
    expect(screen.getByRole('button', { name: /Abrir Router Archer AX55/ })).toHaveAttribute('aria-expanded', 'false');
    expect(rowOf('Router Archer AX55')).toHaveAttribute('aria-current', 'true');
    expect(publicationPanel()).not.toBeInTheDocument();
  });

  it('a publication of the panel opens its own panel, which goes back to the product', async () => {
    const user = userEvent.setup();
    await products('/ml-publicaciones?vista=producto&prod=4101');
    const opened = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    // The panel opens on Precios; its publications are under Resumen.
    await user.click(await within(opened).findByRole('tab', { name: 'Resumen' }));
    await user.click(await within(opened).findByRole('button', { name: 'Abrir MLA1100000001' }));

    const detail = await screen.findByRole('complementary', { name: 'Detalle de la publicación' });
    expect(productPanel()).not.toBeInTheDocument();
    await user.click(within(detail).getByRole('button', { name: 'Volver a Router Archer AX55' }));

    const back = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    expect(publicationPanel()).not.toBeInTheDocument();
    // Back where the operator was: Resumen, to open the next publication without another click.
    expect(await within(back).findByRole('tab', { name: 'Resumen' })).toHaveAttribute('aria-selected', 'true');
  });

  it("with a color filter on another team's layer, the panel asks its product on the list's own layer", async () => {
    await products('/ml-publicaciones?vista=producto&prod=4101&colores=rojo&equipo=99');
    await screen.findByRole('complementary', { name: 'Detalle del producto' });
    await waitFor(() => expect(publicacionesMlAPI.products).toHaveBeenCalledWith(expect.objectContaining({ producto: '4101' })));
    const sent = publicacionesMlAPI.products.mock.calls.map(([params]) => params);
    expect(sent.map((params) => params.equipo_id)).not.toContain('99');
    expect(sent.every((params) => params.colores === 'rojo')).toBe(true);
  });

  it('a publication opened from the list has no way back to a product', async () => {
    const user = userEvent.setup();
    await products();
    await user.click(screen.getByRole('button', { name: /Abrir Router Archer AX55/ }));
    await user.click(await screen.findByText('MLA1100000001'));
    const detail = await screen.findByRole('complementary', { name: 'Detalle de la publicación' });
    expect(within(detail).queryByRole('button', { name: /^Volver/ })).not.toBeInTheDocument();
  });

  it('closing it clears the product', async () => {
    const user = userEvent.setup();
    await products('/ml-publicaciones?vista=producto&prod=4101');
    const opened = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    await user.click(within(opened).getByRole('button', { name: 'Cerrar panel' }));
    await waitFor(() => expect(productPanel()).not.toBeInTheDocument());
    expect(rowOf('Router Archer AX55')).not.toHaveAttribute('aria-current');
  });

  it('a filter change closes it', async () => {
    const user = userEvent.setup();
    await products('/ml-publicaciones?vista=producto&prod=4101');
    await screen.findByRole('complementary', { name: 'Detalle del producto' });
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await user.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(productPanel()).not.toBeInTheDocument());
  });

  // The tab "Volver" restores is only for the trip to one of its publications and back.
  it('closed and opened again, it opens on Precios, not on the tab it was closed on', async () => {
    const user = userEvent.setup();
    await products('/ml-publicaciones?vista=producto&prod=4101');
    const opened = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    await user.click(await within(opened).findByRole('tab', { name: 'Resumen' }));
    await user.click(within(opened).getByRole('button', { name: 'Cerrar panel' }));
    await waitFor(() => expect(productPanel()).not.toBeInTheDocument());
    await user.click(rowOf('Router Archer AX55'));
    const again = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    expect(await within(again).findByRole('tab', { name: 'Precios' })).toHaveAttribute('aria-selected', 'true');
  });

  it('closed by a filter change and opened again, it opens on Precios', async () => {
    const user = userEvent.setup();
    await products('/ml-publicaciones?vista=producto&prod=4101');
    const opened = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    await user.click(await within(opened).findByRole('tab', { name: 'Resumen' }));
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await user.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(productPanel()).not.toBeInTheDocument());
    await user.click(await screen.findByText('Router Archer AX55'));
    const again = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    expect(await within(again).findByRole('tab', { name: 'Precios' })).toHaveAttribute('aria-selected', 'true');
  });

  it('the Agrupado view still opens its nodes on a click, with no product panel', async () => {
    const user = userEvent.setup();
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await user.click(await screen.findByText('EPSON'));
    await waitFor(() => expect(screen.getByRole('button', { name: /Cerrar EPSON/ })).toBeInTheDocument());
    expect(productPanel()).not.toBeInTheDocument();
  });
});

describe('the product filters (Marca, Categoría, Subcategoría, PM)', () => {
  const URL_FILTERS = 'marcas=TP%252CLINK&categorias=REDES&subcategorias=12&pms=7';
  const SENT = { marcas: 'TP%2CLINK', categorias: 'REDES', subcategorias: '12', pms: '7' };

  beforeEach(() => {
    publicacionesMlAPI.products.mockReset();
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(undefined, { total: 120 }) });
  });

  it.each([
    ['Publicaciones', '/ml-publicaciones', 'MLA1100000001'],
    ['Producto', '/ml-publicaciones?vista=producto', 'Router Archer AX55'],
    ['Agrupado', '/ml-publicaciones?vista=agrupado', 'EPSON'],
  ])('are offered under "Producto" in the %s view', async (_view, entry, ready) => {
    renderWithRouter(<PublicacionesML />, { initialEntries: [entry] });
    await screen.findByText(ready);
    const card = screen.getByRole('region', { name: 'Filtros' });
    expect(within(card).getByText('Producto', { selector: 'span' })).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Subcategoría' })).toBeInTheDocument();
  });

  it('reach /items from the URL', async () => {
    await page(`/ml-publicaciones?${URL_FILTERS}`);
    expect(lastParams()).toMatchObject(SENT);
  });

  it('reach /products in the Producto view', async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: [`/ml-publicaciones?vista=producto&${URL_FILTERS}`] });
    await screen.findByText('Router Archer AX55');
    expect(publicacionesMlAPI.products.mock.calls[0][0]).toMatchObject(SENT);
  });

  it('reach /groups in the Agrupado view', async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: [`/ml-publicaciones?vista=agrupado&${URL_FILTERS}`] });
    await screen.findByText('EPSON');
    expect(publicacionesMlAPI.groups.mock.calls[0][0]).toMatchObject(SENT);
  });

  it('a picked brand filters the list and goes back to page 1', async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?pagina=2');
    await user.click(screen.getByRole('button', { name: 'Marca' }));
    await user.click(await screen.findByLabelText('TP,LINK'));
    await waitFor(() => expect(lastParams().marcas).toBe('TP%2CLINK'));
    expect(lastParams().offset).toBe(0);
  });

  it('show a chip per active value, and "Limpiar filtros" clears them too', async () => {
    const user = userEvent.setup();
    await page(`/ml-publicaciones?${URL_FILTERS}`);
    expect(screen.getByRole('button', { name: 'Quitar Marca: TP,LINK' })).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Quitar PM: Ana' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Limpiar filtros/ }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('marcas'));
    expect(lastParams()).not.toHaveProperty('pms');
  });
});

describe('bulk actions over products (S6)', () => {
  // Each publication checks itself, not its product (seleccion-por-publicacion S1); a product row checks its product.
  const pick = (mla) => screen.getByRole('checkbox', { name: `Seleccionar la publicación ${mla}` });
  const pickProduct = (label) => screen.getByRole('checkbox', { name: `Seleccionar el producto ${label}` });

  it('asks the products of the filter and shows their count', async () => {
    await page('/ml-publicaciones?estado=active');
    expect(await screen.findByRole('button', { name: 'Acciones masivas (2 productos)' })).toBeEnabled();
    expect(publicacionesMlAPI.productIds.mock.calls.at(-1)[0]).toEqual({ estado: 'active' });
  });

  // Two publications of product 4101 (MLA1100000001 and MLA1100000009), one of 4102, one without a product.
  const SAME_PRODUCT = () =>
    respond({
      ...ITEMS_RESPONSE,
      items: [ITEMS[0], ITEMS[1], { ...ITEMS[0], item_id: 'MLA1100000009' }, ITEMS[3]],
      total: 4,
    });

  it('checking a publication checks only that publication, not the other one of its product (S1)', async () => {
    SAME_PRODUCT();
    await page();
    await userEvent.click(pick('MLA1100000001'));
    expect(pick('MLA1100000001')).toBeChecked();
    expect(pick('MLA1100000009')).not.toBeChecked();
    // Prices stay per product: the checked publications resolve to their linked products (S5).
    expect(await screen.findByRole('button', { name: 'Acciones masivas (1 producto de 1 publicación marcada)' })).toBeEnabled();
    await userEvent.click(pick('MLA1100000009'));
    expect(await screen.findByRole('button', { name: 'Acciones masivas (1 producto de 2 publicaciones marcadas)' })).toBeEnabled();
  });

  it('pausing with one publication checked sends that publication only, not the other one of its product (S2)', async () => {
    SAME_PRODUCT();
    publicacionesMlAPI.statusItemIdsChecked.mockResolvedValue({ data: { item_ids: ['MLA1100000001'], count: 1, no_aplican: 0 } });
    publicacionesMlAPI.statusBulk.mockResolvedValue({ data: { results: [{ item_id: 'MLA1100000001', status: 'submitted', message: null }] } });
    await page();
    const user = userEvent.setup();
    await user.click(pick('MLA1100000001'));
    await user.click(screen.getByRole('button', { name: 'Pausar / activar' }));
    await user.click(screen.getByRole('menuitem', { name: 'Pausar la marcada' }));
    await user.click(await screen.findByRole('button', { name: 'Confirmar' }));
    await waitFor(() => expect(publicacionesMlAPI.statusBulk).toHaveBeenCalled());
    expect(publicacionesMlAPI.statusItemIdsChecked).toHaveBeenCalledWith({ target: 'paused', item_ids: ['MLA1100000001'], producto_ids: [] });
    expect(publicacionesMlAPI.statusItemIds).not.toHaveBeenCalled();
    expect(publicacionesMlAPI.statusBulk.mock.calls).toEqual([[{ status: 'paused', item_ids: ['MLA1100000001'] }]]);
  });

  it('a publication with no product can be checked; the price actions say it has none and can clear it', async () => {
    SAME_PRODUCT();
    await page();
    const user = userEvent.setup();
    await user.click(pick('MLA1100000004'));
    expect(pick('MLA1100000004')).toBeChecked();
    // Never the filter's products: it opens on a panel that says why and offers to clear the selection.
    await user.click(await screen.findByRole('button', { name: 'Acciones masivas (0 productos de 1 publicación marcada)' }));
    expect(screen.getByText('Las publicaciones marcadas no tienen producto vinculado.')).toBeInTheDocument();
    // Price actions need a product; hay-mejores exclude/include/criterios act on publications and stay enabled.
    const menuItems = screen.getAllByRole('menuitem');
    const hayMejores = menuItems.filter((el) => /hay mejores/i.test(el.textContent ?? ''));
    const pricing = menuItems.filter((el) => !/hay mejores/i.test(el.textContent ?? ''));
    expect(hayMejores.length).toBe(3);
    for (const item of pricing) expect(item).toBeDisabled();
    for (const item of hayMejores) expect(item).toBeEnabled();
    await user.click(screen.getByRole('button', { name: /Limpiar selección/ }));
    expect(pick('MLA1100000004')).not.toBeChecked();
    expect(await screen.findByRole('button', { name: 'Acciones masivas (2 productos)' })).toBeEnabled();
  });

  it('in the Agrupado tree a checked publication counts with its product, never as the whole filter', async () => {
    const user = userEvent.setup();
    publicacionesMlAPI.groups.mockResolvedValue({
      data: groupsResponse('producto', [
        { kind: 'producto', key: '9', label: 'Router Z', count: 1, leaf: true, params: { producto: '9' } },
      ]),
    });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await user.click(await screen.findByRole('button', { name: /Abrir Router Z/ }));
    await user.click(await screen.findByRole('checkbox', { name: 'Seleccionar la publicación MLA1100000001' }));
    expect(await screen.findByRole('button', { name: 'Acciones masivas (1 producto de 1 publicación marcada)' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Pintar 1 publicación' })).toBeInTheDocument(); // paint is per row (S3)
  });

  it('a filter that hides the checked row keeps exactly it and does not fall back to the filter', async () => {
    SAME_PRODUCT();
    publicacionesMlAPI.statusItemIdsChecked.mockResolvedValue({ data: { item_ids: ['MLA1100000001'], count: 1, no_aplican: 0 } });
    publicacionesMlAPI.statusBulk.mockResolvedValue({ data: { results: [{ item_id: 'MLA1100000001', status: 'submitted', message: null }] } });
    await page();
    const user = userEvent.setup();
    await user.click(pick('MLA1100000001'));
    respond({ ...ITEMS_RESPONSE, items: [ITEMS[1]], total: 1 });
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await user.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(lastParams().estado).toBe('active'));
    await waitFor(() => expect(screen.queryByRole('checkbox', { name: 'Seleccionar la publicación MLA1100000001' })).toBeNull());
    await user.click(screen.getByRole('button', { name: 'Pausar / activar' }));
    await user.click(screen.getByRole('menuitem', { name: 'Pausar la marcada' }));
    await user.click(await screen.findByRole('button', { name: 'Confirmar' }));
    await waitFor(() => expect(publicacionesMlAPI.statusBulk).toHaveBeenCalled());
    expect(publicacionesMlAPI.statusItemIdsChecked.mock.calls).toEqual([[{ target: 'paused', item_ids: ['MLA1100000001'], producto_ids: [] }]]);
    expect(publicacionesMlAPI.statusItemIds).not.toHaveBeenCalled();
    expect(publicacionesMlAPI.statusBulk.mock.calls).toEqual([[{ status: 'paused', item_ids: ['MLA1100000001'] }]]);
  });

  it('unchecking everything goes back to the filter label and the GET, never a POST with nothing', async () => {
    SAME_PRODUCT();
    publicacionesMlAPI.statusItemIds.mockResolvedValue({ data: { item_ids: [], count: 0, no_aplican: 0 } });
    await page();
    const user = userEvent.setup();
    await user.click(pick('MLA1100000001'));
    await user.click(pick('MLA1100000001'));
    await user.click(screen.getByRole('button', { name: 'Pausar / activar' }));
    await user.click(screen.getByRole('menuitem', { name: 'Pausar las del filtro' }));
    await waitFor(() => expect(publicacionesMlAPI.statusItemIds).toHaveBeenCalled());
    expect(publicacionesMlAPI.statusItemIdsChecked).not.toHaveBeenCalled();
    expect(publicacionesMlAPI.statusBulk).not.toHaveBeenCalled();
  });

  it('a publication checked in the Agrupado tree is sent alone, without its product', async () => {
    const user = userEvent.setup();
    publicacionesMlAPI.statusItemIdsChecked.mockResolvedValue({ data: { item_ids: [], count: 0, no_aplican: 1 } });
    publicacionesMlAPI.groups.mockResolvedValue({
      data: groupsResponse('producto', [
        { kind: 'producto', key: '9', label: 'Router Z', count: 1, leaf: true, params: { producto: '9' } },
      ]),
    });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await user.click(await screen.findByRole('button', { name: /Abrir Router Z/ }));
    await user.click(await screen.findByRole('checkbox', { name: 'Seleccionar la publicación MLA1100000001' }));
    await user.click(screen.getByRole('button', { name: 'Pausar / activar' }));
    await user.click(screen.getByRole('menuitem', { name: 'Pausar la marcada' }));
    await waitFor(() => expect(publicacionesMlAPI.statusItemIdsChecked).toHaveBeenCalled());
    expect(publicacionesMlAPI.statusItemIdsChecked.mock.calls).toEqual([[{ target: 'paused', item_ids: ['MLA1100000001'], producto_ids: [] }]]);
  });

  // S12d: as in Productos, the selection outlives the list it was picked from.
  it('a filter change keeps the checked publications', async () => {
    await page();
    await userEvent.click(pick('MLA1100000001'));
    await screen.findByRole('button', { name: 'Acciones masivas (1 producto de 1 publicación marcada)' });
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(lastParams().estado).toBe('active'));
    expect(screen.getByRole('button', { name: 'Acciones masivas (1 producto de 1 publicación marcada)' })).toBeInTheDocument();
    expect(pick('MLA1100000001')).toBeChecked();
  });

  // Four publications: the range covers the ones in between, whatever their product.
  const FOUR = () =>
    respond({
      ...ITEMS_RESPONSE,
      items: [
        ITEMS[0],
        { ...ITEMS[3], item_id: 'MLA1100000007' },
        { ...ITEMS[1], item_id: 'MLA1100000008' },
        { ...ITEMS[0], item_id: 'MLA1100000009', link: { ...ITEMS[0].link, producto_item_id: 4109 } },
      ],
      total: 4,
    });

  it('Shift+click checks every publication between the last one checked and this one, as in Productos', async () => {
    FOUR();
    await page();
    const user = userEvent.setup();
    await user.click(pick('MLA1100000001'));
    await user.keyboard('{Shift>}');
    await user.click(pick('MLA1100000009'));
    await user.keyboard('{/Shift}');
    expect(await screen.findByRole('button', { name: 'Acciones masivas (3 productos de 4 publicaciones marcadas)' })).toBeEnabled();
    expect(pick('MLA1100000007')).toBeChecked();
    expect(pick('MLA1100000008')).toBeChecked();
  });

  it("the title header's checkbox checks the page's rows, and unchecks them when they all are", async () => {
    FOUR();
    await page();
    const all = screen.getByRole('checkbox', { name: 'Seleccionar las filas de la página' });
    await userEvent.click(all);
    expect(await screen.findByRole('button', { name: 'Acciones masivas (3 productos de 4 publicaciones marcadas)' })).toBeEnabled();
    expect(all).toBeChecked();
    await userEvent.click(all);
    expect(await screen.findByRole('button', { name: 'Acciones masivas (2 productos)' })).toBeEnabled();
    expect(pick('MLA1100000001')).not.toBeChecked();
  });

  it('Shift+Down checks the publication of the row it moves to', async () => {
    FOUR();
    await page();
    const user = userEvent.setup();
    await user.click(pick('MLA1100000001'));
    pick('MLA1100000001').closest('tr').focus();
    await user.keyboard('{Shift>}{ArrowDown}{ArrowDown}{/Shift}');
    expect(await screen.findByRole('button', { name: 'Acciones masivas (2 productos de 3 publicaciones marcadas)' })).toBeEnabled();
    expect(pick('MLA1100000007')).toBeChecked();
    expect(pick('MLA1100000008')).toBeChecked();
  });

  const productView = async () => {
    publicacionesMlAPI.products.mockReset();
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(undefined, { total: 120 }) });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto'] });
    await screen.findByText('Router Archer AX55');
  };

  it('in the Producto view a digit on the "Sin producto" row paints nothing and says how to paint those (S3)', async () => {
    publicacionesMlAPI.paintColors.mockClear();
    api.patch.mockClear();
    const user = userEvent.setup();
    await productView();
    pickProduct('Sin producto').closest('tr').focus();
    await user.keyboard('1');
    expect(await screen.findByText('Las publicaciones sin producto se pintan de a una: abrí la fila')).toBeInTheDocument();
    expect(publicacionesMlAPI.paintColors).not.toHaveBeenCalled();
    expect(api.patch).not.toHaveBeenCalled();
  });

  it('in the Producto view a digit on a product row paints its product, not its publications (S4)', async () => {
    publicacionesMlAPI.paintColors.mockClear();
    api.patch.mockClear();
    api.patch.mockResolvedValue({ data: {} });
    const user = userEvent.setup();
    await productView();
    pickProduct('Router Archer AX55').closest('tr').focus();
    await user.keyboard('1');
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/productos/4101/color', { color: 'rojo' }, { params: {} }));
    expect(publicacionesMlAPI.paintColors).not.toHaveBeenCalled();
  });

  it('in the Producto view a digit on an open product\'s "Ver más" row paints nothing', async () => {
    publicacionesMlAPI.paintColors.mockClear();
    api.patch.mockClear();
    const user = userEvent.setup();
    await productView();
    await user.click(screen.getByRole('button', { name: /Abrir Router Archer AX55/ }));
    (await screen.findByRole('button', { name: /^Ver más/ })).closest('tr').focus();
    await user.keyboard('1');
    expect(publicacionesMlAPI.paintColors).not.toHaveBeenCalled();
    expect(api.patch).not.toHaveBeenCalled();
  });

  it('in the Producto view a publication of an open product repaints when someone paints it on its own (S3)', async () => {
    const user = userEvent.setup();
    await productView();
    await user.click(screen.getByRole('button', { name: /Abrir Router Archer AX55/ }));
    const row = () => pick('MLA1100000001').closest('tr');
    await waitFor(() => expect(row()).not.toHaveAttribute('data-tone'));
    act(() => sse.own({ data: { is_global: true, equipo_id: 1, item_ids: ['MLA1100000001'], color: 'rojo' } }));
    expect(row()).toHaveAttribute('data-tone');
    expect(pick('MLA1100000002').closest('tr')).not.toHaveAttribute('data-tone');
  });

  it('in the Producto view a product row checks the product; "Sin producto" cannot be checked (S4)', async () => {
    await productView();
    await userEvent.click(pickProduct('Router Archer AX55'));
    expect(await screen.findByRole('button', { name: 'Acciones masivas (1 producto seleccionado)' })).toBeEnabled();
    expect(pickProduct('Sin producto')).toBeDisabled();
  });

  it('in the Producto view pausing a checked product row sends its product, no publication of it (S2, S4)', async () => {
    const user = userEvent.setup();
    await productView();
    await user.click(pickProduct('Router Archer AX55'));
    await user.click(screen.getByRole('button', { name: 'Pausar / activar' }));
    await user.click(screen.getByRole('menuitem', { name: 'Pausar las de 1 fila marcada' }));
    await screen.findByRole('region', { name: 'Pausar o activar publicaciones' });
    const [body] = publicacionesMlAPI.statusItemIdsChecked.mock.calls.at(-1);
    expect(body).toEqual({ target: 'paused', item_ids: [], producto_ids: [4101] });
  });

  it('in the Producto view a publication inside an expanded product checks only itself (S4)', async () => {
    const user = userEvent.setup();
    await productView();
    await user.click(screen.getByRole('button', { name: /Abrir Router Archer AX55/ }));
    await user.click(await screen.findByRole('checkbox', { name: 'Seleccionar la publicación MLA1100000001' }));
    expect(pickProduct('Router Archer AX55')).not.toBeChecked();
    expect(pick('MLA1100000002')).not.toBeChecked();
    expect(await screen.findByRole('button', { name: 'Acciones masivas (1 producto de 1 publicación marcada)' })).toBeEnabled();
    // Checking the product row too still counts the product once, now from two rows.
    await user.click(pickProduct('Router Archer AX55'));
    expect(pick('MLA1100000001')).toBeChecked();
    expect(await screen.findByRole('button', { name: 'Acciones masivas (1 producto de 2 filas marcadas)' })).toBeEnabled();
  });

  it('partly checked product: only the checked child is sent, no product id', async () => {
    const user = userEvent.setup();
    publicacionesMlAPI.statusItemIdsChecked.mockResolvedValue({ data: { item_ids: [], count: 0, no_aplican: 1 } });
    await productView();
    await user.click(screen.getByRole('button', { name: /Abrir Router Archer AX55/ }));
    await user.click(await screen.findByRole('checkbox', { name: 'Seleccionar la publicación MLA1100000001' }));
    await user.click(screen.getByRole('button', { name: 'Pausar / activar' }));
    await user.click(screen.getByRole('menuitem', { name: 'Pausar la marcada' }));
    await waitFor(() => expect(publicacionesMlAPI.statusItemIdsChecked).toHaveBeenCalled());
    expect(publicacionesMlAPI.statusItemIdsChecked.mock.calls).toEqual([[{ target: 'paused', item_ids: ['MLA1100000001'], producto_ids: [] }]]);
  });

  it('in the Producto view Shift+Down over an open product and its "more" row checks only real rows', async () => {
    const user = userEvent.setup();
    await productView();
    // Open, the product lists a page of its 235 publications and then a "more" row, which is focusable too.
    await user.click(screen.getByRole('button', { name: /Abrir Router Archer AX55/ }));
    await screen.findByRole('checkbox', { name: 'Seleccionar la publicación MLA1100000001' });
    await user.click(pickProduct('Router Archer AX55'));
    pickProduct('Router Archer AX55').closest('tr').focus();
    await user.keyboard(`{Shift>}${'{ArrowDown}'.repeat(12)}{/Shift}`);
    await user.click(screen.getByRole('button', { name: /^Acciones masivas/ }));
    // A row that is not a product nor a publication would be counted as checked off the page.
    expect(screen.queryByText(/no está en esta página|no están en esta página/)).not.toBeInTheDocument();
  });
});

describe('CSV export of the current view (S7)', () => {
  const exportButton = () => screen.getByRole('button', { name: /Exportar CSV/ });
  // The list's own request without the page and the facets: the file holds what the list holds, every page of it.
  const withoutPaging = ({ limit, offset, facets, ...params }) => {
    void limit, offset, facets;
    return params;
  };

  beforeEach(() => {
    exportPublicacionesCsv.mockReset();
    exportPublicacionesCsv.mockResolvedValue(undefined);
    publicacionesMlAPI.products.mockReset();
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(undefined, { total: 120 }) });
  });

  it('exports the Publicación view with exactly the list request, minus the page', async () => {
    canSeeMargin = true;
    await page('/ml-publicaciones?q=router&estado=active,paused&tiendas=sin_tienda&orden=markup&dir=asc&markup_min=5&pagina=3');
    await userEvent.click(exportButton());
    expect(exportPublicacionesCsv).toHaveBeenCalledTimes(1);
    const [vista, params] = exportPublicacionesCsv.mock.calls[0];
    expect(vista).toBe('publicacion');
    expect(params).toEqual(withoutPaging(lastParams()));
    expect(params).toMatchObject({ q: 'router', estado: 'active,paused', tiendas: 'none', orden: 'markup', dir: 'asc', markup_min: '5' });
  });

  it('exports the Producto view with exactly the products request, minus the page', async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto&estado=active&pagina=2'] });
    await screen.findByText('Router Archer AX55');
    await userEvent.click(exportButton());
    const [vista, params] = exportPublicacionesCsv.mock.calls[0];
    expect(vista).toBe('producto');
    expect(params).toEqual(withoutPaging(publicacionesMlAPI.products.mock.calls.at(-1)[0]));
    expect(params).toEqual({ estado: 'active', orden: 'facturado_30d', dir: 'desc' });
  });

  it('offers no export in the Agrupado view', async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await screen.findByText('EPSON');
    expect(screen.queryByRole('button', { name: /Exportar CSV/ })).not.toBeInTheDocument();
  });

  it('shows "Exportando…" while the file downloads', async () => {
    let finish;
    exportPublicacionesCsv.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    await page();
    await userEvent.click(exportButton());
    expect(screen.getByRole('button', { name: /Exportando/ })).toBeDisabled();
    finish();
    expect(await screen.findByRole('button', { name: /Exportar CSV/ })).toBeEnabled();
  });

  it('shows the backend message when the export is refused', async () => {
    exportPublicacionesCsv.mockRejectedValue(new Error('Son 12000 publicaciones (máximo 10000). Acotá los filtros.'));
    await page();
    await userEvent.click(exportButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Son 12000 publicaciones (máximo 10000). Acotá los filtros.');
  });

  const narrow = async () => {
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(lastParams().estado).toBe('active'));
  };

  it('narrowing the filters clears the refusal, so the operator can retry', async () => {
    exportPublicacionesCsv.mockRejectedValue(new Error('Son 12000 publicaciones (máximo 10000). Acotá los filtros.'));
    await page();
    await userEvent.click(exportButton());
    await screen.findByRole('alert');
    await narrow();
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('a refusal for a list the operator already left is not shown under the new filters', async () => {
    let refuse;
    exportPublicacionesCsv.mockReturnValue(new Promise((_, reject) => (refuse = reject)));
    await page();
    await userEvent.click(exportButton());
    await narrow();
    refuse(new Error('Son 12000 publicaciones (máximo 10000). Acotá los filtros.'));
    expect(await screen.findByRole('button', { name: /Exportar CSV/ })).toBeEnabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('Exportar a Sheets', () => {
  const sheetsButton = () => screen.getByRole('button', { name: 'Exportar a Sheets' });

  beforeEach(() => {
    vi.stubEnv('VITE_GOOGLE_CLIENT_ID', 'client-123');
    exportPublicacionesCsv.mockReset();
    exportPublicacionesCsv.mockResolvedValue(undefined);
    exportPublicacionesSheets.mockReset();
    exportPublicacionesSheets.mockResolvedValue({ url: 'https://docs.google.com/spreadsheets/d/sid', opened: true });
    loadGoogleIdentity.mockClear();
  });
  afterEach(() => vi.unstubAllEnvs());

  it('is not offered without a Google client id', async () => {
    vi.stubEnv('VITE_GOOGLE_CLIENT_ID', '');
    await page();
    expect(screen.queryByRole('button', { name: /Sheets/ })).not.toBeInTheDocument();
    expect(loadGoogleIdentity).not.toHaveBeenCalled();
  });

  it('is not offered in the Agrupado view, like the CSV', async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await screen.findByText('EPSON');
    expect(screen.queryByRole('button', { name: /Sheets/ })).not.toBeInTheDocument();
  });

  it('sends exactly the view and request of "Exportar CSV"', async () => {
    canSeeMargin = true;
    await page('/ml-publicaciones?q=router&orden=markup&dir=asc&pagina=3');
    expect(loadGoogleIdentity).toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: /Exportar CSV/ }));
    await userEvent.click(sheetsButton());
    expect(exportPublicacionesSheets).toHaveBeenCalledTimes(1);
    expect(exportPublicacionesSheets.mock.calls[0]).toEqual(exportPublicacionesCsv.mock.calls[0]);
    expect(exportPublicacionesSheets.mock.calls[0][0]).toBe('publicacion');
  });

  it('says "Exportando a Sheets…" while it works', async () => {
    let finish;
    exportPublicacionesSheets.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    await page();
    await userEvent.click(sheetsButton());
    expect(screen.getByRole('button', { name: 'Exportando a Sheets…' })).toBeDisabled();
    // The page says it is processing and the browser asks before a reload or close would kill the export.
    expect(screen.getByText('Exportando a Google Sheets…')).toBeInTheDocument();
    const unload = () => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(unload()).toBe(true);
    finish({ url: 'u', opened: true });
    expect(await screen.findByRole('button', { name: 'Exportar a Sheets' })).toBeEnabled();
    expect(screen.queryByText('Exportando a Google Sheets…')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Abrir en Google Sheets' })).toBeInTheDocument();
    expect(unload()).toBe(false);
  });

  it('shows a refusal like the CSV export does', async () => {
    exportPublicacionesSheets.mockRejectedValue(new Error('La consulta tardó demasiado.'));
    await page();
    await userEvent.click(sheetsButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('La consulta tardó demasiado.');
  });

  it('a cancelled Google popup is a quiet note, not an error', async () => {
    exportPublicacionesSheets.mockRejectedValue(Object.assign(new Error('Exportación cancelada'), { cancelled: true }));
    await page();
    await userEvent.click(sheetsButton());
    expect(await screen.findByRole('status')).toHaveTextContent('Exportación cancelada');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('when the browser blocked the new tab, links to the sheet', async () => {
    exportPublicacionesSheets.mockResolvedValue({ url: 'https://docs.google.com/spreadsheets/d/sid', opened: false });
    await page();
    await userEvent.click(sheetsButton());
    const link = await screen.findByRole('link', { name: 'Abrir en Google Sheets' });
    expect(link).toHaveAttribute('href', 'https://docs.google.com/spreadsheets/d/sid');
  });

  it('links to the new sheet even when its tab seemed to open (a browser can block it silently)', async () => {
    await page();
    await userEvent.click(sheetsButton());
    const link = await screen.findByRole('link', { name: 'Abrir en Google Sheets' });
    expect(link).toHaveAttribute('href', 'https://docs.google.com/spreadsheets/d/sid');
    expect(screen.getByRole('status')).toHaveTextContent('Hoja creada en Google Sheets');
  });

  it('a filter change drops the note about the previous list', async () => {
    exportPublicacionesSheets.mockRejectedValue(Object.assign(new Error('Exportación cancelada'), { cancelled: true }));
    await page();
    await userEvent.click(sheetsButton());
    await screen.findByText('Exportación cancelada');
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Activas/ }));
    await waitFor(() => expect(screen.queryByText('Exportación cancelada')).not.toBeInTheDocument());
  });

  it('a popup closed after a filter change says nothing under the new list', async () => {
    let cancel;
    exportPublicacionesSheets.mockReturnValue(new Promise((_, reject) => (cancel = reject)));
    await page();
    await userEvent.click(sheetsButton());
    const estado = screen.getByRole('group', { name: 'Filtrar por estado' });
    await userEvent.click(within(estado).getByRole('button', { name: /Activas/ }));
    await act(async () => cancel(Object.assign(new Error('Exportación cancelada'), { cancelled: true })));
    expect(screen.queryByText('Exportación cancelada')).not.toBeInTheDocument();
  });
});

// Opens the layer selector's panel (pubml-capa-default): a radio per layer, and the user's ticks.
async function openLayers() {
  await userEvent.click(await screen.findByRole('button', { name: /^Capa de color/ }));
  return screen.getByRole('dialog', { name: 'Capas de color' });
}

describe('the color layer (S8)', () => {
  it('opens team management from beside the layer, as Productos does', async () => {
    await page();
    await screen.findByRole('button', { name: /^Capa de color/ });
    expect(screen.queryByRole('dialog', { name: 'Gestión de equipos' })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Equipos' }));

    expect(screen.getByRole('dialog', { name: 'Gestión de equipos' })).toBeInTheDocument();
  });

  it('closing team management reloads the teams, so the layer offers a team just created', async () => {
    await page();
    await screen.findByRole('button', { name: /^Capa de color/ });
    await userEvent.click(screen.getByRole('button', { name: 'Equipos' }));
    equiposAPI.listar.mockResolvedValueOnce({
      data: [
        { id: 1, nombre: 'U', es_global: true },
        { id: 12, nombre: 'Ventas', es_global: false },
        { id: 13, nombre: 'Compras', es_global: false },
      ],
    });

    await userEvent.click(screen.getByRole('button', { name: 'Cerrar equipos' }));

    expect(screen.queryByRole('dialog', { name: 'Gestión de equipos' })).not.toBeInTheDocument();
    await waitFor(() => expect(equiposAPI.listar.mock.calls.length).toBeGreaterThan(1));
    const capas = await openLayers();
    await waitFor(() =>
      expect(within(capas).getAllByRole('radio').map((radio) => radio.labels[0].textContent)).toEqual([
        'Global',
        'Ventas',
        'Compras',
      ]),
    );
  });

  it('closing team management after deleting the chosen layer\'s team drops it: the rows go back to the global one', async () => {
    await page('/ml-publicaciones?equipo=12');
    await waitFor(() => expect(lastParams()).toMatchObject({ equipo_id: '12' }));
    const asked = calls().length;
    await userEvent.click(screen.getByRole('button', { name: 'Equipos' }));
    equiposAPI.listar.mockResolvedValueOnce({ data: [{ id: 1, nombre: 'U', es_global: true }] });

    await userEvent.click(screen.getByRole('button', { name: 'Cerrar equipos' }));

    await waitFor(() => expect(lastParams()).not.toHaveProperty('equipo_id'));
    // With no team left there is no layer to choose: the selector goes away with it.
    expect(screen.queryByRole('button', { name: /^Capa de color/ })).not.toBeInTheDocument();
    // Never asked again on the deleted team: it would answer 403.
    expect(calls().slice(asked).map((params) => params.equipo_id)).not.toContain('12');
  });

  it('closing team management with nothing changed keeps the rows of a team layer, asking nothing again', async () => {
    await page('/ml-publicaciones?equipo=12');
    await waitFor(() => expect(lastParams()).toMatchObject({ equipo_id: '12' }));
    await userEvent.click(screen.getByRole('button', { name: 'Equipos' }));
    const asked = calls().length;
    const reloads = equiposAPI.listar.mock.calls.length;

    await userEvent.click(screen.getByRole('button', { name: 'Cerrar equipos' }));

    await waitFor(() => expect(equiposAPI.listar.mock.calls.length).toBe(reloads + 1));
    await act(async () => {
      await equiposAPI.listar.mock.results.at(-1).value;
    });
    expect(calls().length).toBe(asked);
    expect(screen.getByRole('button', { name: /^Capa de color/ })).toHaveAccessibleName('Capa de color: Ventas');
  });

  it('lists the global layer and the teams, and asks the rows on the chosen one', async () => {
    await page();
    const capas = await openLayers();
    expect(within(capas).getAllByRole('radio').map((radio) => radio.labels[0].textContent)).toEqual(['Global', 'Ventas']);
    await userEvent.click(within(capas).getByRole('radio', { name: 'Ventas' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ equipo_id: '12' }));
  });

  it("drops a layer the user has no team for (a link shared by someone else): the list is asked on the global one", async () => {
    await page('/ml-publicaciones?equipo=99');
    await waitFor(() => expect(lastParams()).not.toHaveProperty('equipo_id'));
    expect(screen.getByRole('button', { name: /^Capa de color/ })).toHaveAccessibleName('Capa de color: Global');
    // Never asked on that layer, not even before the teams loaded: the 403 would flash a false error.
    expect(calls().map((params) => params.equipo_id)).not.toContain('99');
  });

  it('a team layer from the link is asked once the teams say it is the user\'s, with no request before', async () => {
    await page('/ml-publicaciones?equipo=12');
    expect(calls().map((params) => params.equipo_id)).toEqual(['12']);
  });

  it("paints a publication with its product's color", async () => {
    respond({ ...ITEMS_RESPONSE, items: [{ ...ITEMS[0], color_marcado: 'rojo' }, ...ITEMS.slice(1)], facets: FACETS });
    await page();
    expect(screen.getByText('MLA1100000001').closest('tr')).toHaveAttribute('data-tone');
  });
});

describe('the default layer and the global reference (pubml-capa-default)', () => {
  const firstRow = () => screen.getByText('MLA1100000001').closest('tr');
  // The teams as `GET /equipos` answers them, with the user's own preferences on each.
  const teams = ({ ventas = {}, compras = {} } = {}) => ({
    data: [
      { id: 1, nombre: 'U', es_global: true, por_defecto: !ventas.por_defecto && !compras.por_defecto, mostrar_referencia_global: true },
      { id: 12, nombre: 'Ventas', es_global: false, por_defecto: false, mostrar_referencia_global: true, ...ventas },
      { id: 13, nombre: 'Compras', es_global: false, por_defecto: false, mostrar_referencia_global: true, ...compras },
    ],
  });
  // A row its team has not painted, painted on the global layer: the marker "Color global".
  const hinted = () => respond({ ...ITEMS_RESPONSE, items: [{ ...ITEMS[0], color_hint_global: 'rojo' }, ...ITEMS.slice(1)], facets: FACETS });

  it('with no preference set opens on Global, and a team layer shows the global marker (today)', async () => {
    equiposAPI.listar.mockResolvedValueOnce({
      data: [{ id: 1, nombre: 'U', es_global: true }, { id: 12, nombre: 'Ventas', es_global: false }],
    });
    await page();
    expect(calls().map((params) => params.equipo_id)).toEqual([undefined]);
    expect(await screen.findByRole('button', { name: /^Capa de color/ })).toHaveAccessibleName('Capa de color: Global');
    const capas = await openLayers();
    expect(within(capas).getByRole('checkbox', { name: 'Abrir en Global al entrar' })).toBeChecked();
    expect(within(capas).getByRole('checkbox', { name: 'Ver la referencia de color global en Ventas' })).toBeChecked();

    hinted();
    await userEvent.click(within(capas).getByRole('radio', { name: 'Ventas' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ equipo_id: '12' }));
    await waitFor(() => expect(firstRow()).toHaveAttribute('data-marker'));
  });

  it("opens on the user's default layer when the link has none, never asking on Global first", async () => {
    equiposAPI.listar.mockResolvedValueOnce(teams({ compras: { por_defecto: true } }));
    await page();
    expect(calls().map((params) => params.equipo_id)).toEqual(['13']);
    expect(screen.getByRole('button', { name: /^Capa de color/ })).toHaveAccessibleName('Capa de color: Compras');
  });

  it('a layer in the link wins over the default', async () => {
    equiposAPI.listar.mockResolvedValueOnce(teams({ compras: { por_defecto: true } }));
    await page('/ml-publicaciones?equipo=12');
    expect(calls().map((params) => params.equipo_id)).toEqual(['12']);
    expect(screen.getByRole('button', { name: /^Capa de color/ })).toHaveAccessibleName('Capa de color: Ventas');
  });

  it('a default the user no longer has a team for falls back to Global, silently', async () => {
    // The teams no longer list it (the user left it or it was deleted): no team is the default.
    equiposAPI.listar.mockResolvedValueOnce({
      data: [
        { id: 1, nombre: 'U', es_global: true, por_defecto: false },
        { id: 12, nombre: 'Ventas', es_global: false, por_defecto: false, mostrar_referencia_global: true },
      ],
    });
    await page();
    expect(calls().map((params) => params.equipo_id)).toEqual([undefined]);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('ticking a layer saves it as the default, and the panel shows the answer', async () => {
    equiposAPI.listar.mockResolvedValueOnce(teams());
    equiposAPI.misPreferencias.mockResolvedValueOnce(teams({ ventas: { por_defecto: true } }));
    await page();
    const capas = await openLayers();

    await userEvent.click(within(capas).getByRole('checkbox', { name: 'Abrir en Ventas al entrar' }));

    expect(equiposAPI.misPreferencias).toHaveBeenCalledWith(12, { por_defecto: true });
    await waitFor(() => expect(within(capas).getByRole('checkbox', { name: 'Abrir en Ventas al entrar' })).toBeChecked());
    expect(within(capas).getByRole('checkbox', { name: 'Abrir en Global al entrar' })).not.toBeChecked();
    // Saving a preference does not move the layer on show.
    expect(screen.getByRole('button', { name: /^Capa de color/ })).toHaveAccessibleName('Capa de color: Global');
  });

  it('hides the global marker on a team layer whose reference is off', async () => {
    hinted();
    equiposAPI.listar.mockResolvedValueOnce(teams({ ventas: { mostrar_referencia_global: false } }));
    await page('/ml-publicaciones?equipo=12');
    await waitFor(() => expect(lastParams()).toMatchObject({ equipo_id: '12' }));
    expect(firstRow()).not.toHaveAttribute('data-marker');
  });

  it('turning the reference off from the panel hides the marker at once', async () => {
    hinted();
    equiposAPI.listar.mockResolvedValueOnce(teams());
    equiposAPI.misPreferencias.mockResolvedValueOnce(teams({ ventas: { mostrar_referencia_global: false } }));
    await page('/ml-publicaciones?equipo=12');
    await waitFor(() => expect(firstRow()).toHaveAttribute('data-marker'));
    const capas = await openLayers();

    await userEvent.click(within(capas).getByRole('checkbox', { name: 'Ver la referencia de color global en Ventas' }));

    expect(equiposAPI.misPreferencias).toHaveBeenCalledWith(12, { mostrar_referencia_global: false });
    await waitFor(() => expect(firstRow()).not.toHaveAttribute('data-marker'));
  });

  it('a preference that fails to save says so and changes nothing', async () => {
    equiposAPI.listar.mockResolvedValueOnce(teams());
    equiposAPI.misPreferencias.mockRejectedValueOnce(httpError(403, { detail: 'No sos miembro de este equipo' }));
    await page();
    const capas = await openLayers();

    await userEvent.click(within(capas).getByRole('checkbox', { name: 'Abrir en Ventas al entrar' }));

    expect(await within(capas).findByRole('alert')).toHaveTextContent('No sos miembro de este equipo');
    expect(within(capas).getByRole('checkbox', { name: 'Abrir en Ventas al entrar' })).not.toBeChecked();
  });
});

describe('the color filter (P6)', () => {
  it("never asks another team's layer anywhere: the strip and the bulk set follow the list", async () => {
    await page('/ml-publicaciones?colores=rojo&equipo=99');
    await screen.findByRole('button', { name: /Acciones masivas/ });
    await waitFor(() => expect(publicacionesMlAPI.kpis).toHaveBeenCalled());
    const sent = [...publicacionesMlAPI.kpis.mock.calls, ...publicacionesMlAPI.productIds.mock.calls].map(([p]) => p);
    expect(sent.map((params) => params.equipo_id)).not.toContain('99');
    expect(sent.every((params) => params.colores === 'rojo')).toBe(true);
  });

  it('asks the list for the picked colors on the layer on show, from page 1, and "Limpiar filtros" clears them', async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?pagina=2&equipo=12');
    await screen.findByRole('button', { name: /^Capa de color/ });
    const colores = screen.getByRole('group', { name: 'Filtrar por color' });
    await user.click(within(colores).getByRole('button', { name: 'Urgente' }));
    await user.click(within(colores).getByRole('button', { name: 'Sin color' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ colores: 'rojo,sin_color', equipo_id: '12', offset: 0 }));
    await user.click(screen.getByRole('button', { name: /Limpiar filtros/ }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('colores'));
  });
});

describe('the Precios view and the publication counts (owner, 2026-10-28)', () => {
  const PRICED = [{ item_id: 4101, precio_lista_ml: 12345.5, markup: 21.5 }];
  beforeEach(() => {
    productosAPI.listar.mockReset();
    productosAPI.listar.mockResolvedValue({ data: { productos: PRICED, total: 1 } });
  });
  const table = () => screen.getByRole('table', { name: /Publicaciones de Mercado Libre/ });
  const headers = () => within(table()).getAllByRole('columnheader').map((th) => th.textContent);

  it("the Publicaciones view has no Productos' price group: the sales sit right after Precio", async () => {
    await page();
    expect(within(table()).queryByRole('columnheader', { name: /Precio Clásica/ })).not.toBeInTheDocument();
    expect(within(table()).queryByRole('columnheader', { name: /Calcular/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Precios' })).not.toBeInTheDocument();
    expect(headers()).not.toContain('Precios de Productos');
    expect(headers()).toContain('Ventas (unidades)');
  });

  it('the Precios view is the publication rows with the price group, picked from the view selector', async () => {
    const user = userEvent.setup();
    await page();
    await user.click(within(screen.getByRole('group', { name: 'Vista' })).getByRole('button', { name: 'Precios' }));
    expect(await within(table()).findByRole('columnheader', { name: /Precio Clásica/ })).toBeInTheDocument();
    expect(await within(table()).findByText('12.345,50')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Precios' })).toBeInTheDocument();
    expect(within(table()).getByText('MLA1100000001')).toBeInTheDocument();
  });

  it('the Producto view has no price group either', async () => {
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse() });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto'] });
    expect(await screen.findByRole('button', { name: 'Total Productos: 40' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /Precio Clásica/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Precios' })).not.toBeInTheDocument();
  });

  it('the Publicaciones view counts active, paused, with and without promo publications instead of the product totals', async () => {
    respond({ ...ITEMS_RESPONSE, facets: { ...FACETS, promo: { con_promo: 70, sin_promo: 165 } } });
    await page();
    expect(await screen.findByRole('button', { name: 'Activas: 180' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pausadas: 40' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Con promo: 70' })).toBeInTheDocument();
    // Sin promo has no filter of its own: a figure, not a button.
    const sinPromo = within(screen.getByRole('region', { name: 'Totales de publicaciones' })).getByRole('group', { name: 'Sin promo' });
    expect(sinPromo).toHaveTextContent('165');
    expect(within(sinPromo).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Total Productos/ })).not.toBeInTheDocument();
  });

  it('a count applies its filter: Activas the status, Con promo the started promotions', async () => {
    const user = userEvent.setup();
    respond({ ...ITEMS_RESPONSE, facets: { ...FACETS, promo: { con_promo: 70, sin_promo: 165 } } });
    await page();
    await user.click(await screen.findByRole('button', { name: 'Activas: 180' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ estado: 'active' }));
    expect(screen.getByRole('button', { name: 'Activas: 180' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: 'Con promo: 70' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ con_promo_aplicada: true }));
  });

  it('a second click takes its filter off', async () => {
    const user = userEvent.setup();
    respond({ ...ITEMS_RESPONSE, facets: { ...FACETS, promo: { con_promo: 70, sin_promo: 165 } } });
    await page('/ml-publicaciones?estado=paused&promo_estado=aplicada');
    await user.click(await screen.findByRole('button', { name: 'Pausadas: 40', pressed: true }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('estado'));
    await user.click(screen.getByRole('button', { name: 'Con promo: 70', pressed: true }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('con_promo_aplicada'));
  });

  it('reads "…" until the counts arrive, never 0', async () => {
    publicacionesMlAPI.items.mockReset();
    publicacionesMlAPI.items.mockReturnValue(new Promise(() => {}));
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones'] });
    expect(await screen.findByRole('button', { name: 'Activas: cargando' })).toHaveTextContent('…');
    expect(screen.getByRole('button', { name: 'Con promo: cargando' })).toBeInTheDocument();
  });

  it('promotions the backend could not read are a dash, never 0', async () => {
    await page();
    expect(await screen.findByRole('button', { name: 'Con promo: no disponible' })).toBeInTheDocument();
  });

  it("the Precios view keeps Productos' totals", async () => {
    await page('/ml-publicaciones?vista=precios');
    expect(await screen.findByRole('button', { name: 'Total Productos: 40' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Totales de publicaciones' })).not.toBeInTheDocument();
  });
});

describe("Productos' price columns (S11)", () => {
  const PRICED = [
    { item_id: 4101, precio_lista_ml: 12345.5, markup: 21.5, precio_3_cuotas: 13000, markup_3_cuotas: 18, precio_pvp: 15000, markup_pvp: 30 },
  ];
  beforeEach(() => {
    productosAPI.listar.mockReset();
    productosAPI.listar.mockResolvedValue({ data: { productos: PRICED, total: 1 } });
  });
  const table = () => screen.getByRole('table', { name: /Publicaciones de Mercado Libre/ });

  it("shows each publication's product prices, asked once to Productos for the page's products", async () => {
    await page('/ml-publicaciones?vista=precios');
    expect(within(table()).getByRole('columnheader', { name: /Precio Clásica/ })).toBeInTheDocument();
    expect(await within(table()).findByText('12.345,50')).toBeInTheDocument();
    expect(productosAPI.listar).toHaveBeenCalledTimes(1);
    expect(productosAPI.listar).toHaveBeenCalledWith({ item_ids: '4101,4102', page: 1, page_size: 2 }, { signal: expect.any(AbortSignal) });
    // The markup only with ver_ganancia, as every markup of this screen.
    expect(within(table()).queryByText('21,5%')).not.toBeInTheDocument();
  });

  it('Cuotas and PVP switch the columns without asking the list again; Alt+V steps through them', async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    const asked = calls().length;
    await user.selectOptions(screen.getByRole('combobox', { name: 'Precios' }), 'cuotas');
    expect(await within(table()).findByRole('columnheader', { name: /3 Cuotas/ })).toBeInTheDocument();
    expect(within(table()).queryByRole('columnheader', { name: /Precio Rebate/ })).not.toBeInTheDocument();
    // Like every shortcut, not while a field (the select itself) has the focus.
    screen.getByRole('combobox', { name: 'Precios' }).blur();
    await user.keyboard('{Alt>}v{/Alt}');
    expect(await within(table()).findByRole('columnheader', { name: /Precio PVP/ })).toBeInTheDocument();
    expect(within(table()).getByText('15.000,00')).toBeInTheDocument();
    await user.keyboard('{Alt>}v{/Alt}');
    expect(await within(table()).findByRole('columnheader', { name: /Precio Rebate/ })).toBeInTheDocument();
    expect(calls().length).toBe(asked);
    expect(productosAPI.listar).toHaveBeenCalledTimes(1);
  });

  it("with ver_ganancia, Precio Clásica sorts the whole list by its markup, the worst first, as Productos", async () => {
    canSeeMargin = true;
    await page('/ml-publicaciones?vista=precios');
    const header = within(table()).getByRole('columnheader', { name: /Precio Clásica/ });
    await userEvent.click(within(header).getByRole('button'));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'lista_clasica', dir: 'asc' }));
  });

  it('without ver_ganancia the price headers do not sort', async () => {
    await page('/ml-publicaciones?vista=precios');
    const header = within(table()).getByRole('columnheader', { name: /Precio Clásica/ });
    expect(within(header).queryByRole('button')).not.toBeInTheDocument();
  });

  it('with the margin permission the clásica markup carries Productos\' "markup con offsets" (Mercado Libre offsets)', async () => {
    canSeeMargin = true;
    productosAPI.listar.mockResolvedValue({
      data: {
        productos: [
          {
            ...PRICED[0],
            costo: 800,
            moneda_costo: 'ARS',
            costo_si: { costo: 800, moneda: 'ARS', fuente: 'costo_si', costo_ars: 800 },
            marca: 'TP-LINK',
            markup: 25,
          },
        ],
        total: 1,
      },
    });
    offsetsGananciaAPI.vigentes.mockResolvedValueOnce({
      data: [{ id: 1, tipo_offset: 'porcentaje_costo', porcentaje: 10, marca: 'TP-LINK' }],
    });
    await page('/ml-publicaciones?vista=precios');
    // 25 % over 800 is 1000, which is 38,89 % over the 720 the offset leaves
    expect(await within(table()).findByTitle('Markup con offsets aplicados')).toHaveTextContent('→ 38,9%');
  });

  it("without Productos' prices there are no price columns, no mode and nothing asked", async () => {
    canSeePrices = false;
    await page('/ml-publicaciones?vista=precios');
    expect(within(table()).queryByRole('columnheader', { name: /Precio Clásica/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Precios' })).not.toBeInTheDocument();
    expect(productosAPI.listar).not.toHaveBeenCalled();
  });
});

describe("editing Productos' prices in the table (S11c)", () => {
  const PRICED = [{ item_id: 4101, precio_lista_ml: 12345.5, markup: 21.5 }];
  beforeEach(() => {
    productosAPI.listar.mockReset();
    productosAPI.listar.mockResolvedValue({ data: { productos: PRICED, total: 1 } });
    preciosAPI.calcularMarkup.mockClear();
    preciosAPI.setRapido.mockClear();
  });
  const table = () => screen.getByRole('table', { name: /Publicaciones de Mercado Libre/ });
  const editClasica = async (user, text) => {
    await user.click((await within(table()).findAllByRole('button', { name: /^Editar Precio Clásica/ }))[0]);
    const input = within(table()).getByRole('textbox', { name: 'Precio Clásica' });
    await user.clear(input);
    await user.type(input, `${text}{Enter}`);
  };

  it("saves the typed price as Productos does, says so and reads the page's prices again", async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    await editClasica(user, '15000');
    // Editing a price is not opening its row.
    expect(table().querySelector('tr[aria-current]')).toBeNull();
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith(expect.objectContaining({ item_id: 4101, precio: 15000 })));
    expect(await screen.findByText('Precio guardado.')).toBeInTheDocument();
    await waitFor(() => expect(productosAPI.listar).toHaveBeenCalledTimes(2));
  });

  it('a 0 clears the price: an in-app confirmation first, and nothing is written when cancelled', async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    await editClasica(user, '0');
    // ModalTesla: the in-app confirmation, never window.confirm.
    const dialog = (await screen.findByText('Esto borra el precio de la lista ML y todas sus cuotas.')).closest('.modal-tesla');
    expect(within(dialog).getByText('Borrar precio')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }));
    expect(preciosAPI.setRapido).not.toHaveBeenCalled();
    await editClasica(user, '0');
    await user.click(await screen.findByRole('button', { name: 'Borrar el precio' }));
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith(expect.objectContaining({ item_id: 4101, precio: 0 })));
  });

  it('without a price edit permission the prices read only', async () => {
    canEditPrices = false;
    await page('/ml-publicaciones?vista=precios');
    expect(await within(table()).findByText('12.345,50')).toBeInTheDocument();
    expect(within(table()).queryByRole('button', { name: /^Editar Precio/ })).not.toBeInTheDocument();
  });
});

describe("Productos' Auto-recalcular cuotas (S12f2)", () => {
  const PRICED = [{ item_id: 4101, precio_lista_ml: 12345.5, markup: 21.5 }];
  beforeEach(() => {
    window.localStorage.removeItem('recalcularCuotasAuto');
    productosAPI.listar.mockReset();
    productosAPI.listar.mockResolvedValue({ data: { productos: PRICED, total: 1 } });
    preciosAPI.setRapido.mockClear();
  });
  afterEach(() => window.localStorage.removeItem('recalcularCuotasAuto'));
  const table = () => screen.getByRole('table', { name: /Publicaciones de Mercado Libre/ });
  const toggle = () => screen.getByRole('button', { name: /Auto-recalcular/ });
  const editClasica = async (user, text) => {
    await user.click((await within(table()).findAllByRole('button', { name: /^Editar Precio Clásica/ }))[0]);
    const input = within(table()).getByRole('textbox', { name: 'Precio Clásica' });
    await user.clear(input);
    await user.type(input, `${text}{Enter}`);
  };

  it("is on by default, as in Productos, and a price saved recalculates the cuotas", async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    expect(toggle()).toHaveAttribute('aria-pressed', 'true');
    await editClasica(user, '15000');
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith(expect.objectContaining({ item_id: 4101, recalcular_cuotas: true })));
  });

  it("the button turns it off for this browser (Productos' own preference) and the next price keeps the cuotas", async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    await user.click(toggle());
    expect(toggle()).toHaveAttribute('aria-pressed', 'false');
    expect(window.localStorage.getItem('recalcularCuotasAuto')).toBe('false');
    await editClasica(user, '15000');
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith(expect.objectContaining({ item_id: 4101, recalcular_cuotas: false })));
  });

  it('starts from what Productos left, and Alt+R flips it back', async () => {
    window.localStorage.setItem('recalcularCuotasAuto', 'false');
    await page('/ml-publicaciones?vista=precios');
    expect(toggle()).toHaveAttribute('aria-pressed', 'false');
    fireEvent.keyDown(document.body, { key: 'r', code: 'KeyR', altKey: true });
    expect(toggle()).toHaveAttribute('aria-pressed', 'true');
    expect(window.localStorage.getItem('recalcularCuotasAuto')).toBe('true');
  });

  it('without a price edit permission there is no button and Alt+R changes nothing', async () => {
    canEditPrices = false;
    await page('/ml-publicaciones?vista=precios');
    expect(await within(table()).findByText('12.345,50')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Auto-recalcular/ })).not.toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: 'r', code: 'KeyR', altKey: true });
    expect(window.localStorage.getItem('recalcularCuotasAuto')).toBeNull();
  });
});

describe("r / w / o on the focused row's product (S9)", () => {
  const PRICED = [{ item_id: 4101, precio_lista_ml: 12345.5, participa_rebate: false, porcentaje_rebate: 4, out_of_cards: false }];
  beforeEach(() => {
    productosAPI.listar.mockReset();
    productosAPI.listar.mockResolvedValue({ data: { productos: PRICED, total: 1 } });
    preciosAPI.setRebate.mockClear();
    preciosAPI.setOutOfCards.mockClear();
  });

  it("r turns the rebate of the focused publication's product on as Productos does, says so and re-reads the prices", async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    await screen.findByText('12.345,50');
    await user.keyboard('{ArrowDown}r');
    await waitFor(() => expect(preciosAPI.setRebate).toHaveBeenCalledWith(4101, { participa_rebate: true, porcentaje_rebate: 4 }));
    expect(await screen.findByText('Rebate activado.')).toBeInTheDocument();
    await waitFor(() => expect(productosAPI.listar).toHaveBeenCalledTimes(2));
  });

  it('a publication with no product says so and writes nothing', async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    await screen.findByText('12.345,50');
    // The third publication has no product.
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}r');
    expect(await screen.findByText('La publicación no tiene producto vinculado')).toBeInTheDocument();
    expect(preciosAPI.setRebate).not.toHaveBeenCalled();
  });

  it('without the permission of that toggle it says so and writes nothing', async () => {
    const user = userEvent.setup();
    canEditPrices = false;
    await page('/ml-publicaciones?vista=precios');
    await screen.findByText('12.345,50');
    await user.keyboard('{ArrowDown}o');
    expect(await screen.findByText('No tenés permiso para cambiar fuera de tarjetas')).toBeInTheDocument();
    expect(preciosAPI.setOutOfCards).not.toHaveBeenCalled();
  });
});

describe("Productos' pricing modal from the table (P3c)", () => {
  const PRICED = [{ item_id: 4101, descripcion: 'Router Archer AX55', precio_lista_ml: 12345.5, costo: 100, moneda_costo: 'USD', stock: 3 }];
  beforeEach(() => {
    productosAPI.listar.mockReset();
    productosAPI.listar.mockResolvedValue({ data: { productos: PRICED, total: 1 } });
  });
  const table = () => screen.getByRole('table', { name: /Publicaciones de Mercado Libre/ });

  it("Calcular opens Productos' pricing modal on the row's product", async () => {
    const user = userEvent.setup();
    await page('/ml-publicaciones?vista=precios');
    await user.click(await within(table()).findByRole('button', { name: 'Calcular el precio de Router Archer AX55' }));
    // PricingModalTesla, titled with the product and its listing figures as in Productos.
    const modal = (await screen.findByText(/Stock 3 · Costo USD 100,00/)).closest('.modal-tesla');
    expect(modal).toHaveTextContent('Router Archer AX55');
    // Opening it is not opening the row.
    expect(table().querySelector('tr[aria-current]')).toBeNull();
  });

  it('without a price edit permission there is no Calcular', async () => {
    canEditPrices = false;
    await page('/ml-publicaciones?vista=precios');
    expect(await within(table()).findByText('12.345,50')).toBeInTheDocument();
    expect(within(table()).queryByRole('columnheader', { name: /Calcular/ })).not.toBeInTheDocument();
  });
});

describe('Mercado from the table (Nubimetrics, PR4)', () => {
  const table = () => screen.getByRole('table', { name: /Publicaciones de Mercado Libre/ });

  it("opens the market of the row's product in a modal, reading its master, without opening the row", async () => {
    const user = userEvent.setup();
    await page();
    await user.click(await within(table()).findByRole('button', { name: 'Ver el mercado de Router Archer AX55' }));
    expect(await screen.findByRole('heading', { name: 'Mercado · Router Archer AX55' })).toBeInTheDocument();
    expect(productoMaestroAPI.leer).toHaveBeenCalledWith(4101);
    expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();
    expect(table().querySelector('tr[aria-current]')).toBeNull();
  });

  it('without nubimetrics.ver there is no Mercado column', async () => {
    denied = new Set(['nubimetrics.ver']);
    await page();
    expect(within(table()).queryByRole('button', { name: /Ver el mercado/ })).not.toBeInTheDocument();
    expect(within(table()).queryByRole('columnheader', { name: 'Mercado' })).not.toBeInTheDocument();
  });
});

describe('painting colors (S8)', () => {
  const firstRow = () => screen.getByText('MLA1100000001').closest('tr');

  it("repaints the rows of a product someone paints on the layer on show, and ignores another team's", async () => {
    await page();
    expect(firstRow()).not.toHaveAttribute('data-tone');
    act(() => sse.listener({ data: { vista: 'ml', is_global: false, equipo_id: 99, item_ids: [4101], color: 'rojo' } }));
    expect(firstRow()).not.toHaveAttribute('data-tone');
    act(() => sse.listener({ data: { vista: 'ml', is_global: true, equipo_id: 1, item_ids: [4101], color: 'rojo' } }));
    expect(firstRow()).toHaveAttribute('data-tone');
  });

  it('paints the checked publication alone, never its product, without asking the list again (S3)', async () => {
    publicacionesMlAPI.paintColors.mockResolvedValue({ data: { count: 1, color: 'verde' } });
    api.post.mockClear();
    await page();
    const asked = publicacionesMlAPI.items.mock.calls.length;
    await userEvent.click(within(firstRow()).getByRole('checkbox', { name: /Seleccionar la publicación/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Pintar 1 publicación' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'OK' }));
    await waitFor(() => expect(firstRow()).toHaveAttribute('data-tone'));
    expect(publicacionesMlAPI.paintColors).toHaveBeenCalledWith({ item_ids: ['MLA1100000001'], color: 'verde' });
    expect(api.post).not.toHaveBeenCalledWith('/productos/actualizar-color-lote', expect.anything());
    expect(publicacionesMlAPI.items.mock.calls.length).toBe(asked);
    expect(screen.queryByRole('button', { name: /Pintar/ })).not.toBeInTheDocument();
  });

  it('repaints only the publication someone paints on its own, by MLA, never the rest of its product (S3)', async () => {
    // MLA1100000009 is a second publication of MLA1100000001's product.
    respond({ ...ITEMS_RESPONSE, items: [ITEMS[0], { ...ITEMS[0], item_id: 'MLA1100000009' }], total: 2 });
    await page();
    const second = () => screen.getByText('MLA1100000009').closest('tr');
    act(() => sse.own({ data: { is_global: true, equipo_id: 1, item_ids: ['MLA1100000001'], color: 'rojo' } }));
    expect(firstRow()).toHaveAttribute('data-tone');
    expect(second()).not.toHaveAttribute('data-tone');
  });
});

describe('keyboard shortcuts', () => {
  it('the header button and ? open the help; Ctrl+F opens the table find; ↓ then Enter opens a publication', async () => {
    const user = userEvent.setup();
    await page();
    await user.click(screen.getByRole('button', { name: 'Atajos de teclado' }));
    expect(screen.getByRole('heading', { name: 'Atajos de teclado' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Atajos de teclado' })).not.toBeInTheDocument());
    await user.keyboard('?');
    expect(screen.getByRole('heading', { name: 'Atajos de teclado' })).toBeInTheDocument();
    await user.keyboard('?');
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Atajos de teclado' })).not.toBeInTheDocument());

    await user.keyboard('{Control>}f{/Control}');
    expect(screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('searchbox', { name: 'Buscar en toda la tabla' })).not.toBeInTheDocument();

    await user.keyboard('{ArrowDown}{Enter}');
    await waitFor(() => expect(publicacionesMlAPI.detail).toHaveBeenCalledWith(ITEMS[0].item_id));
  });
});

describe('bulk actions and filters from the keyboard (S9b)', () => {
  it('Ctrl+K opens Calcular Web Transf. and Ctrl+Shift+P opens Calcular PVP over the filtered products', async () => {
    const user = userEvent.setup();
    await page();
    await screen.findByRole('button', { name: 'Acciones masivas (2 productos)' });
    await user.keyboard('{Control>}k{/Control}');
    expect(await screen.findByRole('heading', { name: /Calcular Precios Web Transferencia/ })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() =>
      expect(screen.queryByRole('heading', { name: /Calcular Precios Web Transferencia/ })).not.toBeInTheDocument(),
    );
    await user.keyboard('{Control>}{Shift>}P{/Shift}{/Control}');
    expect(await screen.findByRole('heading', { name: /Calcular Precios PVP/ })).toBeInTheDocument();
  });

  it('Alt+M, Alt+S and Alt+P open the Marca, Subcategoría and PM filters', async () => {
    const user = userEvent.setup();
    await page();
    await user.keyboard('{Alt>}m{/Alt}');
    expect(await screen.findByLabelText('TP,LINK')).toBeInTheDocument();
    await user.keyboard('{Alt>}p{/Alt}');
    await waitFor(() => expect(screen.queryByLabelText('TP,LINK')).not.toBeInTheDocument());
    expect(await screen.findByLabelText('Ana')).toBeInTheDocument();
    await user.keyboard('{Alt>}s{/Alt}');
    await waitFor(() => expect(screen.queryByLabelText('Ana')).not.toBeInTheDocument());
  });
});

describe("Ctrl+I: Productos' product information", () => {
  let plainGet;
  beforeEach(() => {
    plainGet = api.get.getMockImplementation();
    api.get.mockClear();
    // The modal's own read stays pending: what it shows is ModalInfoProducto's business, opening it is this screen's.
    api.get.mockImplementation((url, ...rest) => (url.endsWith('/detalle') ? new Promise(() => {}) : plainGet(url, ...rest)));
  });
  afterEach(() => api.get.mockImplementation(plainGet));

  it("opens Productos' information of the focused publication's product, and Escape closes it", async () => {
    const user = userEvent.setup();
    await page();
    await screen.findAllByRole('row');
    await user.keyboard('{ArrowDown}{Control>}i{/Control}');
    expect(await screen.findByRole('heading', { name: 'Información Detallada' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith(`/productos/${ITEMS[0].link.producto_item_id}/detalle`);
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Información Detallada' })).not.toBeInTheDocument());
    // Closed, the modal gives the keyboard back to the list.
    const focused = document.activeElement;
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).not.toBe(focused);
    expect(document.activeElement.closest('tr')).not.toBeNull();
  });

  it("in the Producto view it opens the focused product's information", async () => {
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse() });
    const user = userEvent.setup();
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto'] });
    await within(await screen.findByRole('table', { name: /por producto/ })).findByText('Router Archer AX55');
    await user.keyboard('{ArrowDown}{Control>}i{/Control}');
    expect(await screen.findByRole('heading', { name: 'Información Detallada' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/productos/4101/detalle');
  });

  it('in the Agrupado view it says where it works and opens nothing', async () => {
    const user = userEvent.setup();
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await screen.findByText('EPSON');
    await user.keyboard('{ArrowDown}{Control>}i{/Control}');
    expect(await screen.findByText('La información del producto funciona en las vistas Publicaciones, Precios y Producto')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Información Detallada' })).not.toBeInTheDocument();
  });

  it('a publication with no linked product says so and opens nothing', async () => {
    respond({ ...ITEMS_RESPONSE, facets: FACETS, items: [{ ...ITEMS[0], link: null }], total: 1 });
    const user = userEvent.setup();
    await page();
    await screen.findAllByRole('row');
    await user.keyboard('{ArrowDown}{Control>}i{/Control}');
    expect(await screen.findByText('La publicación no tiene producto vinculado')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Información Detallada' })).not.toBeInTheDocument();
  });
});

describe("Productos' navigation mode, on the shortcuts key", () => {
  const notice = () => screen.queryByText(/Modo navegación activo/);
  const shortcutsKey = () => screen.getByRole('button', { name: 'Atajos de teclado' });

  it('lights the "?" key and tells a screen reader while a row has the focus, with no notice over the rows', async () => {
    const user = userEvent.setup();
    await page();
    await screen.findAllByRole('row');
    expect(notice()).not.toBeInTheDocument();
    expect(shortcutsKey()).not.toHaveAttribute('data-navigating');
    await user.keyboard('{ArrowDown}');
    expect(notice()).toHaveTextContent('Modo navegación activo: Esc para salir, ? para ver los atajos');
    expect(notice()).toHaveAttribute('aria-live', 'polite');
    expect(shortcutsKey()).toHaveAttribute('data-navigating');
    expect(shortcutsKey()).toHaveAttribute('title', 'Modo navegación: Esc para salir, ? para ver los atajos');
    expect(screen.queryByText(/Modo Navegación Activo/)).not.toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(notice()).not.toBeInTheDocument();
    expect(shortcutsKey()).not.toHaveAttribute('data-navigating');
    expect(document.activeElement.closest('tr')).toBeNull();
  });

  it('with the detail open, Escape first closes the detail and the row stays focused', async () => {
    const user = userEvent.setup();
    await page();
    const row = screen.getByText('MLA1100000001').closest('tr');
    await user.click(row);
    await screen.findByRole('heading', { name: /Router TP-Link Archer AX55/ });
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('heading', { name: /Router TP-Link Archer AX55/ })).not.toBeInTheDocument());
    expect(row).toHaveFocus();
    expect(notice()).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(row).not.toHaveFocus();
    expect(notice()).not.toBeInTheDocument();
  });
});

describe("Productos' Alt+A / Alt+C / Alt+F filter keys", () => {
  it('Alt+A opens and closes the Auditoría filters, Alt+C and Alt+F the presence ones', async () => {
    const user = userEvent.setup();
    await page();
    await user.keyboard('{Alt>}a{/Alt}');
    expect(await screen.findByRole('group', { name: 'Filtros de auditoría' })).toBeInTheDocument();
    await user.keyboard('{Alt>}a{/Alt}');
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Filtros de auditoría' })).not.toBeInTheDocument());
    await user.keyboard('{Alt>}c{/Alt}');
    expect(await screen.findByRole('group', { name: 'Filtros de presencia' })).toBeInTheDocument();
    await user.keyboard('{Alt>}f{/Alt}');
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Filtros de presencia' })).not.toBeInTheDocument());
    // Alt+F opens them from closed too.
    await user.keyboard('{Alt>}f{/Alt}');
    expect(await screen.findByRole('group', { name: 'Filtros de presencia' })).toBeInTheDocument();
  });
});

describe('keyboard export', () => {
  it('Ctrl+E while an export runs starts no second one and is not left to the browser', async () => {
    let finish;
    exportPublicacionesCsv.mockReset();
    exportPublicacionesCsv.mockImplementation(() => new Promise((resolve) => (finish = resolve)));
    const user = userEvent.setup();
    await page();
    await user.keyboard('{Control>}e{/Control}');
    expect(screen.getByRole('button', { name: 'Exportando…' })).toBeDisabled();
    // Still taken from the browser (Chrome would jump to its address bar), and no second export starts.
    expect(fireEvent.keyDown(document.body, { key: 'e', code: 'KeyE', ctrlKey: true })).toBe(false);
    expect(exportPublicacionesCsv).toHaveBeenCalledTimes(1);
    await act(async () => finish());
  });
});

describe('painting from the keyboard (S8)', () => {
  const firstRow = () => screen.getByText('MLA1100000001').closest('tr');

  it('a digit paints the focused publication alone on the layer on show, never its product (S3)', async () => {
    publicacionesMlAPI.paintColors.mockResolvedValue({ data: { count: 1, color: 'verde' } });
    api.patch.mockClear();
    const user = userEvent.setup();
    await page('/ml-publicaciones?equipo=12');
    await screen.findByRole('button', { name: /^Capa de color/ });
    firstRow().focus();
    await user.keyboard('4');
    await waitFor(() => expect(firstRow()).toHaveAttribute('data-tone'));
    expect(publicacionesMlAPI.paintColors).toHaveBeenCalledWith({ item_ids: ['MLA1100000001'], color: 'verde', equipo_id: 12 });
    expect(api.patch).not.toHaveBeenCalled();
  });

  it('0 takes the focused publication\'s own color off, so it shows its product\'s again (S3)', async () => {
    publicacionesMlAPI.paintColors.mockResolvedValue({ data: { count: 1, color: null } });
    // Painted azul on its own; its product is rojo.
    respond({ ...ITEMS_RESPONSE, items: [{ ...ITEMS[0], color_marcado: 'azul', color_propio: 'azul', color_producto: 'rojo' }], total: 1 });
    const user = userEvent.setup();
    await page();
    expect(firstRow()).toHaveAttribute('title', 'Color: Info');
    firstRow().focus();
    await user.keyboard('0');
    await waitFor(() => expect(publicacionesMlAPI.paintColors).toHaveBeenCalledWith({ item_ids: ['MLA1100000001'], color: null }));
    await waitFor(() => expect(firstRow()).toHaveAttribute('title', 'Color: Urgente'));
  });

  it('paints a publication with no product too: its color is its own', async () => {
    publicacionesMlAPI.paintColors.mockResolvedValue({ data: { count: 1, color: 'rojo' } });
    const user = userEvent.setup();
    await page();
    screen.getByText('MLA1100000003').closest('tr').focus();
    await user.keyboard('1');
    await waitFor(() => expect(publicacionesMlAPI.paintColors).toHaveBeenCalledWith({ item_ids: ['MLA1100000003'], color: 'rojo' }));
  });

  it('F7 / F6 step through Global and the teams, and say which layer is on', async () => {
    const user = userEvent.setup();
    await page();
    await screen.findByRole('button', { name: /^Capa de color/ });
    await user.keyboard('{F7}');
    await waitFor(() => expect(lastParams()).toMatchObject({ equipo_id: '12' }));
    expect(await screen.findByText('Capa: Ventas')).toBeInTheDocument();
    await user.keyboard('{F6}');
    await waitFor(() => expect(lastParams()).not.toHaveProperty('equipo_id'));
  });
});

describe("Productos' price-list exports (S12c)", () => {
  const EXPORT_PERMISSIONS = [
    'productos.exportar_vista_actual',
    'productos.exportar_rebate',
    'productos.exportar_web_transferencia',
    'productos.exportar_clasica',
    'productos.exportar_pvp',
  ];

  beforeEach(() => {
    api.post.mockClear();
    api.post.mockResolvedValue({ data: 'xlsx' });
    window.URL.createObjectURL = vi.fn(() => 'blob:x');
    window.URL.revokeObjectURL = vi.fn();
  });

  it("exports the linked products of the filtered publications, resolved as a bulk action's set", async () => {
    await page('/ml-publicaciones?q=router&estado=active');
    await userEvent.click(screen.getByRole('button', { name: /Listas de precios/ }));
    expect(await screen.findByText(/productos vinculados a las publicaciones de los filtros actuales/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Exportar Vista Actual' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/exportar-vista-actual?page=1&page_size=10000', { item_ids: [4101, 4102] }, { responseType: 'blob' }));
    expect(publicacionesMlAPI.productIds.mock.calls.at(-1)[0]).toMatchObject({ q: 'router', estado: 'active' });
  });

  it('offers only the kinds the user may export', async () => {
    denied = new Set(['productos.exportar_rebate', 'productos.exportar_pvp']);
    await page();
    await userEvent.click(screen.getByRole('button', { name: /Listas de precios/ }));

    expect(await screen.findByRole('button', { name: 'Clásica' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Rebate ML' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'PVP' })).not.toBeInTheDocument();
  });

  it('has no button without any export permission', async () => {
    denied = new Set(EXPORT_PERMISSIONS);
    await page();

    expect(screen.queryByRole('button', { name: /Listas de precios/ })).not.toBeInTheDocument();
  });
});

describe("Productos' Sin MLA in the Producto view", () => {
  const productCalls = () => publicacionesMlAPI.products.mock.calls.map(([params]) => params);
  const sinMlaGroup = () => screen.findByRole('group', { name: 'Sin MLA' });
  const products = async (entry) => {
    renderWithRouter(<PublicacionesML />, { initialEntries: [entry] });
    await screen.findByText('Router Archer AX55');
  };

  beforeEach(() => {
    publicacionesMlAPI.products.mockReset();
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse(undefined, { total: 120, sin_mla_count: 37 }) });
    publicacionesMlAPI.stats.mockResolvedValue({
      data: { ...STATS_RESPONSE, stats: { ...STATS_RESPONSE.stats, sin_mla: 37, sin_mla_con_stock: 20, sin_mla_sin_stock: 17, sin_mla_nuevos: 3 } },
    });
  });

  it('a stat card counts them and lists them on click, clearing the publication filters (S12d4c)', async () => {
    const user = userEvent.setup();
    await products('/ml-publicaciones?vista=producto&estado=active&marcas=TP-Link');
    expect(publicacionesMlAPI.stats.mock.calls.at(-1)[0]).toMatchObject({ tarjetas_sin_mla: true });
    const total = within(await sinMlaGroup()).getByRole('button', { name: 'Total: 37' });
    expect(total).toHaveAttribute('aria-pressed', 'false');
    await user.click(total);
    await waitFor(() =>
      expect(productCalls().at(-1)).toEqual({ marcas: 'TP-Link', con_mla: false, orden: 'titulo', dir: 'asc', limit: 50, offset: 0 }),
    );
    expect(within(await sinMlaGroup()).getByRole('button', { name: 'Total: 37' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: 'Con Precio: 35' })); // any other card leaves Sin MLA
    await waitFor(() => expect(productCalls().at(-1).con_mla).toBeUndefined());
  });

  it('hides what counts or changes publications: the KPI strip and "Pausar / activar"', async () => {
    await products('/ml-publicaciones?vista=producto&mla=sin_mla');
    expect(screen.queryByRole('region', { name: 'Indicadores de las publicaciones' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Pausar \/ activar/ })).not.toBeInTheDocument();
  });

  it('is only the Producto view: leaving it drops the filter', async () => {
    const user = userEvent.setup();
    await products('/ml-publicaciones?vista=producto&mla=sin_mla');
    await user.click(screen.getByRole('button', { name: 'Publicaciones' }));
    expect(screen.queryByRole('group', { name: 'Sin MLA' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Producto' }));
    await screen.findByText('Router Archer AX55');
    await waitFor(() => expect(productCalls().at(-1).con_mla).toBeUndefined());
  });
});

describe("the panels' Precios tab: one table, a row per plan (S2)", () => {
  // What Productos' listing sends: Calcular opens the pricing on it.
  const LISTED = { item_id: 4101, descripcion: 'Router Archer AX55', codigo: 'ARCHER-AX55', costo: 10000, moneda_costo: 'ARS', iva: 21, tn_price: 99999 };
  // GET /productos/{item_id}: the prices the table shows.
  const PRODUCT = {
    item_id: 4101,
    codigo: 'ARCHER-AX55',
    descripcion: 'Router Archer AX55',
    precio_lista_ml: 12345.5,
    markup: 21.5,
    precio_3_cuotas: 13000,
    precio_pvp: 15000,
  };
  beforeEach(() => {
    productosAPI.listar.mockReset();
    productosAPI.listar.mockResolvedValue({ data: { productos: [LISTED], total: 1 } });
    preciosAPI.obtenerProducto.mockResolvedValue({ data: PRODUCT });
    preciosAPI.setRapido.mockClear();
    publicacionesMlAPI.detail.mockImplementation(() => Promise.resolve({ data: { ...DETAIL_LINKED, row: ITEMS[0] } }));
  });
  // The table, once the listing's own request (Calcular, the Tienda Nube price) has arrived too.
  const plans = async (panelName = /Detalle de/) => {
    const panel = await screen.findByRole('complementary', { name: panelName });
    const table = await within(panel).findByRole('table', { name: 'Precios por plan' });
    await waitFor(() => expect(within(panel).getByRole('row', { name: /^Web transferencia/ })).toHaveTextContent('99.999,00'));
    return table;
  };

  it("a publication's Precios tab shows Lista ML and PVP of each plan once, and no separate list group", async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?sel=MLA1100000001&tab=precios'] });
    const table = await plans();
    expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual(['Plan', 'Lista ML', 'PVP']);
    expect(await within(table).findAllByText('$ 12.345,50')).toHaveLength(1);
    expect(within(table).getAllByText('$ 15.000,00')).toHaveLength(1);
    expect(screen.queryByRole('region', { name: 'Precios de la lista' })).not.toBeInTheDocument();
  });

  it('edits a price in its plan row, saves it and reads the prices again', async () => {
    const user = userEvent.setup();
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?sel=MLA1100000001&tab=precios'] });
    const table = await plans();
    await user.click(await within(table).findByRole('button', { name: 'Editar Clásica' }));
    const input = within(table).getByRole('textbox', { name: 'Clásica' });
    await user.clear(input);
    const read = preciosAPI.obtenerProducto.mock.calls.length;
    preciosAPI.obtenerProducto.mockResolvedValue({ data: { ...PRODUCT, precio_lista_ml: 16000 } });
    const listed = productosAPI.listar.mock.calls.filter(([params]) => params.item_ids === '4101').length;
    await user.type(input, '16000{Enter}');
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith(expect.objectContaining({ item_id: 4101, precio: 16000 })));
    expect(await screen.findByText(/^Precio guardado/)).toBeInTheDocument();
    await waitFor(() => expect(preciosAPI.obtenerProducto.mock.calls.length).toBeGreaterThan(read));
    // The listing too, so Calcular opens on the saved prices.
    await waitFor(() => expect(productosAPI.listar.mock.calls.filter(([params]) => params.item_ids === '4101').length).toBeGreaterThan(listed));
    expect(await within(table).findByText('$ 16.000,00')).toBeInTheDocument();
  });

  it('without a price edit permission the table reads only: no editor, no Calcular', async () => {
    canEditPrices = false;
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?sel=MLA1100000001&tab=precios'] });
    const table = await plans();
    expect(await within(table).findByText('$ 12.345,50')).toBeInTheDocument();
    expect(within(table).queryByRole('button', { name: /^Editar/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Calcular/ })).not.toBeInTheDocument();
  });

  it('the Agrupado tree asks no offsets: it has no price columns', async () => {
    canSeeMargin = true;
    offsetsGananciaAPI.vigentes.mockClear();
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado'] });
    await waitFor(() => expect(publicacionesMlAPI.groups).toHaveBeenCalled());
    expect(offsetsGananciaAPI.vigentes).not.toHaveBeenCalled();
  });

  it("Calcular, in the product's reference line, opens Productos' pricing modal on the product", async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?sel=MLA1100000001&tab=precios'] });
    await plans();
    const references = screen.getByRole('group', { name: 'Referencias del producto' });
    await userEvent.click(await within(references).findByRole('button', { name: 'Calcular el precio de Router Archer AX55' }));
    // PricingModalTesla, titled with the product as in Productos.
    await waitFor(() => expect(document.querySelector('.modal-tesla')).toHaveTextContent('Router Archer AX55'));
  });

  it("a product's Precios tab has the same table", async () => {
    publicacionesMlAPI.products.mockReset();
    publicacionesMlAPI.products.mockResolvedValue({ data: productsResponse() });
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=producto&prod=4101'] });
    const panel = await screen.findByRole('complementary', { name: 'Detalle del producto' });
    await userEvent.click(await within(panel).findByRole('tab', { name: 'Precios' }));
    const table = await plans('Detalle del producto');
    expect(within(table).getByText('$ 12.345,50')).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Calcular el precio de Router Archer AX55' })).toBeInTheDocument();
  });
});

describe('auditoria-stock S2: "Poner precios" left the page', () => {
  it('has no "Poner precios" button, even with every price and promotion permission', async () => {
    canSeeMargin = true;
    await page();
    expect(screen.queryByRole('button', { name: 'Poner precios' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Minimizar filtros' })).not.toBeInTheDocument();
  });
});

describe('auditoria-stock S9: the "Promo aplicada" filter', () => {
  const promoFacets = { ...FACETS, promo: { con_promo: 70, sin_promo: 165 } };
  const promoGroup = () => screen.getByRole('group', { name: 'Filtrar por promo aplicada' });

  it('offers Todas / Con promo aplicada / Sin promo aplicada with their counts', async () => {
    respond({ ...ITEMS_RESPONSE, facets: promoFacets });
    await page();
    const group = await waitFor(promoGroup);
    expect(within(group).getByRole('button', { name: 'Todas · 235', pressed: true })).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: 'Con promo aplicada · 70' })).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: 'Sin promo aplicada · 165' })).toBeInTheDocument();
  });

  it.each([
    ['Con promo aplicada · 70', 'con'],
    ['Sin promo aplicada · 165', 'sin'],
  ])('"%s" asks the list for promo_aplicada=%s, and a second click takes it off', async (name, value) => {
    const user = userEvent.setup();
    respond({ ...ITEMS_RESPONSE, facets: promoFacets });
    await page();
    await user.click(within(promoGroup()).getByRole('button', { name }));
    await waitFor(() => expect(lastParams()).toMatchObject({ promo_aplicada: value, offset: 0 }));
    await user.click(within(promoGroup()).getByRole('button', { name, pressed: true }));
    await waitFor(() => expect(lastParams()).not.toHaveProperty('promo_aplicada'));
  });

  it('reads it from the URL in every view', async () => {
    renderWithRouter(<PublicacionesML />, { initialEntries: ['/ml-publicaciones?vista=agrupado&promo_aplicada=sin'] });
    await waitFor(() => expect(publicacionesMlAPI.groups).toHaveBeenCalled());
    expect(publicacionesMlAPI.groups.mock.calls.at(-1)[0]).toMatchObject({ promo_aplicada: 'sin' });
    expect(within(promoGroup()).getByRole('button', { name: /^Sin promo aplicada/, pressed: true })).toBeInTheDocument();
  });

  it('an unknown value sends nothing', async () => {
    await page('/ml-publicaciones?promo_aplicada=quizas');
    expect(lastParams()).not.toHaveProperty('promo_aplicada');
  });

  it('keeps the promo_estado filter working beside it', async () => {
    await page('/ml-publicaciones?promo_estado=sin_aplicar&promo_aplicada=con');
    expect(lastParams()).toMatchObject({ con_promo_sin_aplicar: true, promo_aplicada: 'con' });
  });
});

describe('auditoria-stock L9: the store chips', () => {
  it('count the publications without an official store under "Sin tienda", with no "Tienda none" chip', async () => {
    await page();
    const stores = screen.getByRole('group', { name: 'Filtrar por tienda oficial' });
    expect(within(stores).getByRole('button', { name: 'Sin tienda · 35' })).toBeInTheDocument();
    expect(within(stores).queryByRole('button', { name: /none/ })).not.toBeInTheDocument();
  });
});

describe('auditoria-stock L8: "Promo aplicada" without the promotions database', () => {
  const promoGroup = () => screen.getByRole('group', { name: 'Filtrar por promo aplicada' });

  it('reads "—" on every promo chip when facets.promo is missing, never 0', async () => {
    await page();
    const group = promoGroup();
    for (const name of ['Todas', 'Con promo aplicada', 'Sin promo aplicada']) {
      expect(within(group).getByRole('button', { name: `${name} · —` })).toBeInTheDocument();
    }
    expect(within(group).queryByText('0')).not.toBeInTheDocument();
  });

  it('still filters by it', async () => {
    const user = userEvent.setup();
    await page();
    await user.click(within(promoGroup()).getByRole('button', { name: 'Con promo aplicada · —' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ promo_aplicada: 'con' }));
  });

  it('the other axes keep their counts, 0 included', async () => {
    await page();
    const stock = screen.getByRole('group', { name: 'Filtrar por stock' });
    expect(within(stock).getByRole('button', { name: 'Sin stock ERP · 0' })).toBeInTheDocument();
  });
});

describe('the ML Side Panel extension guide (extension-descarga S4, S7)', () => {
  const guia = () => screen.queryByRole('heading', { name: 'Extensión ML Side Panel' });

  it("the extension's 'Hay una versión nueva' link (?extension=guia) opens the guide", async () => {
    await page('/ml-publicaciones?extension=guia');
    expect(guia()).toBeInTheDocument();
  });

  it("the header's discreet entry opens it; the page alone does not", async () => {
    const user = userEvent.setup();
    await page();
    expect(guia()).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Extensión ML Side Panel' }));
    expect(guia()).toBeInTheDocument();
  });

  it("Alt+K without the extension: the toast's 'Cómo instalarla' opens the guide", async () => {
    const user = userEvent.setup();
    await page();
    await user.keyboard('{ArrowDown}{Alt>}k{/Alt}');
    await user.click(await screen.findByRole('button', { name: 'Cómo instalarla' }));
    expect(guia()).toBeInTheDocument();
  });

  it('the shortcuts help links to the guide', async () => {
    const user = userEvent.setup();
    await page();
    await user.click(screen.getByRole('button', { name: 'Atajos de teclado' }));
    await user.click(await screen.findByRole('button', { name: 'Descargar extensión y cómo instalarla' }));
    expect(guia()).toBeInTheDocument();
  });
});
