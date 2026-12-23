/**
 * The Auditoría de stock as a VIEW of Métricas ML (owner 21/12: "era usar métricas hacer una vista que cambie la tabla
 * a la de auditoría"): `<MetricasML vistaFija="auditoria" />`, mounted at /auditoria-stock. Same page -- Período,
 * search, filters, channel, Indicadores, panels, URL -- with the audit's table and its stock cards, the Período driving
 * its sales. The Métricas KPIs it also shows are MetricasML.auditoriaKpis.test.jsx's. Ported from the old AuditoriaStock screen's tests: the permission, the URL state, the
 * channel, the product filters and its facet. What the audit asks the server is useMetricasAuditoria's own tests.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import MetricasML from './MetricasML';
import appSource from '../App.jsx?raw';
import api from '../services/api';
import { stockAuditResponse } from '../test/visual/stockAuditFixtures';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

// Every request through the axios stub, so `api.get` answers (and records) by URL.
vi.mock('../services/api', () => {
  const get = vi.fn();
  return {
    default: { get, put: vi.fn(), post: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
    // The audit's table imports these from Publicaciones ML's cells; never called here.
    preciosAPI: {},
    promocionesAPI: {},
    offsetsGananciaAPI: {},
    mlItemOverridesAPI: {},
    productoBanlistAPI: {},
    productosPropiosAPI: {},
    publicacionesMlAPI: {
      stockAudit: (params, config) => get('/ml-publications/view/stock-audit', { params, ...config }),
      stockAuditFacets: (params, config) => get('/ml-publications/view/stock-audit/facets', { params, ...config }),
      items: (params, config) => get('/ml-publications/view/items', { params, ...config }),
    },
    productosAPI: {
      marcas: (params) => get('/productos/marcas', { params }),
      subcategorias: (params) => get('/productos/subcategorias', { params }),
      categorias: () => get('/productos/categorias'),
      pms: () => get('/usuarios/pms'),
    },
    registerAuthFailureHandler: vi.fn(),
  };
});

const granted = vi.hoisted(() => ({ set: new Set() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [...granted.set], tienePermiso: (code) => granted.set.has(code), cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const AUDIT = 'ml_publicaciones.ver_auditoria_stock';
const AUDIT_URL = '/ml-publications/view/stock-audit';
const FACETS_URL = '/ml-publications/view/stock-audit/facets';
const KPIS = 'Indicadores de la auditoría de stock';
const KPIS_KEY = 'publicaciones-ml.auditoria.kpis-ocultos';

const money = (value) => new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 }).format(value);
const calls = (url) => api.get.mock.calls.filter(([called]) => called === url);
const auditParams = () => calls(AUDIT_URL).at(-1)[1].params;
const boardParams = () => calls('/ml-metricas/board').at(-1)[1].params;
const strip = () => within(screen.getByRole('region', { name: KPIS }));
const cardOf = (label) => within(strip().getByText(label).closest('div').parentElement);

function Query() {
  return <output aria-label="query">{useLocation().search}</output>;
}

const renderAt = (entry = '/auditoria-stock', vistaFija = 'auditoria') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <MetricasML vistaFija={vistaFija} />
      <Query />
    </MemoryRouter>,
  );
// The audit view, with its first answer drawn.
const renderAudit = async (entry) => {
  const view = renderAt(entry);
  await screen.findByRole('region', { name: KPIS });
  return view;
};

let answer;
let facetPromo;
let presets;
beforeEach(() => {
  facetPromo = { con_promo: 7, sin_promo: 5 };
  presets = [];
  localStorage.clear();
  seedTiendasOficiales();
  granted.set = new Set([AUDIT, 'ml_metricas.ver', 'ml_metricas.ver_ganancia']);
  answer = { ...stockAuditResponse(), can_see_sales: true, can_see_margin: true };
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === AUDIT_URL) return Promise.resolve({ data: answer });
    if (url === FACETS_URL) return Promise.resolve({ data: { product: { marcas: ['Sony'], subcategorias: [] }, promo: facetPromo, stock: { con_stock: 11, sin_stock: 22, sin_dato: 3, anywhere: 14 } } });
    if (url === '/ml-metricas/board') return Promise.resolve({ data: BOARD_RESPONSE });
    if (url === '/ml-publications/layouts/auditoria') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: presets });
    return Promise.resolve({ data: url === '/usuarios/pms' ? [] : {} });
  });
});
afterEach(() => resetTiendasOficiales());

describe('the audit KPI cards (S1)', () => {
  it('draws the stock value ERP / Full / total in USD and ARS, the units, the products without an active publication and the promo counts', async () => {
    await renderAudit();
    const { kpis } = answer;
    for (const [label, value] of [
      ['Valor stock ERP', kpis.erp],
      ['Valor stock Full', kpis.full],
      ['Valor stock total', kpis.total],
    ]) {
      cardOf(label).getByText(`USD ${money(value.usd)}`);
      cardOf(label).getByText(`$ ${money(value.ars)}`);
    }
    const units = cardOf('Unidades');
    expect(units.getByText('ERP').parentElement).toHaveTextContent(`ERP${money(kpis.erp.unidades)}`);
    expect(units.getByText('Full').parentElement).toHaveTextContent(`Full${money(kpis.full.unidades)}`);
    expect(units.getByText('Total').parentElement).toHaveTextContent(`Total${money(kpis.total.unidades)}`);
    cardOf('Con stock sin publicación activa').getByText(
      `USD ${money(kpis.valor_sin_publicacion_activa.usd)} · $ ${money(kpis.valor_sin_publicacion_activa.ars)}`,
    );
    const promo = cardOf('Productos con stock');
    expect(promo.getByText('Con promo aplicada').parentElement).toHaveTextContent('Con promo aplicada1');
    expect(promo.getByText('Sin promo aplicada').parentElement).toHaveTextContent('Sin promo aplicada2');
  });

  it('the promo counts read "—" when the promotions database does not answer', async () => {
    answer.kpis = { ...answer.kpis, productos_con_promo_aplicada: null, productos_sin_promo_aplicada: null };
    await renderAudit();
    const promo = cardOf('Productos con stock');
    expect(promo.getByText('Con promo aplicada').parentElement).toHaveTextContent('Con promo aplicada—');
    expect(promo.getByText('Sin promo aplicada').parentElement).toHaveTextContent('Sin promo aplicada—');
  });

  it('says how many products have no cost, and the rate line', async () => {
    answer.kpis = { ...answer.kpis, productos_sin_costo: 3 };
    await renderAudit();
    screen.getByText(/^3 productos sin costo: su stock no suma a estos valores/);
    screen.getByText('Valor a costo SI sin IVA');
    screen.getByText(/Dólar BNA de hoy/);
  });
});

describe('hiding the cards with the Indicadores picker (S2)', () => {
  const openPicker = async () => userEvent.click(screen.getByRole('button', { name: 'Indicadores' }));

  it('with nothing stored every card is shown and the picker lists the six', async () => {
    await renderAudit();
    expect(strip().getAllByText(/^(Valor stock|Unidades|Con stock sin|Productos con stock)/)).toHaveLength(6);
    await openPicker();
    const group = within(screen.getByRole('group', { name: 'Elegir indicadores visibles' }));
    for (const name of ['Valor stock ERP', 'Valor stock Full', 'Valor stock total', 'Unidades', 'Con stock sin publicación activa', 'Productos con stock']) {
      expect(group.getByRole('checkbox', { name })).toBeChecked();
    }
  });

  it('hiding one leaves it out, is kept under the audit key and changes no request', async () => {
    await renderAudit();
    const before = calls(AUDIT_URL).length;
    await openPicker();
    await userEvent.click(within(screen.getByRole('group', { name: 'Elegir indicadores visibles' })).getByRole('checkbox', { name: 'Unidades' }));
    expect(strip().queryByText('Unidades')).toBeNull();
    strip().getByText('Valor stock total');
    expect(JSON.parse(localStorage.getItem(KPIS_KEY))).toEqual(['unidades']);
    expect(calls(AUDIT_URL)).toHaveLength(before);
  });

  it('what was hidden stays hidden on the next visit (the audit key it always had)', async () => {
    localStorage.setItem(KPIS_KEY, JSON.stringify(['valor_erp', 'promo']));
    await renderAudit();
    expect(strip().queryByText('Valor stock ERP')).toBeNull();
    expect(strip().queryByText('Productos con stock')).toBeNull();
    strip().getByText('Valor stock Full');
  });
});

describe('the Período drives the audit (S5)', () => {
  it('asks the audit for the page period, and again when it changes', async () => {
    await renderAudit();
    const first = auditParams();
    expect(first.date_from).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(first.date_to).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    await userEvent.click(within(screen.getByRole('region', { name: 'Período y búsqueda' })).getByRole('button', { name: '7d' }));
    await waitFor(() => expect(auditParams().date_from).not.toBe(first.date_from));
    const [from, to] = [new Date(auditParams().date_from), new Date(auditParams().date_to)];
    expect((to - from) / 86400000).toBe(6);
    expect(screen.getByLabelText('query')).toHaveTextContent('periodo=7d');
  });

  it('names the period figures by the period and adds the period units column', async () => {
    await renderAudit('/auditoria-stock?periodo=3m&nivel=producto');
    await screen.findByRole('table', { name: 'Auditoría de stock' });
    const headers = within(screen.getByRole('table', { name: 'Auditoría de stock' }))
      .getAllByRole('columnheader')
      .map((th) => th.textContent.trim());
    expect(headers).toEqual(expect.arrayContaining(['Ventas 3M', 'Facturado 3M', 'Total Gauss 3M']));
    expect(headers).not.toContain('Facturado 30D');
  });
});

describe('the filters (S9)', () => {
  it('the search goes to the audit as q', async () => {
    await renderAudit();
    await userEvent.type(screen.getByPlaceholderText('Buscar título, MLA, SKU/EAN o producto'), 'L3250');
    await waitFor(() => expect(auditParams().q).toBe('L3250'));
  });

  it('Marca / Categoría / Subcategoría / PM: a link with them narrows the audit, and the Marca list is the audit facet', async () => {
    await renderAudit('/auditoria-stock?q=tv&marcas=EPSON&categorias=Impresoras&subcategorias=12&pms=7');
    expect(auditParams()).toMatchObject({ q: 'tv', marcas: 'EPSON', categorias: 'Impresoras', subcategorias: '12', pms: '7' });
    await waitFor(() => expect(calls(FACETS_URL).at(-1)[1].params).toEqual({ q: 'tv', marcas: 'EPSON', categorias: 'Impresoras', subcategorias: '12', pms: '7' }));
    const filtros = within(screen.getByRole('group', { name: 'Filtros de producto' }));
    await userEvent.click(filtros.getByRole('button', { name: /^Marca/ }));
    await userEvent.click(await filtros.findByRole('checkbox', { name: 'Sony' }));
    await waitFor(() => expect(auditParams().marcas).toBe('EPSON,Sony'));
    expect(screen.getByLabelText('query')).toHaveTextContent('marcas=EPSON%2CSony');
  });

  it('a tplink.solo user has no Marca filter', async () => {
    granted.set = new Set([AUDIT, 'tplink.solo']);
    await renderAudit();
    const filtros = within(screen.getByRole('group', { name: 'Filtros de producto' }));
    expect(filtros.getByRole('button', { name: 'Categoría' })).toBeInTheDocument();
    expect(filtros.queryByRole('button', { name: 'Marca' })).toBeNull();
  });

  it('Tienda: a chip goes to the audit as tiendas, "Sin tienda" as none', async () => {
    await renderAudit();
    const tienda = within(screen.getByRole('group', { name: 'Filtrar por tienda oficial' }));
    expect(tienda.getByRole('button', { name: /^Gauss/ })).toBeInTheDocument();
    await userEvent.click(tienda.getByRole('button', { name: /^Gauss/ }));
    await waitFor(() => expect(auditParams().tiendas).toBe('57997'));
    await userEvent.click(tienda.getByRole('button', { name: /^Gauss/ }));
    await userEvent.click(tienda.getByRole('button', { name: /^Sin tienda/ }));
    await waitFor(() => expect(auditParams().tiendas).toBe('none'));
    expect(screen.getByLabelText('query')).toHaveTextContent('tienda=sin_tienda');
  });

  it('Estado and Tipo, with their exclusions, go to the audit as estado / tipo / estado_excluir / tipo_excluir', async () => {
    await renderAudit('/auditoria-stock?estado=active&tipo=clasica,premium&estado_excluir=closed&tipo_excluir=full');
    expect(auditParams()).toMatchObject({ estado: 'active', tipo: 'clasica,premium', estado_excluir: 'closed', tipo_excluir: 'full' });
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por estado de publicación' })).getByRole('button', { name: /^Pausada/ }));
    await waitFor(() => expect(auditParams().estado).toBe('active,paused'));
  });

  it('Promo aplicada: Con / Sin go to the audit as promo_aplicada and to the URL, and a link opens with it', async () => {
    await renderAudit();
    const chips = within(screen.getByRole('group', { name: 'Filtrar por promo aplicada' }));
    await userEvent.click(chips.getByRole('button', { name: /^Con promo aplicada/ }));
    await waitFor(() => expect(auditParams().promo_aplicada).toBe('con'));
    expect(screen.getByLabelText('query')).toHaveTextContent('promo_aplicada=con');
  });

  it('the Promo aplicada chips count what the audit facets say, also while a promo filter is on', async () => {
    await renderAudit('/auditoria-stock?promo_aplicada=con');
    const chips = within(screen.getByRole('group', { name: 'Filtrar por promo aplicada' }));
    await waitFor(() => expect(chips.getByRole('button', { name: /^Con promo aplicada/ })).toHaveTextContent('7'));
    expect(chips.getByRole('button', { name: /^Sin promo aplicada/ })).toHaveTextContent('5');
  });

  it('the Promo aplicada chips read "—" when the facets have no promo (the promotions database is down)', async () => {
    facetPromo = null;
    await renderAudit();
    const chips = within(screen.getByRole('group', { name: 'Filtrar por promo aplicada' }));
    await waitFor(() => expect(chips.getByRole('button', { name: /^Con promo aplicada/ })).toHaveTextContent('—'));
  });

  it('a link with promo_aplicada=sin opens with it', async () => {
    await renderAudit('/auditoria-stock?promo_aplicada=sin');
    expect(auditParams().promo_aplicada).toBe('sin');
  });

  const stock = () => within(screen.getByRole('group', { name: 'Filtrar por stock' }));

  it('Stock: "esté donde esté" goes to the table, the KPIs and the URL, each chip with the count of the audit rows and its meaning', async () => {
    await renderAudit();
    const anywhere = stock().getByRole('button', { name: /^Con stock, esté donde esté/ });
    await waitFor(() => expect(anywhere).toHaveTextContent('14'));
    expect(anywhere).toHaveAttribute('title', expect.stringContaining('Full'));
    expect(stock().getByRole('button', { name: /^Sin stock/ })).toHaveTextContent('22');
    await userEvent.click(anywhere);
    await waitFor(() => expect(auditParams().product_stock).toBe('anywhere'));
    await waitFor(() => expect(boardParams()).toMatchObject({ stock: 'anywhere', stock_by_row: true }));
    expect(calls(FACETS_URL).at(-1)[1].params.product_stock).toBe('anywhere');
    expect(screen.getByLabelText('query')).toHaveTextContent('stock=anywhere');
  });

  it('an old sin_stock=ocultar link opens with it on, and is rewritten', async () => {
    await renderAudit('/auditoria-stock?q=epson&sin_stock=ocultar');
    expect(stock().getByRole('button', { name: /^Con stock, esté donde esté/ })).toHaveAttribute('aria-pressed', 'true');
    expect(auditParams()).toMatchObject({ q: 'epson', product_stock: 'anywhere' });
    expect(screen.getByLabelText('query')).toHaveTextContent('stock=anywhere');
    expect(screen.getByLabelText('query')).not.toHaveTextContent('sin_stock');
  });

  it('Solo con ventas starts off, and Ageing and Alertas narrow the table and the KPIs alike', async () => {
    await renderAudit();
    expect(auditParams()).not.toHaveProperty('solo_con_ventas');
    await userEvent.click(screen.getByText('Solo con ventas en el período'));
    await waitFor(() => expect(auditParams().solo_con_ventas).toBe(true));
    await waitFor(() => expect(boardParams().solo_con_ventas).toBe(true));
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por ageing' })).getAllByRole('button')[0]);
    await waitFor(() => expect(auditParams().ageing).toBeTruthy());
    await waitFor(() => expect(boardParams().ageing).toBe(auditParams().ageing));
    await userEvent.click(within(screen.getByRole('group', { name: 'Alertas' })).getAllByRole('button')[0]);
    await waitFor(() => expect(auditParams().alerts).toBeTruthy());
    await waitFor(() => expect(boardParams().alerts).toBe(auditParams().alerts));
    expect(screen.queryByRole('button', { name: /^Sin producto/ })).toBeNull();
  });

  it('Limpiar filtros clears the audit filters too', async () => {
    await renderAudit('/auditoria-stock?q=epson&stock=anywhere&solo_ventas=1&promo_aplicada=con&tienda=57997&tipo_excluir=full');
    await userEvent.click(screen.getByRole('button', { name: /Limpiar filtros/ }));
    await waitFor(() => {
      const params = auditParams();
      for (const key of ['q', 'product_stock', 'solo_con_ventas', 'promo_aplicada', 'tiendas', 'tipo_excluir']) expect(params).not.toHaveProperty(key);
    });
    expect(screen.getByLabelText('query')).toHaveTextContent(/^$/);
  });

  it('with ML and Por fuera: the channel picker drives the audit sales; with the audit permission alone there is none, ML', async () => {
    granted.set = new Set([AUDIT, 'ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf']);
    const { unmount } = await renderAudit();
    await userEvent.click(within(screen.getByRole('group', { name: 'Canal' })).getByRole('button', { name: 'Todo' }));
    await waitFor(() => expect(auditParams().canal).toBe('todo'));
    expect(screen.getByLabelText('query')).toHaveTextContent('canal=todo');
    unmount();
    granted.set = new Set([AUDIT]);
    await renderAudit('/auditoria-stock?canal=todo');
    expect(screen.queryByRole('group', { name: 'Canal' })).toBeNull();
    expect(auditParams()).not.toHaveProperty('canal');
  });

  it('draws none of the board-only tools', async () => {
    await renderAudit();
    expect(screen.queryByRole('group', { name: 'Agrupar por' })).toBeNull();
    for (const name of [/Subir PDF/, 'Exportar CSV', 'Exportar a Sheets']) expect(screen.queryByRole('button', { name })).toBeNull();
  });

  it('with the audit permission alone: Stock, and none of the filters that need Métricas', async () => {
    granted.set = new Set([AUDIT]);
    await renderAudit('/auditoria-stock?solo_ventas=1&ageing=over_60&alertas=sin_costo&stock=anywhere');
    stock();
    for (const name of ['Filtrar por ageing', 'Alertas']) expect(screen.queryByRole('group', { name })).toBeNull();
    expect(screen.queryByText('Solo con ventas en el período')).toBeNull();
    expect(auditParams().product_stock).toBe('anywhere');
    for (const key of ['solo_con_ventas', 'ageing', 'alerts', 'costos_tp']) expect(auditParams()).not.toHaveProperty(key);
  });
});

describe('the table tools of Métricas', () => {
  it('a preset brings back its filters, level and sort; "Predeterminado" clears them, never "modificado" on entry', async () => {
    presets = [{ id: 5, nombre: 'Parado', alcance: 'propio', payload: { columns: null, params: { nivel: 'producto', orden: 'unidades_total', dir: 'desc', stock: 'anywhere', ageing: 'over_60' } } }];
    await renderAudit();
    await userEvent.click(await screen.findByRole('button', { name: 'Preset: Predeterminado' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Aplicar Parado' }));
    await waitFor(() => expect(auditParams()).toMatchObject({ nivel: 'producto', orden: 'unidades_total', product_stock: 'anywhere', ageing: 'over_60' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Preset: Parado' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Aplicar Predeterminado' }));
    await waitFor(() => {
      for (const key of ['product_stock', 'ageing']) expect(auditParams()).not.toHaveProperty(key);
      expect(auditParams().nivel).toBe('marca');
    });
    await screen.findByRole('button', { name: 'Preset: Predeterminado' });
  });

  const remembered = () => {
    presets = [{ id: 5, nombre: 'Parado', alcance: 'propio', payload: { columns: null, params: { nivel: 'producto', orden: 'unidades_total', dir: 'desc', stock: 'anywhere' } } }];
    const answerAll = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) =>
      url === '/ml-publications/layouts/auditoria' ? Promise.resolve({ data: { columns: null, preset_activo_id: 5 } }) : answerAll(url, config),
    );
  };

  it('the remembered preset is applied on entry: filters, level and sort', async () => {
    remembered();
    await renderAudit();
    // As in Métricas, a request may leave before the URL's filters arrive; the one shown is the last.
    await waitFor(() => expect(auditParams()).toMatchObject({ nivel: 'producto', orden: 'unidades_total', product_stock: 'anywhere' }));
    await screen.findByRole('button', { name: 'Preset: Parado' });
  });

  it('a link with filters wins over the remembered preset', async () => {
    remembered();
    await renderAudit('/auditoria-stock?ageing=over_60');
    await waitFor(() => expect(auditParams().ageing).toBe('over_60'));
    // The preset is known by now: it shows as modified, and none of its filters was asked.
    await screen.findByRole('button', { name: /^Preset: Parado.*modificado/ });
    for (const [, config] of calls(AUDIT_URL)) expect(config.params).not.toHaveProperty('product_stock');
  });

  it('Filas finas is kept under the key of Métricas', async () => {
    await renderAudit();
    await userEvent.click(screen.getByRole('button', { name: 'Filas finas' }));
    expect(screen.getByRole('button', { name: 'Filas finas' })).toHaveAttribute('aria-pressed', 'true');
    expect(localStorage.getItem('metricas-ml.filas-finas')).not.toBeNull();
  });

  it('Buscar en la tabla is there at Ver por Producto only', async () => {
    await renderAudit();
    await screen.findByRole('table', { name: 'Auditoría de stock' });
    expect(screen.queryByRole('button', { name: /buscar en la tabla/i })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Producto' }));
    await userEvent.click(await screen.findByRole('button', { name: /buscar en la tabla/i }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' }), 'demo{Enter}');
    await waitFor(() => expect(auditParams()).toMatchObject({ find: 'demo', nivel: 'producto' }));
  });

  it('Buscar en la tabla goes to the page of the match and marks its row', async () => {
    const answerAll = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) =>
      url === AUDIT_URL && config.params.find
        ? Promise.resolve({ data: { find: { total: 1, matches: [{ index: 120, key: '9001' }] } } })
        : answerAll(url, config),
    );
    answer = { ...answer, total: 300 };
    await renderAudit();
    await userEvent.click(screen.getByRole('button', { name: 'Producto' }));
    await userEvent.click(await screen.findByRole('button', { name: /buscar en la tabla/i }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' }), 'demo{Enter}');
    // Row 121 of the list, 50 a page: the third one.
    await waitFor(() => expect(calls(AUDIT_URL).filter(([, config]) => !config.params.find).at(-1)[1].params.offset).toBe(100));
    await waitFor(() => expect(document.querySelector('tr[data-find-match]')).toHaveTextContent('Notebook Demo 14'));
  });
});

describe('the panels picker (S5)', () => {
  it('lists only the panels the audit view draws', async () => {
    await renderAudit();
    await userEvent.click(screen.getByRole('button', { name: 'Paneles' }));
    const group = within(screen.getByRole('group', { name: 'Elegir y ordenar paneles' }));
    expect(group.getAllByRole('checkbox').map((box) => box.getAttribute('aria-label') ?? box.closest('label')?.textContent)).toHaveLength(9);
    for (const name of ['Filtros', 'Publicidad restada', 'Resumen', 'Ranking de marcas', 'Ventas por día', 'Envíos', 'Publicidad', 'Auditoría', 'Publicidad sin atribuir']) expect(group.getByRole('checkbox', { name })).toBeChecked();
  });
});

describe('Ranking de marcas (owner 23/12: "a la auditoría le falta el ranking de marcas")', () => {
  const LAYOUT = '/ml-publications/layouts/paneles_metricas';
  const panels = () => [...document.querySelectorAll('[data-panel]')].map((el) => el.dataset.panel);
  const saved = (columns) => {
    const answerAll = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) => (url === LAYOUT ? Promise.resolve({ data: { columns } }) : answerAll(url, config)));
  };
  const RANKING = 'ranking_marcas_auditoria';

  it('sits right under Resumen, visible', async () => {
    await renderAudit();
    expect(panels().slice(0, 3)).toEqual(['filtros', 'kpis', RANKING]);
    screen.getByRole('region', { name: 'Ranking de marcas' });
  });

  it('is visible and under Resumen for who saved a layout before, even with the one of Métricas removed', async () => {
    saved({ order: ['kpis', 'tabla', 'filtros', 'ranking_marcas', 'ventas_dia', 'envios'], visibility: { ranking_marcas: false, ventas_dia: false, envios: false }, plegados: ['ranking_marcas'] });
    await renderAudit();
    await waitFor(() => expect(panels()).toEqual(['kpis', RANKING, 'ventas_dia_auditoria', 'envios_auditoria', 'tabla', 'filtros']));
    screen.getByRole('region', { name: 'Ranking de marcas' });
  });

  it('removed in the audit, it stays removed', async () => {
    saved({ order: ['kpis', RANKING, 'tabla'], visibility: { [RANKING]: false } });
    await renderAudit();
    await waitFor(() => expect(panels()).not.toContain(RANKING));
  });

  it("Métricas lists and draws its own only, not the audit's", async () => {
    granted.set = new Set(['ml_metricas.ver', 'ml_metricas.ver_ganancia']);
    renderAt('/metricas-ml', null);
    await screen.findByRole('region', { name: 'Ranking de marcas' });
    expect(panels()).toContain('ranking_marcas');
    expect(panels()).not.toContain(RANKING);
    await userEvent.click(screen.getByRole('button', { name: 'Paneles' }));
    expect(within(screen.getByRole('group', { name: 'Elegir y ordenar paneles' })).getAllByRole('checkbox', { name: 'Ranking de marcas' })).toHaveLength(1);
  });

  it.each([
    ['the audit permission alone', [AUDIT]],
    ['tplink.solo', [AUDIT, 'ml_metricas.ver', 'tplink.solo']],
  ])('with %s there is none, nor its request', async (_, codes) => {
    granted.set = new Set(codes);
    await renderAudit();
    expect(screen.queryByRole('region', { name: 'Ranking de marcas' })).toBeNull();
    expect(calls('/ml-metricas/board/ranking-marcas')).toEqual([]);
  });
});

describe('the table and its tools (S3)', () => {
  it('shows the audit table with exactly one column picker, the header\'s, and its Exportar', async () => {
    await renderAudit();
    await screen.findByRole('table', { name: 'Auditoría de stock' });
    expect(screen.getAllByRole('button', { name: 'Columnas' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Indicadores' })).toHaveLength(1);
    screen.getByRole('button', { name: 'Exportar Excel' });
  });

  it('the header picker acts on the audit columns, the sparklines included', async () => {
    await renderAudit();
    await screen.findByRole('table', { name: 'Auditoría de stock' });
    await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
    const list = within(screen.getByRole('list', { name: 'Orden de las columnas' }));
    for (const label of ['Stock ERP', 'Valor total', 'Tendencia de ventas', 'Tendencia de markup']) expect(list.getByText(label)).toBeInTheDocument();
  });
});

describe('the view is the audit and nothing else (S5)', () => {
  it('of the board it asks the KPIs and the panels: no rotation, search nor board layout', async () => {
    await renderAudit();
    await screen.findByRole('table', { name: 'Auditoría de stock' });
    const urls = api.get.mock.calls.map(([url]) => String(url));
    expect([...new Set(urls.filter((url) => url.startsWith('/ml-metricas')))]).toEqual(['/ml-metricas/board/ranking-marcas', '/ml-metricas/board']);
    // Envíos asks once opened, under the same filters, as in Métricas.
    await userEvent.click(screen.getByRole('button', { name: 'Por tipo de envío' }));
    await waitFor(() => expect(calls('/ml-metricas/board/envios')).toHaveLength(1));
    expect(urls.filter((url) => url.includes('/view/rotacion'))).toEqual([]);
    expect(urls).not.toContain('/ml-publications/layouts/metricas');
    expect(api.get.mock.calls.filter(([url, config]) => url === '/ml-publications/presets' && config?.params?.vista === 'metricas')).toEqual([]);
  });

  it('without the audit permission: a notice and no audit request', () => {
    granted.set = new Set(['ml_metricas.ver']);
    renderAt();
    screen.getByText('No tenés permiso para ver la auditoría de stock.');
    expect(calls(AUDIT_URL)).toEqual([]);
    expect(calls(FACETS_URL)).toEqual([]);
  });

  it('the board view keeps its own KPI strip and table, and asks no audit', async () => {
    granted.set = new Set(['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'ml_metricas.ver_ganancia']);
    renderAt('/metricas-ml', null);
    await screen.findByRole('region', { name: 'Indicadores del período' });
    await screen.findByRole('table');
    expect(screen.queryByRole('region', { name: KPIS })).toBeNull();
    expect(calls('/ml-metricas/board').length).toBeGreaterThan(0);
    expect(calls(AUDIT_URL)).toEqual([]);
    screen.getByRole('button', { name: 'Exportar CSV' });
  });
});

describe('the route', () => {
  it('/auditoria-stock mounts Métricas ML with the audit view locked, behind the same permission', () => {
    const app = appSource;
    expect(app).toMatch(/function AuditoriaStock\(\) \{\s*return <MetricasML vistaFija="auditoria" \/>;/);
    expect(app).toMatch(/path: '\/auditoria-stock', component: AuditoriaStock, permiso: 'ml_publicaciones\.ver_auditoria_stock'/);
    expect(app).not.toMatch(/pages\/AuditoriaStock/);
  });
});
