/**
 * The Auditoría of Métricas ML (metricas-auditoria S4-S6) -- its panels (KPI cards, "Ocultar sin stock", the
 * audit table with "Ver por", presets, columns and export) with real CSS in real Chromium, over invented
 * `GET /view/stock-audit` and `/view/items` answers (`stockAuditFixtures`). Checks they fit a 1440 window in both
 * themes and, with `VITE_AUDITORIA_SHOTS_DIR`, takes the review screenshots.
 *
 *   VITE_AUDITORIA_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/metricasAuditoria.visual.test.jsx
 */
import { useState } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme, tokenColor } from './visualHelpers';
import { AuditoriaTable, AuditoriaValorStock, OcultarSinStock, useMetricasAuditoria } from '../../components/metricasMl/auditoria';
import { publicacionesMlAPI } from '../../services/api';
import { AUDIT_CARTRIDGE_ITEMS, AUDIT_NOTEBOOK_ITEMS, AUDIT_PACK_ITEMS, stockAuditLevelResponse } from './stockAuditFixtures';

const BRANCHES = { 9001: AUDIT_NOTEBOOK_ITEMS, 9101: AUDIT_CARTRIDGE_ITEMS, 9102: AUDIT_PACK_ITEMS };

const tienePermiso = () => true;
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../services/api', () => ({
  // The audit's table imports these from Publicaciones ML's cells; never called here.
  preciosAPI: {},
  promocionesAPI: {},
  offsetsGananciaAPI: {},
  mlItemOverridesAPI: {},
  productoBanlistAPI: {},
  productosPropiosAPI: {},
  productosAPI: {},
  default: { get: vi.fn(() => Promise.resolve({ data: {} })), put: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
  publicacionesMlAPI: { stockAudit: vi.fn(), items: vi.fn() },
  registerAuthFailureHandler: vi.fn(),
}));
// The audit's layout and presets live on the server: none saved here.
vi.mock('../../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: {
    getLayout: vi.fn(() => Promise.reject(new Error('none'))),
    saveLayout: vi.fn(() => Promise.resolve({ data: {} })),
    list: vi.fn(() => Promise.resolve({ data: [] })),
    create: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
  },
}));

const SHOTS_DIR = import.meta.env.VITE_AUDITORIA_SHOTS_DIR;
const WIDTH = 1440;

const NO_FILTERS = { marcas: [], categorias: [], subcategorias: [], pms: [] };

function Harness() {
  const [ocultar, setOcultar] = useState(false);
  const audit = useMetricasAuditoria({ canal: 'todo', searchQuery: '', productFilters: NO_FILTERS, ocultarSinStock: ocultar, enabled: true });
  return (
    <div
      data-shell
      style={{
        paddingTop: 'var(--cf-topbar-height)',
        paddingLeft: 'var(--cf-sidebar-width-collapsed)',
        display: 'flex',
        flexDirection: 'column',
        gap: 'var(--space-3)',
      }}
    >
      <OcultarSinStock value={ocultar} onChange={setOcultar} />
      <AuditoriaValorStock audit={audit} />
      <AuditoriaTable audit={audit} />
    </div>
  );
}

const frame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

const renderAudit = async ({ theme = 'light', height = 1100, ready = 'DEMO' } = {}) => {
  await page.viewport(WIDTH, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  window.scrollTo(0, 0);
  const screen = await render(<Harness />);
  await expect.element(screen.getByText(ready, { exact: true }).first()).toBeVisible();
  return screen;
};

const open = async (screen, name) => {
  await userEvent.click(screen.getByRole('button', { name: `Abrir ${name}` }));
  await frame();
};

const toProductLevel = async (screen) => {
  await userEvent.click(screen.getByRole('group', { name: 'Ver por' }).getByRole('button', { name: 'Producto' }));
  await expect.element(screen.getByText('Cartucho Demo 01 negro', { exact: true }).first()).toBeVisible();
};

const shoot = async (name) => {
  window.scrollTo(0, 0);
  await frame();
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

beforeEach(() => {
  localStorage.clear();
  publicacionesMlAPI.stockAudit.mockReset();
  publicacionesMlAPI.stockAudit.mockImplementation((params) => Promise.resolve({ data: stockAuditLevelResponse(params) }));
  publicacionesMlAPI.items.mockReset();
  publicacionesMlAPI.items.mockImplementation((params) =>
    Promise.resolve({ data: BRANCHES[params?.item_ids] ?? { items: [], total: 0, limit: 100, offset: 0 } }),
  );
});

describe('Auditoría in Métricas ML', () => {
  for (const theme of ['light', 'dark']) {
    it(`${WIDTH} ${theme}: the audit KPI cards, the Marca level open into a category and its products (S4, S5)`, async () => {
      const screen = await renderAudit({ theme });
      await open(screen, 'DEMO');
      await expect.element(screen.getByText('INSUMOS', { exact: true })).toBeVisible();
      await open(screen, 'INSUMOS');
      await expect.element(screen.getByText('Cartucho Demo 01 negro', { exact: true })).toBeVisible();
      // The six cards of the Métricas strip, the total value in the accent.
      const card = screen.getByRole('region', { name: 'Indicadores de la auditoría de stock' }).element();
      expect(card.children).toHaveLength(6);
      const total = card.querySelectorAll('[data-kpi-value]')[2];
      expect(getComputedStyle(total).color).toBe(tokenColor('--cf-accent-blue'));
      // The page never scrolls sideways: the table does, in its own scroller.
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(WIDTH);
      await shoot(`metricas-auditoria-${theme}`);
      screen.unmount();
    });
  }

  for (const theme of ['light', 'dark']) {
    it(`${WIDTH} ${theme}: products open into variants and publications; Rotación ends at Cobertura (S5)`, async () => {
      const screen = await renderAudit({ theme, height: 1500 });
      await toProductLevel(screen);
      await open(screen, 'Notebook Demo 14 i5 8GB 512GB');
      await expect.element(screen.getByText('MLA1900000001')).toBeVisible();
      await open(screen, 'Cartucho Demo 01 negro');
      await expect.element(screen.getByText('Cartucho Demo 01 negro x2')).toBeVisible();
      const headers = [...document.querySelectorAll('th')].map((th) => th.textContent.trim());
      expect(headers).toContain('Cobertura');
      expect(headers).not.toContain('Veces');
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(WIDTH);
      await shoot(`metricas-auditoria-productos-${theme}`);
      screen.unmount();
    });
  }

  it(`${WIDTH} light: "Ocultar sin stock" asks the server again (S6)`, async () => {
    const screen = await renderAudit();
    await userEvent.click(screen.getByRole('switch', { name: 'Ocultar sin stock' }));
    await expect.element(screen.getByRole('switch', { name: 'Ocultar sin stock' })).toHaveAttribute('aria-checked', 'true');
    expect(publicacionesMlAPI.stockAudit.mock.calls.at(-1)[0]).toMatchObject({ ocultar_sin_stock: true, canal: 'todo' });
    screen.unmount();
  });

  it(`${WIDTH} light: the column picker lists the audit's columns, without Rotación (veces)`, async () => {
    const screen = await renderAudit();
    await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
    const picker = screen.getByRole('group', { name: /columnas/i });
    await expect.element(picker.getByRole('checkbox', { name: 'Tendencia de ventas' })).toBeVisible();
    await expect.element(picker.getByRole('checkbox', { name: 'Días de cobertura' })).toBeVisible();
    expect(picker.getByRole('checkbox', { name: 'Rotación (veces)' }).elements()).toHaveLength(0);
    await shoot('metricas-auditoria-columnas-light');
    screen.unmount();
  });
});
