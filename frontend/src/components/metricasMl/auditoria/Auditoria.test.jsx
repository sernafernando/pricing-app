/**
 * The Auditoría of Métricas ML (metricas-auditoria S4, S5), ported from Publicaciones ML's "Auditoría de stock" view:
 * what `useMetricasAuditoria` asks `/view/stock-audit` and `/view/items` for, and what `AuditoriaValorStock` and
 * `AuditoriaTable` draw. The level, drill and sort are the hook's own state, driven here through the UI ("Ver por",
 * a drill, a header) instead of the URL. Layout is the visual suite's job.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../../../test/renderWithRouter';
import { publicacionesMlAPI } from '../../../services/api';
import { mlPublicationsPresetsAPI } from '../../../services/mlPublicationsPresets';
import { exportAuditoriaStockExcel } from './exportStockAudit';
import useMetricasAuditoria from './useMetricasAuditoria';
import AuditoriaValorStock from './AuditoriaValorStock';
import AuditoriaTable from './AuditoriaTable';
import { AUDIT_NOTEBOOK_ITEMS, AUDIT_ORPHAN, stockAuditLevelResponse, stockAuditResponse } from '../../../test/visual/stockAuditFixtures';

// The columns are the user's saved layout of the view (pubml-columnas-presets S2): the server is mocked here.
vi.mock('../../../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: {
    getLayout: vi.fn(),
    saveLayout: vi.fn(),
    list: vi.fn(),
    create: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
  },
}));

// dnd-kit's gestures do not run in jsdom: a picker drag ends through its DndContext's own `onDragEnd`, by `id`.
const dragEnd = vi.hoisted(() => ({}));
vi.mock('@dnd-kit/core', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    DndContext: ({ id, onDragEnd, children }) => {
      dragEnd[id] = onDragEnd;
      return children;
    },
  };
});

vi.mock('../../../services/api', () => ({
  default: {
    get: vi.fn(() => Promise.resolve({ data: [] })),
    post: vi.fn(() => Promise.resolve({ data: {} })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
  publicacionesMlAPI: { stockAudit: vi.fn(), items: vi.fn() },
  registerAuthFailureHandler: vi.fn(),
}));

vi.mock('./exportStockAudit', () => ({ exportAuditoriaStockExcel: vi.fn() }));

// Everything is allowed; the sales (`ml_metricas.ver`) and the margin (`ml_metricas.ver_ganancia`) per test.
let canSeeMargin = true;
let canSeeKpis = true;
vi.mock('../../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: (permiso) => {
      if (permiso === 'ml_metricas.ver_ganancia') return canSeeMargin;
      if (permiso === 'ml_metricas.ver') return canSeeKpis;
      return true;
    },
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

const gated = (body) => ({ ...body, can_see_sales: canSeeKpis, can_see_margin: canSeeKpis && canSeeMargin });
const NO_FILTERS = { marcas: [], categorias: [], subcategorias: [], pms: [] };

// The hook's last answer, for what no control offers (a sort the user may not ask for, as a saved preset could).
let current = null;

function Harness({ periodLabel, ...props }) {
  const audit = useMetricasAuditoria({
    canal: 'ml',
    searchQuery: '',
    productFilters: NO_FILTERS,
    ocultarSinStock: false,
    enabled: true,
    ...props,
  });
  current = audit;
  return (
    <>
      <AuditoriaValorStock audit={audit} />
      <AuditoriaTable audit={audit} periodLabel={periodLabel} />
    </>
  );
}

const LEVEL_LABELS = { marca: 'Marca', categoria: 'Categoría', producto: 'Producto' };
const auditCalls = () => publicacionesMlAPI.stockAudit.mock.calls.map(([params]) => params);
const table = () => screen.getByRole('table', { name: 'Auditoría de stock' });
const levels = () => within(screen.getByRole('group', { name: 'Ver por' }));
const valorStock = () => within(screen.getByRole('region', { name: 'Indicadores de la auditoría de stock' }).parentElement);
const headers = () => within(table()).getAllByRole('columnheader').map((th) => th.textContent);
const rowOf = (name) => within(table()).getByText(name, { selector: 'span' }).closest('tr');
const cell = (row, key) => row.querySelector(`td[data-column="${key}"]`);
const savedAudit = () => mlPublicationsPresetsAPI.saveLayout.mock.calls.filter(([vista]) => vista === 'auditoria').at(-1)?.[1];

// The product-level tests pick "Ver por: Producto"; the audit opens on Marca (auditoria-stock-niveles S1).
const audit = async ({ nivel = 'producto', ...props } = {}) => {
  renderWithRouter(<Harness {...props} />);
  await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalled());
  const shell = within(await screen.findByRole('table', { name: 'Auditoría de stock' }));
  if (nivel !== 'marca') {
    await userEvent.click(levels().getByRole('button', { name: LEVEL_LABELS[nivel] }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel }));
  }
  await shell.findByText(/^(Notebook Demo|PC Demo)/, { selector: 'span' }).catch(() => null);
  return shell;
};

// The first ventas of a row: the brand/notebook's own, patched.
const withVentas = (patch) => {
  const body = stockAuditResponse();
  const [first, ...rest] = body.rows;
  publicacionesMlAPI.stockAudit.mockResolvedValue({ data: gated({ ...body, rows: [{ ...first, ventas: { ...first.ventas, ...patch } }, ...rest] }) });
};

beforeEach(() => {
  canSeeMargin = true;
  canSeeKpis = true;
  current = null;
  localStorage.clear();
  publicacionesMlAPI.items.mockReset();
  publicacionesMlAPI.items.mockImplementation((params) =>
    Promise.resolve({ data: params?.item_ids ? AUDIT_NOTEBOOK_ITEMS : { items: [], total: 0 } }),
  );
  publicacionesMlAPI.stockAudit.mockReset();
  // The backend's own word on what the caller sees, as `_read_stock_audit` answers it on canal=ml.
  publicacionesMlAPI.stockAudit.mockImplementation(() => Promise.resolve({ data: gated(stockAuditResponse()) }));
  Object.values(mlPublicationsPresetsAPI).forEach((fn) => fn.mockReset());
  mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: null, preset_activo_id: null });
  mlPublicationsPresetsAPI.saveLayout.mockImplementation((vista, body) => Promise.resolve(body));
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
});

describe('S3-S7: the audit', () => {
  it('asks the audit for the page by Valor total, biggest first, with the page filters', async () => {
    await audit({ searchQuery: 'notebook', productFilters: { ...NO_FILTERS, marcas: ['DEMO'] } });
    expect(auditCalls().at(-1)).toEqual({ q: 'notebook', marcas: 'DEMO', nivel: 'producto', orden: 'valor_total', dir: 'desc', limit: 50, offset: 0 });
  });

  it('draws one row per base product, the rate line and the KPI cards', async () => {
    const t = await audit();
    expect(t.getByText('Notebook Demo 14 i5 8GB 512GB')).toBeInTheDocument();
    expect(t.getByText('Cartucho Demo 01 negro')).toBeInTheDocument();
    expect(screen.getByText('$ 1.450,00')).toBeInTheDocument();
    expect(screen.getByText('Valor a costo SI sin IVA')).toBeInTheDocument();
    expect(valorStock().getByText('USD 24.247')).toBeInTheDocument();
    expect(valorStock().getByText('Con stock sin publicación activa')).toBeInTheDocument();
    expect(screen.getByText(/de 3 productos/)).toBeInTheDocument();
  });

  it('notes where the base row Full stock comes from: "de variantes", "del pack x2" (never under the sales)', async () => {
    const t = await audit();
    expect(t.getByText('12 de variantes')).toBeInTheDocument();
    expect(t.getByText('50 del pack x2')).toBeInTheDocument();
    expect(t.queryByText('36 del pack x2')).not.toBeInTheDocument(); // the cartridge's 30D sales from its pack
  });

  it('groups the columns Stock / Valor stock / Ventas / Markup / Resultado, Tipo and Estado included', async () => {
    await audit();
    const all = headers();
    for (const name of ['Stock (unidades)', 'Valor stock (USD · ARS)', 'Ventas (unidades)', 'Markup c/ SO', 'Resultado', 'Tipo', 'Estado', 'Actual', 'Real 30D', 'Total Gauss 30D']) {
      expect(all.some((text) => text.includes(name))).toBe(true);
    }
  });

  it('without ml_metricas.ver_ganancia: no markup nor Total Gauss column', async () => {
    canSeeMargin = false;
    await audit();
    const all = headers();
    expect(all.some((text) => text.includes('Markup'))).toBe(false);
    expect(all.some((text) => text.includes('Total Gauss'))).toBe(false);
    expect(all.some((text) => text.includes('Ventas'))).toBe(true);
  });

  it('opening a product asks its publications from /items with its params and shows them under it', async () => {
    const user = userEvent.setup();
    const t = await audit();
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    expect(await t.findByText('MLA1900000001')).toBeInTheDocument();
    expect(publicacionesMlAPI.items.mock.calls.at(-1)[0]).toMatchObject({ item_ids: '9001', limit: 100, offset: 0 });
    expect(t.getByText('Notebook Demo 14 i5 16GB 512GB')).toBeInTheDocument();
    expect(t.getByText('Promo aplicada')).toBeInTheDocument();
  });

  it('the publications under a product are asked for the same period (date_from / date_to)', async () => {
    const user = userEvent.setup();
    const t = await audit({ dateFrom: '2026-12-01', dateTo: '2026-12-07' });
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    await t.findByText('MLA1900000001');
    expect(publicacionesMlAPI.items.mock.calls.at(-1)[0]).toMatchObject({ item_ids: '9001', date_from: '2026-12-01', date_to: '2026-12-07' });
  });

  it('a publication shows the units of the period, and the period units column sorts the audit', async () => {
    const user = userEvent.setup();
    publicacionesMlAPI.items.mockImplementation((params) =>
      Promise.resolve({
        data: params?.item_ids
          ? { ...AUDIT_NOTEBOOK_ITEMS, items: AUDIT_NOTEBOOK_ITEMS.items.map((item) => ({ ...item, unidades_periodo: 77 })) }
          : { items: [], total: 0 },
      }),
    );
    const t = await audit({ periodLabel: '3M' });
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    const publication = (await t.findByText('MLA1900000001')).closest('tr');
    expect(within(publication).getAllByText('77').length).toBeGreaterThan(0);
    await user.click(within(table()).getByRole('button', { name: /^Ventas 3M/ }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ orden: 'unidades_periodo', dir: 'desc' }));
  });

  it('with the 30D period the table has no period units column repeating the 30D one', async () => {
    await audit({ periodLabel: '30D' });
    expect(within(table()).queryByRole('button', { name: /^Ventas 30D/ })).toBeNull();
    expect(within(table()).getAllByRole('button', { name: /^30D/ })).toHaveLength(1);
  });

  it('a sortable header sorts the audit by its key', async () => {
    const user = userEvent.setup();
    await audit();
    // Stock's ERP is the first "ERP" header (Valor stock's is the second).
    await user.click(within(table()).getAllByRole('button', { name: /^ERP/ })[0]);
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ orden: 'unidades_erp', dir: 'desc' }));
  });

  it('a sales sort without ml_metricas.ver falls back to Valor total (no 403)', async () => {
    canSeeKpis = false;
    await audit();
    act(() => current.setSortTo({ key: 'unidades_30d', dir: 'desc' }));
    expect(auditCalls().at(-1)).toMatchObject({ orden: 'valor_total', dir: 'desc' });
    expect(auditCalls().some((params) => params.orden === 'unidades_30d')).toBe(false);
  });
});

describe('L6: hideable columns, remembered', () => {
  it('hiding a column in the picker drops it and remembers it, on the server (pubml-columnas-presets S2)', async () => {
    const user = userEvent.setup();
    await audit();
    await user.click(screen.getByRole('button', { name: /Columnas/ }));
    await user.click(screen.getByRole('checkbox', { name: 'Tendencia de ventas' }));
    await waitFor(() => expect(headers().filter((text) => text === 'Tendencia')).toHaveLength(1));
    await waitFor(() => expect(savedAudit()?.columns.visibility).toMatchObject({ units_trend: false, descripcion: true }), { timeout: 2000 });
  });

  it('opens with the layout saved for the audit, and its columns reorder freely (pubml-columnas-presets S1, owner 09/12)', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: { visibility: { tipo: false }, order: [] }, preset_activo_id: null });
    await audit();
    expect(mlPublicationsPresetsAPI.getLayout).toHaveBeenCalledWith('auditoria');
    await waitFor(() => expect(headers()).not.toContain('Tipo'));
    await userEvent.click(screen.getByRole('button', { name: /Columnas/ }));
    act(() => dragEnd['column-order']({ active: { id: 'facturado_30d' }, over: { id: 'estado' } }));
    await waitFor(() => {
      const keys = [...table().querySelectorAll('th[data-column]')].map((th) => th.getAttribute('data-column'));
      expect(keys.indexOf('facturado_30d')).toBeLessThan(keys.indexOf('unidades_erp'));
    });
    await waitFor(() => expect(savedAudit()?.columns.order.slice(0, 4)).toEqual(['descripcion', 'tipo', 'facturado_30d', 'estado']), {
      timeout: 2000,
    });
  });
});

describe('L9: stock without cost', () => {
  const noCost = {
    ...AUDIT_ORPHAN,
    key: 'p9301',
    product_item_id: 9301,
    descripcion: 'Mochila Demo sin costo',
    costo: null,
    erp: { unidades: 6, usd: null, ars: null },
    full: { unidades: 0, usd: null, ars: null },
    total: { unidades: 6, usd: null, ars: null },
    sin_costo: true,
  };
  const withNoCost = (count) => {
    const body = stockAuditResponse([noCost]);
    return { ...body, kpis: { ...body.kpis, productos_sin_costo: count } };
  };

  it('its value cells read "—", never 0', async () => {
    publicacionesMlAPI.stockAudit.mockResolvedValue({ data: withNoCost(1) });
    const t = await audit();
    const row = t.getByText('Mochila Demo sin costo').closest('tr');
    for (const key of ['valor_erp', 'valor_full', 'valor_total']) expect(cell(row, key).textContent).toBe('—');
    expect(row.textContent).not.toMatch(/\$ 0\b/);
  });

  it.each([
    [1, '1 producto sin costo'],
    [3, '3 productos sin costo'],
  ])('with %i the KPI cards say "%s"', async (count, note) => {
    publicacionesMlAPI.stockAudit.mockResolvedValue({ data: withNoCost(count) });
    await audit();
    expect(valorStock().getByText(new RegExp(`^${note}`))).toBeInTheDocument();
  });

  it('with none there is no note', async () => {
    await audit();
    expect(valorStock().queryByText(/sin costo/)).not.toBeInTheDocument();
  });

  it('a value the BNA rate cannot reach reads "—" in the card', async () => {
    const body = stockAuditResponse();
    publicacionesMlAPI.stockAudit.mockResolvedValue({
      data: { ...body, tipo_cambio: null, kpis: { ...body.kpis, total: { unidades: 184, usd: 24246.9, ars: null } } },
    });
    await audit();
    const total = valorStock().getByText('Valor stock total').closest('div').parentElement;
    expect(within(total).getByText('—')).toBeInTheDocument();
  });
});

describe('promos-fila S2: the Promos aplicadas column', () => {
  it('shows a green tag with the publications with an applied promo and a red one with those without', async () => {
    await audit();
    expect(headers().some((text) => text.includes('Promos'))).toBe(true);
    const notebook = within(rowOf('Notebook Demo 14 i5 8GB 512GB'));
    expect(notebook.getByLabelText('2 publicaciones con promo aplicada')).toHaveTextContent('2');
    expect(notebook.getByLabelText('3 publicaciones sin promo aplicada')).toHaveTextContent('3');
  });

  it('a side with no publication is not drawn, and a product without publications shows nothing', async () => {
    await audit();
    const cartridge = within(rowOf('Cartucho Demo 01 negro'));
    expect(cartridge.getByLabelText('2 publicaciones sin promo aplicada')).toBeInTheDocument();
    expect(cartridge.queryByLabelText(/con promo aplicada/)).not.toBeInTheDocument();
    expect(within(rowOf(AUDIT_ORPHAN.descripcion)).queryByLabelText(/promo aplicada/)).not.toBeInTheDocument();
  });

  it('a variant counts its own publications', async () => {
    const user = userEvent.setup();
    const t = await audit();
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    const variant = within(rowOf('Notebook Demo 14 i5 16GB 512GB'));
    expect(variant.getByLabelText('1 publicación con promo aplicada')).toBeInTheDocument();
    expect(variant.getByLabelText('2 publicaciones sin promo aplicada')).toBeInTheDocument();
  });

  it('without the promotions database it reads "—", never 0', async () => {
    const body = stockAuditResponse();
    publicacionesMlAPI.stockAudit.mockResolvedValue({
      data: { ...body, rows: body.rows.map((row) => ({ ...row, promo_counts: null })) },
    });
    await audit();
    expect(within(rowOf('Notebook Demo 14 i5 8GB 512GB')).getByTitle('Promociones no disponibles')).toHaveTextContent('—');
    expect(within(table()).queryByLabelText(/promo aplicada/)).not.toBeInTheDocument();
  });

  it('its header sorts the audit by the publications with an applied promo, most first', async () => {
    const user = userEvent.setup();
    await audit();
    await user.click(within(table()).getByRole('button', { name: /^Promos/ }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ orden: 'promos_aplicadas', dir: 'desc' }));
  });

  it('can be hidden in the picker, and it is remembered', async () => {
    const user = userEvent.setup();
    await audit();
    await user.click(screen.getByRole('button', { name: /Columnas/ }));
    await user.click(screen.getByRole('checkbox', { name: 'Promos aplicadas' }));
    await waitFor(() => expect(headers().some((text) => text.includes('Promos'))).toBe(false));
    await waitFor(() => expect(savedAudit()?.columns.visibility).toMatchObject({ promos_aplicadas: false }), { timeout: 2000 });
  });
});

describe('L7: Exportar a Excel', () => {
  beforeEach(() => {
    exportAuditoriaStockExcel.mockReset();
    exportAuditoriaStockExcel.mockResolvedValue(undefined);
  });

  it('downloads every row of the audit with its filters, level and sort, not the page', async () => {
    const user = userEvent.setup();
    await audit({ searchQuery: 'notebook' });
    await user.click(within(table()).getAllByRole('button', { name: /^ERP/ })[0]);
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ orden: 'unidades_erp' }));
    await user.click(screen.getByRole('button', { name: 'Exportar Excel' }));
    await waitFor(() => expect(exportAuditoriaStockExcel).toHaveBeenCalledTimes(1));
    expect(exportAuditoriaStockExcel).toHaveBeenCalledWith({ q: 'notebook', nivel: 'producto', orden: 'unidades_erp', dir: 'desc' });
  });

  it("shows the backend's refusal", async () => {
    const user = userEvent.setup();
    exportAuditoriaStockExcel.mockRejectedValue(new Error('La consulta tardó demasiado: acotá los filtros o reintentá.'));
    await audit();
    await user.click(screen.getByRole('button', { name: 'Exportar Excel' }));
    expect(await screen.findByText('La consulta tardó demasiado: acotá los filtros o reintentá.')).toBeInTheDocument();
  });
});

describe('rotacion S2: Última venta, Ageing and Cobertura (S5: no Rotación (veces))', () => {
  it('groups Última venta, Ageing and Cobertura under "Rotación", without "Veces"', async () => {
    await audit();
    const all = headers();
    for (const name of ['Rotación', 'Última venta', 'Ageing', 'Cobertura']) {
      expect(all.some((text) => text.includes(name))).toBe(true);
    }
    expect(all.some((text) => text.includes('Veces'))).toBe(false);
  });

  it("shows each product's last sale, its ageing and its days of coverage", async () => {
    await audit();
    const notebook = within(rowOf('Notebook Demo 14 i5 8GB 512GB'));
    expect(notebook.getByText(/^16\/11/)).toBeInTheDocument();
    expect(notebook.getByText('2 d')).toBeInTheDocument();
    // its own numbers: 50 in stock, 24 sold in 30 days -> 62,5 days
    expect(notebook.getByLabelText('Días de cobertura')).toHaveTextContent('63 d');
  });

  it("every figure of the group says it is the whole product's, without filters (L2)", async () => {
    await audit();
    const notebook = within(rowOf('Notebook Demo 14 i5 8GB 512GB'));
    const whole = /del producto completo, sin filtros/;
    expect(notebook.getByText(/^16\/11/).closest('[title]')).toHaveAttribute('title', expect.stringMatching(whole));
    expect(notebook.getByText('2 d')).toHaveAttribute('title', expect.stringMatching(whole));
    expect(notebook.getByLabelText('Días de cobertura')).toHaveAttribute('title', expect.stringMatching(whole));
  });

  it('stock without sales lasts forever: ∞', async () => {
    await audit();
    const coverage = within(rowOf(AUDIT_ORPHAN.descripcion)).getByLabelText('Días de cobertura');
    expect(coverage).toHaveTextContent('∞');
    expect(coverage).toHaveAttribute('title', '4 en stock y ninguna venta en 30 días: no se agota al ritmo actual, del producto completo, sin filtros');
  });

  it('a variant shows its own coverage', async () => {
    const user = userEvent.setup();
    const t = await audit();
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    expect(within(rowOf('Notebook Demo 14 i5 16GB 512GB')).getByLabelText('Días de cobertura')).toHaveTextContent('45');
  });

  it('a publication shows its own last sale and ageing', async () => {
    const user = userEvent.setup();
    const t = await audit();
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    const publication = within((await t.findByText('MLA1900000001')).closest('tr'));
    expect(publication.getByText(/^14\/11/)).toBeInTheDocument();
  });

  it.each([
    ['Cobertura', 'cobertura', 'desc'],
    ['Ageing', 'ageing', 'desc'],
    ['Última venta', 'ultima_venta', 'asc'],
  ])('the %s header sorts the audit by %s, the worst first', async (header, orden, dir) => {
    const user = userEvent.setup();
    await audit();
    await user.click(within(table()).getByRole('button', { name: new RegExp(`^${header}`) }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ orden, dir }));
  });

  it('without ml_metricas.ver there is no Rotación column', async () => {
    canSeeKpis = false;
    await audit();
    expect(headers().some((text) => /Rotación|Cobertura|Ageing|Última venta/.test(text))).toBe(false);
  });

  it('each column can be hidden in the picker, and it is remembered', async () => {
    const user = userEvent.setup();
    await audit();
    await user.click(screen.getByRole('button', { name: /Columnas/ }));
    await user.click(screen.getByRole('checkbox', { name: 'Días de cobertura' }));
    await waitFor(() => expect(headers().some((text) => text.includes('Cobertura'))).toBe(false));
    await waitFor(() => expect(savedAudit()?.columns.visibility).toMatchObject({ cobertura: false }), { timeout: 2000 });
    for (const name of ['Última venta', 'Ageing']) {
      expect(screen.getByRole('checkbox', { name })).toBeInTheDocument();
    }
    expect(screen.queryByRole('checkbox', { name: 'Rotación (veces)' })).not.toBeInTheDocument();
  });
});

// auditoria-ventas-erp-full L2 (owner: "no comprendo que representa cada uno"): Cobertura carries its unit, and the
// header and every cell explain the formula with the row's own numbers.
describe('auditoria-ventas-erp-full L2: Cobertura explained', () => {
  const owners = { stock_actual: 1341, vendidas_30d: 43, dias_cobertura: 935.6, rotacion: 0.03, stock_promedio: 1341, stock_promedio_dias: 12 };

  it('Cobertura reads "936 d" and its tooltip is the formula with the row\'s numbers', async () => {
    withVentas(owners);
    await audit();
    const el = within(rowOf('Notebook Demo 14 i5 8GB 512GB')).getByLabelText('Días de cobertura');
    expect(el).toHaveTextContent('936 d');
    expect(el.getAttribute('title')).toBe(
      'Días que alcanza el stock al ritmo de venta de 30 días: 1.341 ÷ (43 ÷ 30) = 936 días (≈ 31 meses), del producto completo, sin filtros',
    );
  });

  it('with stock and no sale, Cobertura says why it is ∞ with the row\'s stock', async () => {
    withVentas({ ...owners, vendidas_30d: 0, dias_cobertura: null, cobertura_infinita: true });
    await audit();
    const el = within(rowOf('Notebook Demo 14 i5 8GB 512GB')).getByLabelText('Días de cobertura');
    expect(el.getAttribute('title')).toBe('1.341 en stock y ninguna venta en 30 días: no se agota al ritmo actual, del producto completo, sin filtros');
  });

  it('the Cobertura header explains what it is', async () => {
    await audit();
    const th = within(table()).getAllByRole('columnheader').find((h) => h.textContent.includes('Cobertura'));
    expect(within(th).getByTitle(/^Días que alcanza el stock al ritmo de venta de los últimos 30 días: stock ÷ \(vendidas en 30 días ÷ 30\)/)).toBeInTheDocument();
  });

  it('a brand row explains its own sums the same way', async () => {
    publicacionesMlAPI.stockAudit.mockImplementation((params) => Promise.resolve({ data: stockAuditLevelResponse(params) }));
    const t = await audit({ nivel: 'marca' });
    await t.findByText('DEMO', { selector: 'span' });
    const coverage = within(rowOf('DEMO')).getByLabelText('Días de cobertura');
    expect(coverage).toHaveTextContent(/^\d[\d.]* d$/);
    expect(coverage.getAttribute('title')).toMatch(/^Días que alcanza el stock al ritmo de venta de 30 días: [\d.]+ ÷ \([\d.]+ ÷ 30\) = /);
  });
});

// The verifier's probes (rotacion S1/S2/L1): a never-sold product's ageing, "—" for a division by zero, and the
// permission gate on the picker and the sort.
describe('rotacion S2: edge cases', () => {
  it('a never-sold product shows its ageing from the publication date', async () => {
    withVentas({ ultima_venta: null, ultima_venta_dias: null, ageing_dias: 70 });
    await audit();
    expect(within(rowOf('Notebook Demo 14 i5 8GB 512GB')).getByText('70 d')).toBeInTheDocument();
  });

  it('no stock and no sale: coverage reads "—" (never 0, never ∞)', async () => {
    withVentas({ dias_cobertura: null, cobertura_infinita: false });
    await audit();
    const row = rowOf('Notebook Demo 14 i5 8GB 512GB');
    expect(within(row).queryByLabelText('Días de cobertura')).not.toBeInTheDocument();
    expect(row.textContent).not.toContain('∞');
  });

  it('with sales but without margin the three columns are in the table', async () => {
    canSeeMargin = false;
    await audit();
    const h = headers().join('|');
    for (const name of ['Última venta', 'Ageing', 'Cobertura']) expect(h).toContain(name);
  });

  it('without ml_metricas.ver the picker does not offer the Rotación columns', async () => {
    canSeeKpis = false;
    const user = userEvent.setup();
    await audit();
    await user.click(screen.getByRole('button', { name: /Columnas/ }));
    for (const name of ['Última venta', 'Ageing', 'Días de cobertura']) {
      expect(screen.queryByRole('checkbox', { name })).not.toBeInTheDocument();
    }
  });

  it('a cobertura sort without ml_metricas.ver falls back to the default sort', async () => {
    canSeeKpis = false;
    await audit();
    act(() => current.setSortTo({ key: 'cobertura', dir: 'desc' }));
    expect(auditCalls().at(-1).orden).toBe('valor_total');
    expect(auditCalls().some((params) => params.orden === 'cobertura')).toBe(false);
  });

  it('a cobertura sort with ml_metricas.ver is sent as is', async () => {
    await audit();
    act(() => current.setSortTo({ key: 'cobertura', dir: 'asc' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ orden: 'cobertura', dir: 'asc' }));
  });
});

describe('auditoria-stock-niveles S1: Marca > Categoría levels', () => {
  beforeEach(() => {
    publicacionesMlAPI.stockAudit.mockImplementation((params) => Promise.resolve({ data: stockAuditLevelResponse(params) }));
  });
  const openAt = () => audit({ nivel: 'marca' });

  it('opens on the Marca level: the request carries nivel=marca and the brands are the rows', async () => {
    const t = await openAt();
    expect(auditCalls()[0]).toMatchObject({ nivel: 'marca', orden: 'valor_total', dir: 'desc', limit: 50, offset: 0 });
    expect(auditCalls()[0]).not.toHaveProperty('grupo_marca');
    expect(await t.findByText('DEMO', { selector: 'span' })).toBeInTheDocument();
    expect(t.getByText('Sin marca', { selector: 'span' })).toBeInTheDocument();
    expect(levels().getByRole('button', { name: 'Marca', pressed: true })).toBeInTheDocument();
    expect(screen.getByText(/de 2 marcas/)).toBeInTheDocument();
  });

  it('the selector switches the top level', async () => {
    const user = userEvent.setup();
    const t = await openAt();
    await user.click(levels().getByRole('button', { name: 'Categoría' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'categoria' }));
    expect(await t.findByText('NOTEBOOKS', { selector: 'span' })).toBeInTheDocument();
    await user.click(levels().getByRole('button', { name: 'Producto' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'producto' }));
    expect(await t.findByText('Notebook Demo 14 i5 8GB 512GB')).toBeInTheDocument();
  });

  it('drilling into a brand asks its categories with grupo_marca, and the breadcrumb goes back', async () => {
    const user = userEvent.setup();
    const t = await openAt();
    await user.click(await t.findByRole('button', { name: 'Ver categorías de DEMO' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'categoria', grupo_marca: 'DEMO' }));
    expect(levels().getByRole('button', { name: 'Categoría', pressed: true })).toBeInTheDocument();
    const crumbs = within(screen.getByRole('navigation', { name: 'Nivel de la auditoría' }));
    // the way back names the brand as its row does, not by its key
    expect(await crumbs.findByText('Demo')).toBeInTheDocument();
    // a category row of the drilled level drills into its products with both keys
    await user.click(await t.findByRole('button', { name: 'Ver productos de INSUMOS' }));
    await waitFor(() =>
      expect(auditCalls().at(-1)).toMatchObject({ nivel: 'producto', grupo_marca: 'DEMO', grupo_categoria: 'INSUMOS' }),
    );
    const path = within(screen.getByRole('navigation', { name: 'Nivel de la auditoría' }));
    expect(await path.findByRole('button', { name: 'Demo' })).toBeInTheDocument();
    expect(await path.findByText('Insumos')).toBeInTheDocument();
    await user.click(within(screen.getByRole('navigation', { name: 'Nivel de la auditoría' })).getByRole('button', { name: 'Todas las marcas' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'marca' }));
    expect(auditCalls().at(-1)).not.toHaveProperty('grupo_marca');
    expect(auditCalls().at(-1)).not.toHaveProperty('grupo_categoria');
  });

  it('clicking a brand row drills down like its button', async () => {
    const user = userEvent.setup();
    const t = await openAt();
    await user.click(await t.findByText('DEMO', { selector: 'span' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'categoria', grupo_marca: 'DEMO' }));
  });

  it('a brand opens into its categories without a request; a category asks its products with its grupo', async () => {
    const user = userEvent.setup();
    const t = await openAt();
    await user.click(await t.findByRole('button', { name: 'Abrir DEMO' }));
    expect(t.getByText('NOTEBOOKS', { selector: 'span' })).toBeInTheDocument();
    expect(t.getByText('INSUMOS', { selector: 'span' })).toBeInTheDocument();
    expect(auditCalls()).toHaveLength(1);
    await user.click(t.getByRole('button', { name: 'Abrir INSUMOS' }));
    expect(await t.findByText('Cartucho Demo 01 negro')).toBeInTheDocument();
    expect(auditCalls().at(-1)).toMatchObject({
      nivel: 'producto',
      grupo_marca: 'DEMO',
      grupo_categoria: 'INSUMOS',
      orden: 'valor_total',
      dir: 'desc',
      limit: 100,
      offset: 0,
    });
    // a product inside it opens into its publications and variants as everywhere
    await user.click(t.getByRole('button', { name: 'Abrir Cartucho Demo 01 negro' }));
    expect(await t.findByText('Cartucho Demo 01 negro x2')).toBeInTheDocument();
    expect(publicacionesMlAPI.items.mock.calls.at(-1)[0]).toMatchObject({ item_ids: '9101', desglose_envio: true });
  });

  it('a header sorts the brands, and the products a category opens keep that sort', async () => {
    const user = userEvent.setup();
    const t = await openAt();
    await user.click(within(table()).getAllByRole('button', { name: /^ERP/ })[0]);
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'marca', orden: 'unidades_erp', dir: 'desc' }));
    await user.click(within(table()).getAllByRole('button', { name: /^ERP/ })[0]);
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'marca', orden: 'unidades_erp', dir: 'asc' }));
    await user.click(within(table()).getAllByRole('button', { name: /^ERP/ })[1]);
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'marca', orden: 'valor_erp' }));
    await user.click(await t.findByRole('button', { name: 'Abrir DEMO' }));
    await user.click(t.getByRole('button', { name: 'Abrir NOTEBOOKS' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'producto', grupo_categoria: 'NOTEBOOKS', orden: 'valor_erp' }));
  });

  it('a group without cost on some products still shows its costed value and says "N productos sin costo"', async () => {
    const user = userEvent.setup();
    const t = await openAt();
    await user.click(await t.findByRole('button', { name: 'Abrir Sin marca' }));
    // the cable has no cost: its category and brand say so, and their values are the costed part
    expect(within(rowOf('Sin categoría')).getByText('1 producto sin costo')).toBeInTheDocument();
    expect(within(rowOf('Sin marca')).getByText('1 producto sin costo')).toBeInTheDocument();
    // DEMO is its products' exact sum: notebook 21.000 + cartridge 806,90 + PC 2.440
    expect(within(rowOf('DEMO')).queryByText(/sin costo/)).not.toBeInTheDocument();
    expect(cell(rowOf('DEMO'), 'valor_total').textContent).toContain('24.247');
  });

  it('the Excel export carries the level and the drill', async () => {
    const user = userEvent.setup();
    exportAuditoriaStockExcel.mockReset();
    exportAuditoriaStockExcel.mockResolvedValue(undefined);
    const t = await openAt();
    await user.click(await t.findByRole('button', { name: 'Ver categorías de DEMO' }));
    await waitFor(() => expect(auditCalls().at(-1)).toMatchObject({ nivel: 'categoria', grupo_marca: 'DEMO' }));
    await user.click(screen.getByRole('button', { name: 'Exportar Excel' }));
    await waitFor(() => expect(exportAuditoriaStockExcel).toHaveBeenCalledTimes(1));
    expect(exportAuditoriaStockExcel).toHaveBeenCalledWith({ nivel: 'categoria', grupo_marca: 'DEMO', orden: 'valor_total', dir: 'desc' });
  });
});

describe('auditoria-stock-niveles S3, S4: "ERP n · Full n" under the sales and the coverage', () => {
  it('a brand row: its split; a sale without shipping data is a pickup, plain ERP with no warning (L3)', async () => {
    publicacionesMlAPI.stockAudit.mockImplementation((params) => Promise.resolve({ data: stockAuditLevelResponse(params) }));
    const t = await audit({ nivel: 'marca' });
    await t.findByText('DEMO', { selector: 'span' });
    const brand = rowOf('DEMO');
    // the sum of its products: notebook ERP 4 · Full 2 + cartridge ERP 6 · Full 3 (2 without shipping data) + PC 0
    expect(cell(brand, 'unidades_7d')).toHaveTextContent('ERP 10 · Full 5');
    expect(cell(brand, 'unidades_30d')).toHaveTextContent('ERP 45 · Full 22');
    for (const key of ['unidades_7d', 'unidades_30d']) {
      expect(within(cell(brand, key)).queryByTitle(/sin dato de envío/)).not.toBeInTheDocument();
      expect(cell(brand, key)).not.toHaveTextContent(/sin dato/);
    }
    expect(cell(rowOf('Sin marca'), 'unidades_7d')).toHaveTextContent('ERP 0 · Full 0');
  });

  it('auditoria-ventas-erp-full S1: a product row\'s sales say only where the stock left from, never "de variantes"', async () => {
    const t = await audit();
    for (const name of ['Notebook Demo 14 i5 8GB 512GB', 'Cartucho Demo 01 negro']) {
      const row = rowOf(name);
      for (const key of ['unidades_7d', 'unidades_30d']) {
        expect(cell(row, key)).toHaveTextContent(/ERP \d+ · Full \d+/);
        expect(cell(row, key)).not.toHaveTextContent(/de variantes|del pack|variante/);
      }
    }
    // the Full stock still says where its units are (that note is about stock, not sales)
    expect(t.getByText('12 de variantes')).toBeInTheDocument();
  });

  it('a product row and a pack (in base units, ERP + Full = the total shown)', async () => {
    const user = userEvent.setup();
    const t = await audit();
    const notebook = rowOf('Notebook Demo 14 i5 8GB 512GB');
    expect(cell(notebook, 'unidades_7d')).toHaveTextContent('ERP 4 · Full 2');
    expect(cell(notebook, 'unidades_30d')).toHaveTextContent('ERP 16 · Full 8');
    expect(within(notebook).queryByTitle(/sin dato de envío/)).not.toBeInTheDocument();
    await user.click(t.getByRole('button', { name: 'Abrir Cartucho Demo 01 negro' }));
    const pack = rowOf('Cartucho Demo 01 negro x2');
    // 4 packs in 7 days = 8 units: ERP 3 + Full 1 packs = 6 + 2 units
    expect(cell(pack, 'unidades_7d')).toHaveTextContent('8');
    expect(cell(pack, 'unidades_7d')).toHaveTextContent('ERP 6 · Full 2');
    expect(cell(pack, 'unidades_30d')).toHaveTextContent('ERP 24 · Full 12');
  });

  it('a publication row: the split of /items?desglose_envio=true, with no shipping warning (L3)', async () => {
    const user = userEvent.setup();
    const t = await audit();
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    const publication = (await t.findByText('MLA1900000001')).closest('tr');
    expect(publicacionesMlAPI.items.mock.calls.at(-1)[0]).toMatchObject({ item_ids: '9001', desglose_envio: true });
    expect(cell(publication, 'unidades_7d')).toHaveTextContent('ERP 3 · Full 1');
    expect(cell(publication, 'unidades_30d')).toHaveTextContent('ERP 12 · Full 3');
    expect(within(cell(publication, 'unidades_30d')).queryByTitle(/sin dato de envío/)).not.toBeInTheDocument();
  });

  it('coverage by origin, ∞ for stock without sales and "—" for none', async () => {
    await audit();
    // ERP 30 in stock over 16 ERP sales = 56 days; Full 20 over 8 Full sales = 75 days
    expect(cell(rowOf('Notebook Demo 14 i5 8GB 512GB'), 'cobertura')).toHaveTextContent('ERP 56 · Full 75');
    // another product, other numbers: ERP 80 over 29 = 83 days, Full 50 over 14 = 107 days
    expect(cell(rowOf('Cartucho Demo 01 negro'), 'cobertura')).toHaveTextContent('ERP 83 · Full 107');
    expect(cell(rowOf(AUDIT_ORPHAN.descripcion), 'cobertura')).toHaveTextContent('ERP ∞ · Full —');
  });

  it('ERP sales without ERP stock read out of stock: 0 days, never "—" (PR #2345 review)', async () => {
    const user = userEvent.setup();
    const t = await audit();
    await user.click(t.getByRole('button', { name: 'Abrir Notebook Demo 14 i5 8GB 512GB' }));
    // the 16GB variant sold 6 by ERP in 30 days and holds no ERP stock of its own; Full 12 over 2 Full sales
    expect(cell(rowOf('Notebook Demo 14 i5 16GB 512GB'), 'cobertura')).toHaveTextContent('ERP 0 · Full 180');
  });
});
