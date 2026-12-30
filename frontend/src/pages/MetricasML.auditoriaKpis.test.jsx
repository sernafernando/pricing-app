/**
 * The Métricas KPIs in the Auditoría de stock (owner 23/12: "auditoría de stock le falta todos los kpi de métricas"):
 * the same strip, asked to the same board with the same params, so one Período and one set of filters say the same
 * number in both screens. The audit's own filters drive them too, "Indicadores" hides them, the "Costos TP" and
 * "Publicidad" switches work as in Métricas, and neither the KPIs nor the audit wait for (or fall with) the other.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import MetricasML from './MetricasML';
import api from '../services/api';
import { stockAuditResponse } from '../test/visual/stockAuditFixtures';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { FUERA_BOARD_RESPONSE, TODO_BOARD_RESPONSE } from '../test/visual/metricasMlCanalFixtures';
import { ADS_KPIS } from '../components/metricasMl/adsFixtures';
import { withTp } from '../components/metricasMl/tpFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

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
const ML = ['ml_metricas.ver', 'ml_metricas.ver_ganancia'];
const FUERA = ['ventas_fuera.ver_metricas_pdf', 'ventas_fuera.ver_ganancia', 'ventas_fuera.ver_costo', 'ventas_fuera.ver_markup'];
const AUDIT_URL = '/ml-publications/view/stock-audit';
const BOARD_URL = '/ml-metricas/board';
const METRICAS_KPIS = 'Indicadores del período';
const STOCK_KPIS = 'Indicadores de la auditoría de stock';
const KPIS_KEY = 'publicaciones-ml.auditoria.kpis-ocultos';

const calls = (url) => api.get.mock.calls.filter(([called]) => called === url);
const RANKING_URL = '/ml-metricas/board/ranking-marcas';
const rankingParams = () => calls(RANKING_URL).at(-1)[1].params;
const boardParams = () => calls(BOARD_URL).at(-1)[1].params;
const strip = () => screen.getByRole('region', { name: METRICAS_KPIS });
const labels = () => [...strip().children].map((card) => card.querySelector('span').textContent);

const renderAt = (entry = '/auditoria-stock') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <MetricasML vistaFija={entry.startsWith('/auditoria-stock') ? 'auditoria' : null} />
    </MemoryRouter>,
  );
const loaded = () => waitFor(() => expect(strip().querySelector('[data-kpi-value]')).not.toBeNull());

let conIva;
let auditAnswer;
let boardAnswer;
const answerFor = (params) => {
  const base = { fuera: FUERA_BOARD_RESPONSE, todo: TODO_BOARD_RESPONSE }[params.canal] ?? BOARD_RESPONSE;
  const board = params.costos_tp ? withTp(base) : base;
  return Promise.resolve({ data: params.publicidad ? { ...board, kpis: { ...board.kpis, ads: ADS_KPIS } } : board });
};

beforeEach(() => {
  localStorage.clear();
  seedTiendasOficiales();
  granted.set = new Set([AUDIT, ...ML]);
  conIva = false;
  auditAnswer = () => Promise.resolve({ data: { ...stockAuditResponse(), can_see_sales: true, can_see_margin: true } });
  boardAnswer = answerFor;
  api.get.mockReset();
  api.get.mockImplementation((url, { params } = {}) => {
    if (url === AUDIT_URL) return auditAnswer();
    if (url === BOARD_URL) return boardAnswer(params);
    if (url === '/ml-publications/layouts/metricas') {
      return Promise.resolve({ data: { columns: { visibility: {}, order: [], opciones: { con_iva: conIva } }, preset_activo_id: null } });
    }
    if (url.startsWith('/ml-publications/layouts/')) return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: url === '/usuarios/pms' ? [] : {} });
  });
});
afterEach(() => resetTiendasOficiales());

describe('the same number in both screens', () => {
  // What the board is asked about, without how its rows are paged, sorted and counted.
  const OWN = ['limit', 'offset', 'sort', 'sort_dir', 'stock_anywhere_count', 'stock_by_row'];
  const asked = () => Object.fromEntries(Object.entries(boardParams()).filter(([key]) => !OWN.includes(key)));
  const visit = async (entry) => {
    const { unmount } = renderAt(entry);
    await loaded();
    const seen = { params: asked(), ranking: rankingParams(), cards: [...strip().children].map((card) => card.textContent) };
    unmount();
    api.get.mockClear();
    return seen;
  };

  it.each([
    ['nothing chosen', ''],
    ['a Período and a search', '?periodo=7d&q=epson'],
    ['product, store, status and type filters', '?periodo=3m&marcas=EPSON&categorias=Impresoras&pms=7&tienda=57997&estado=active&tipo_excluir=full'],
    ['Todo', '?canal=todo&tienda=57997'],
    ['Por fuera', '?canal=fuera&marcas=EPSON'],
    ['the row filters', '?stock=anywhere&ageing=over_60&alertas=sin_costo'],
  ])('%s', async (_, search) => {
    granted.set = new Set([AUDIT, ...ML, ...FUERA]);
    // The one difference on entry: "Solo con ventas" starts off in the audit.
    const metricas = await visit(`/metricas-ml${search}`);
    const audit = await visit(`/auditoria-stock${search}${search ? '&' : '?'}solo_ventas=1`);
    expect(audit.params).toEqual(metricas.params);
    // Stock is read by row in the audit, whose table counts so.
    const { stock_by_row: byRow, ...ranking } = audit.ranking;
    expect(byRow).toBe(search.includes('stock=') ? true : undefined);
    expect(ranking).toEqual(metricas.ranking);
    expect(audit.cards).toEqual(metricas.cards);
  });

  it('Por fuera with the "Con IVA" the user saved in Métricas', async () => {
    granted.set = new Set([AUDIT, ...ML, ...FUERA]);
    const without = await visit('/auditoria-stock?canal=fuera');
    conIva = true;
    const metricas = await visit('/metricas-ml?canal=fuera');
    const audit = await visit('/auditoria-stock?canal=fuera');
    expect(audit.cards).toEqual(metricas.cards);
    expect(audit.cards).not.toEqual(without.cards);
  });

  it.each([
    [true, 'con IVA'],
    [false, 'sin IVA'],
  ])('Por fuera the table follows the same saved VAT choice as the KPIs (con_iva %s)', async (saved, label) => {
    granted.set = new Set([AUDIT, ...ML, ...FUERA]);
    conIva = saved;
    renderAt('/auditoria-stock?canal=fuera');
    await loaded();
    await screen.findByRole('columnheader', { name: new RegExp(`^Facturado .* ${label}$`) });
    // Never a first answer with the other choice.
    for (const [, { params }] of calls(AUDIT_URL)) expect(params.con_iva).toBe(saved ? undefined : false);
    await userEvent.click(screen.getByRole('switch', { name: /IVA/ }));
    await waitFor(() => expect(calls(AUDIT_URL).at(-1)[1].params.con_iva).toBe(saved ? false : undefined));
  });

  it('what the table replaces never changes its KPIs, not even from a link', async () => {
    const plain = await visit('/auditoria-stock');
    const linked = await visit('/auditoria-stock?agrupar=publication&dimension=marca&orden=units_30d&dir=asc&alertas=sin_producto');
    expect(linked.params).toEqual(plain.params);
  });
});

describe("the audit's filters drive the Métricas KPIs", () => {
  it('Stock and Promo aplicada go to both requests', async () => {
    renderAt();
    await loaded();
    expect(boardParams()).not.toHaveProperty('promo_aplicada');
    expect(boardParams()).not.toHaveProperty('stock_by_row');
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por stock' })).getByRole('button', { name: /^Con stock, esté/ }));
    await userEvent.click(within(screen.getByRole('group', { name: 'Filtrar por promo aplicada' })).getByRole('button', { name: /^Con promo aplicada/ }));
    await waitFor(() => expect(boardParams()).toMatchObject({ promo_aplicada: 'con', stock: 'anywhere', stock_by_row: true }));
    expect(calls(AUDIT_URL).at(-1)[1].params).toMatchObject({ promo_aplicada: 'con', product_stock: 'anywhere' });
    await waitFor(() => expect(rankingParams()).toMatchObject({ promo_aplicada: 'con', stock: 'anywhere', stock_by_row: true }));
  });

  it('on Por fuera the store, status and type go by the products with such a publication', async () => {
    granted.set = new Set([AUDIT, ...ML, ...FUERA]);
    renderAt('/auditoria-stock?canal=fuera&tienda=57997&estado=active&tipo_excluir=full');
    await loaded();
    expect(boardParams()).toMatchObject({ canal: 'fuera', stores: '57997', pub_status: 'active', pub_type_exclude: 'full', fuera_by_publication: true });
    expect(rankingParams()).toMatchObject({ canal: 'fuera', stores: '57997', pub_status: 'active', pub_type_exclude: 'full', fuera_by_publication: true });
  });

  it('Métricas itself never sends them', async () => {
    renderAt('/metricas-ml?promo_aplicada=con&tienda=57997');
    await loaded();
    for (const key of ['promo_aplicada', 'stock_by_row', 'fuera_by_publication']) expect(boardParams()).not.toHaveProperty(key);
  });
});

describe('the Indicadores picker', () => {
  const picker = () => within(screen.getByRole('group', { name: 'Elegir indicadores visibles' }));

  it("lists Métricas' KPIs first and then the stock ones, each hideable, and asks nothing", async () => {
    renderAt();
    await loaded();
    await screen.findByRole('region', { name: STOCK_KPIS });
    await userEvent.click(screen.getByRole('button', { name: 'Indicadores' }));
    for (const name of ['Unidades vendidas', 'Facturado bruto', 'Total Gauss', 'Markup promedio', 'Cupones', 'Productos con ventas', 'Ageing promedio', 'Valor stock total']) {
      expect(picker().getByRole('checkbox', { name })).toBeChecked();
    }
    // Its amount is a badge of Total Gauss now, not a card of its own (owner 30/12).
    expect(picker().queryByRole('checkbox', { name: 'Sell out' })).toBeNull();
    const before = api.get.mock.calls.length;
    await userEvent.click(picker().getByRole('checkbox', { name: 'Facturado bruto' }));
    expect(labels()).not.toContain('Facturado bruto');
    expect(JSON.parse(localStorage.getItem(KPIS_KEY))).toEqual(['gross']);
    expect(localStorage.getItem('metricas-ml.kpis-ocultos')).toBeNull();
    expect(api.get.mock.calls).toHaveLength(before);
  });

  it('a stock card hidden before stays hidden and every Métricas KPI starts visible', async () => {
    localStorage.setItem(KPIS_KEY, JSON.stringify(['valor_erp']));
    renderAt();
    await loaded();
    const stock = within(await screen.findByRole('region', { name: STOCK_KPIS }));
    expect(stock.queryByText('Valor stock ERP')).toBeNull();
    expect(labels()).toEqual(expect.arrayContaining(['Unidades vendidas', 'Facturado bruto', 'Total Gauss']));
  });
});

describe('Comparar con, Costos TP and Publicidad', () => {
  it('both switches start off and Comparar con changes what the KPIs compare with', async () => {
    renderAt();
    await loaded();
    expect(screen.getByRole('switch', { name: 'Costos TP' })).toHaveAttribute('aria-checked', 'false');
    expect(within(screen.getByRole('group', { name: 'Publicidad' })).getByRole('button', { name: 'Sin publicidad' })).toHaveAttribute('aria-pressed', 'true');
    expect(boardParams()).not.toHaveProperty('costos_tp');
    expect(boardParams()).not.toHaveProperty('publicidad');
    const { comparar_con: before } = boardParams();
    const compare = within(screen.getByRole('group', { name: 'Comparar con' }));
    await userEvent.click(compare.getAllByRole('button').find((button) => button.getAttribute('aria-pressed') === 'false'));
    await waitFor(() => expect(boardParams().comparar_con).not.toBe(before));
  });

  it('Costos TP brings the Total TP card, whose count turns the "Sin costo" alert on for both', async () => {
    renderAt();
    await loaded();
    expect(labels()).not.toContain('Total TP');
    await userEvent.click(screen.getByRole('switch', { name: 'Costos TP' }));
    await waitFor(() => expect(labels()).toContain('Total TP'));
    expect(boardParams().costos_tp).toBe(true);
    await userEvent.click(within(strip()).getAllByRole('button')[0]);
    await waitFor(() => expect(boardParams().alerts).toBe('sin_costo'));
    await waitFor(() => expect(calls(AUDIT_URL).at(-1)[1].params).toMatchObject({ alerts: 'sin_costo', costos_tp: true }));
  });

  it('a TP request the API refuses says why and turns the switch back off', async () => {
    boardAnswer = (params) => (params.costos_tp ? Promise.reject({ response: { status: 503, data: {} } }) : answerFor(params));
    renderAt();
    await loaded();
    await userEvent.click(screen.getByRole('switch', { name: 'Costos TP' }));
    await waitFor(() => expect(screen.getByRole('switch', { name: 'Costos TP' })).toHaveAttribute('aria-checked', 'false'));
    screen.getByRole('alert');
    await loaded();
  });

  it('Publicidad subtracts the ads and shows its panels', async () => {
    renderAt();
    await loaded();
    await userEvent.click(within(screen.getByRole('group', { name: 'Publicidad' })).getByRole('button', { name: 'Restar Ads de publicaciones' }));
    await waitFor(() => expect(boardParams().publicidad).toBe('mla'));
    expect(await screen.findByRole('region', { name: 'Publicidad restada' })).toHaveTextContent('$ 17.516.239,51');
    expect(within(strip()).getAllByText('Ajustado')).toHaveLength(2);
  });
});

describe('the permissions are the Métricas ones', () => {
  it('with the audit permission alone: no board request, KPI, switch nor option of Métricas', async () => {
    granted.set = new Set([AUDIT]);
    renderAt();
    await screen.findByRole('region', { name: STOCK_KPIS });
    expect(calls(BOARD_URL)).toEqual([]);
    expect(screen.queryByRole('region', { name: METRICAS_KPIS })).toBeNull();
    for (const name of ['Comparar con', 'Publicidad']) expect(screen.queryByRole('group', { name })).toBeNull();
    expect(screen.queryByRole('switch', { name: 'Costos TP' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Indicadores' }));
    expect(within(screen.getByRole('group', { name: 'Elegir indicadores visibles' })).getAllByRole('checkbox')).toHaveLength(6);
  });

  it('without the profit view: the KPIs, no switch, and the margin cards say there is no permission', async () => {
    granted.set = new Set([AUDIT, 'ml_metricas.ver']);
    boardAnswer = () => Promise.resolve({ data: { ...BOARD_RESPONSE, can_see_margin: false } });
    renderAt();
    await loaded();
    screen.getByRole('group', { name: 'Comparar con' });
    expect(screen.queryByRole('group', { name: 'Publicidad' })).toBeNull();
    expect(screen.queryByRole('switch', { name: 'Costos TP' })).toBeNull();
    expect(strip()).not.toHaveTextContent('14.120.900');
  });
});

describe('neither load waits for the other nor falls with it', () => {
  it('the audit shows while the board never answers', async () => {
    boardAnswer = () => new Promise(() => {});
    renderAt();
    await screen.findByRole('region', { name: STOCK_KPIS });
    await screen.findByRole('table', { name: 'Auditoría de stock' });
  });

  it('the KPIs show while the audit never answers', async () => {
    auditAnswer = () => new Promise(() => {});
    renderAt();
    await loaded();
    expect(screen.queryByRole('region', { name: STOCK_KPIS })).toBeNull();
  });

  it('a failed board leaves the audit whole and says the KPIs failed', async () => {
    boardAnswer = () => Promise.reject({ response: { status: 500, data: {} } });
    renderAt();
    await screen.findByText('Error al cargar las métricas.');
    await screen.findByRole('region', { name: STOCK_KPIS });
    await screen.findByRole('table', { name: 'Auditoría de stock' });
  });

  it('a failed audit leaves the Métricas KPIs whole', async () => {
    auditAnswer = () => Promise.reject({ response: { status: 500, data: {} } });
    renderAt();
    await loaded();
    expect(labels()).toContain('Facturado bruto');
    expect((await screen.findAllByRole('alert')).length).toBeGreaterThan(0);
  });

  it('paging, sorting or drilling the audit never asks the KPIs again', async () => {
    renderAt();
    await loaded();
    const before = calls(BOARD_URL).length;
    await userEvent.click(within(screen.getByRole('group', { name: 'Ver por' })).getByRole('button', { name: 'Producto' }));
    await waitFor(() => expect(calls(AUDIT_URL).at(-1)[1].params.nivel).toBe('producto'));
    expect(calls(BOARD_URL)).toHaveLength(before);
  });
});
