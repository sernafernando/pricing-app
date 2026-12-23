/**
 * Regression probes of the Auditoría view of Métricas ML (`vistaFija="auditoria"`), from the independent verifier:
 * no board request but the KPIs' own, hiding KPIs changes neither the other cards nor any request, the Período reaches
 * the audit and its publication branches, the filters and the single column picker, "—" when the promotions are
 * unavailable, and the old links and the /auditoria-stock wrapper. The view's own tests are
 * MetricasML.auditoriaVista.test.jsx.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import MetricasML from './MetricasML';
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
const ITEMS_URL = '/ml-publications/view/items';

const calls = (url) => api.get.mock.calls.filter(([called]) => called === url);
const auditParams = () => calls(AUDIT_URL).at(-1)[1].params;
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
beforeEach(() => {
  facetPromo = { con_promo: 7, sin_promo: 5 };
  localStorage.clear();
  seedTiendasOficiales();
  granted.set = new Set([AUDIT, 'ml_metricas.ver', 'ml_metricas.ver_ganancia']);
  answer = { ...stockAuditResponse(), can_see_sales: true, can_see_margin: true };
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === AUDIT_URL) return Promise.resolve({ data: answer });
    if (url === FACETS_URL) return Promise.resolve({ data: { product: { marcas: ['Sony'], subcategorias: [] }, promo: facetPromo } });
    if (url === '/ml-metricas/board') return Promise.resolve({ data: BOARD_RESPONSE });
    if (url === '/ml-publications/layouts/auditoria') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: url === '/usuarios/pms' ? [] : {} });
  });
});
afterEach(() => resetTiendasOficiales());


// Every request the page made, whatever the verb.
const allCalls = () => [...api.get.mock.calls, ...api.put.mock.calls, ...api.post.mock.calls].map(([url]) => String(url));
const login = (...extra) => {
  granted.set = new Set([AUDIT, 'ml_metricas.ver', 'ml_metricas.ver_ganancia', ...extra]);
};
// The text of every card of the KPI strip, in order.
const cards = () => [...screen.getByRole('region', { name: KPIS }).children].map((card) => card.textContent);

// What /auditoria-stock mounts in App.jsx: a component of its own, not the /metricas-ml element.
function AuditoriaStock() {
  return <MetricasML vistaFija="auditoria" />;
}

describe('the audit view of Métricas ML, verifier probes', () => {
  it('asks no rotation, sales or ads endpoint, and the board for its KPIs and ranking only, even with every channel open', async () => {
    login('ventas_ml.ver_dashboard', 'ventas_fuera.ver_metricas_pdf');
    await renderAudit('/auditoria-stock?canal=todo');
    await screen.findByRole('table', { name: 'Auditoría de stock' });
    expect([...new Set(allCalls().filter((url) => /ml-metricas|rotacion|ventas|dashboard|ads/i.test(url)))].sort()).toEqual(['/ml-metricas/board', '/ml-metricas/board/ranking-marcas']);
    for (const [, config] of calls('/ml-metricas/board')) expect(config.params).toMatchObject({ limit: 1, offset: 0 });
  });

  it('hiding KPIs leaves the other cards identical and asks nothing; with all hidden there is no strip', async () => {
    await renderAudit();
    const before = allCalls().length;
    const full = cards();
    expect(full).toHaveLength(6);
    await userEvent.click(screen.getByRole('button', { name: 'Indicadores' }));
    const picker = () => within(screen.getByRole('group', { name: 'Elegir indicadores visibles' }));
    await userEvent.click(picker().getByRole('checkbox', { name: 'Valor stock Full' }));
    await userEvent.click(picker().getByRole('checkbox', { name: 'Productos con stock' }));
    expect(cards()).toEqual([full[0], full[2], full[3], full[4]]);
    expect(allCalls()).toHaveLength(before);
    for (const name of ['Valor stock ERP', 'Valor stock total', 'Unidades', 'Con stock sin publicación activa']) {
      await userEvent.click(picker().getByRole('checkbox', { name }));
    }
    expect(screen.queryByRole('region', { name: KPIS })).toBeNull();
    expect(allCalls()).toHaveLength(before);
    await userEvent.click(picker().getByRole('checkbox', { name: 'Valor stock Full' }));
    expect(cards()).toEqual([full[1]]);
    // The board's own choice is never touched.
    expect(localStorage.getItem('metricas-ml.kpis-ocultos')).toBeNull();
    expect(JSON.parse(localStorage.getItem(KPIS_KEY))).toHaveLength(5);
  });

  it('the Período reaches the audit and the publications a product opens into', async () => {
    await renderAudit();
    await userEvent.click(screen.getByRole('button', { name: 'Producto' }));
    await userEvent.click(within(screen.getByRole('region', { name: 'Período y búsqueda' })).getByRole('button', { name: '7d' }));
    await waitFor(() => expect(auditParams()).toMatchObject({ nivel: 'producto' }));
    const period = auditParams();
    await userEvent.click(await screen.findByRole('button', { name: /^Abrir Notebook Demo/ }));
    await waitFor(() => expect(calls(ITEMS_URL).length).toBeGreaterThan(0));
    const { date_from, date_to } = calls(ITEMS_URL).at(-1)[1].params;
    expect({ date_from, date_to }).toEqual({ date_from: period.date_from, date_to: period.date_to });
  });

  it('has exactly one column picker', async () => {
    await renderAudit();
    expect(screen.getAllByRole('button', { name: /^Columnas/ })).toHaveLength(1);
  });

  it('with the promotions unavailable the KPI card and the chips read "—"', async () => {
    answer.kpis = { ...answer.kpis, productos_con_promo_aplicada: null, productos_sin_promo_aplicada: null };
    facetPromo = null;
    await renderAudit();
    expect(cardOf('Productos con stock').getByText('Con promo aplicada').parentElement).toHaveTextContent('Con promo aplicada—');
    const chips = within(screen.getByRole('group', { name: 'Filtrar por promo aplicada' }));
    await waitFor(() => expect(chips.getAllByText('—').length).toBeGreaterThanOrEqual(2));
  });
});

describe('the old links and the /auditoria-stock wrapper', () => {
  const Where = () => {
    const { pathname, search } = useLocation();
    return <output aria-label="where">{pathname + search}</output>;
  };
  const at = (entry) =>
    render(
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/metricas-ml" element={<MetricasML />} />
          <Route path="/auditoria-stock" element={<AuditoriaStock />} />
        </Routes>
        <Where />
      </MemoryRouter>,
    );
  const where = () => screen.getByLabelText('where').textContent;

  it('an old sin_stock link lands on the audit view, on, and stays there', async () => {
    granted.set = new Set([AUDIT]);
    at('/metricas-ml?q=abc&canal=ml&sin_stock=ocultar');
    await screen.findByRole('region', { name: KPIS });
    await waitFor(() => expect(auditParams()).toMatchObject({ q: 'abc', ocultar_sin_stock: true }));
    expect(where().startsWith('/auditoria-stock')).toBe(true);
    expect(where()).toContain('sin_stock=ocultar');
    expect(screen.getByRole('switch', { name: 'Ocultar sin stock' })).toHaveAttribute('aria-checked', 'true');
    expect(calls('/ml-metricas/board')).toEqual([]);
  });

  it('with only the audit permission a plain /metricas-ml goes to the audit', async () => {
    granted.set = new Set([AUDIT]);
    at('/metricas-ml');
    await screen.findByRole('region', { name: KPIS });
    expect(where().startsWith('/auditoria-stock')).toBe(true);
  });

  it('an old audit tab link goes to the audit even with Métricas', async () => {
    granted.set = new Set([AUDIT, 'ml_metricas.ver']);
    at('/metricas-ml?tab=auditoria_valor');
    await screen.findByRole('region', { name: KPIS });
    expect(where().startsWith('/auditoria-stock')).toBe(true);
  });

  it('a plain /metricas-ml with Métricas stays on the board', async () => {
    granted.set = new Set([AUDIT, 'ml_metricas.ver']);
    at('/metricas-ml');
    await screen.findByRole('region', { name: 'Indicadores del período' });
    expect(where().startsWith('/metricas-ml')).toBe(true);
    expect(calls(AUDIT_URL)).toEqual([]);
  });
});
