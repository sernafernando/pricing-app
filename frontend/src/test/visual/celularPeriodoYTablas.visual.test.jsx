/**
 * Two shared pieces on a phone (tablas-celular): the Período buttons fit the screen with their calendar whole, and the
 * pinned column of TableShell leaves room for the columns that slide under it. Real CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularPeriodoYTablas.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import { quieto, seToca, sinAnchoDeMas } from './celularHelpers';
import DateRangeFilter from '../../components/DateRangeFilter';
import { TableShell } from '../../components/kit';
import { AuditoriaTable, useMetricasAuditoria } from '../../components/metricasMl/auditoria';
import { publicacionesMlAPI } from '../../services/api';
import { stockAuditLevelResponse } from './stockAuditFixtures';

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
vi.mock('../../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: {
    getLayout: vi.fn(() => Promise.reject(new Error('none'))),
    saveLayout: vi.fn(() => Promise.resolve({ data: {} })),
    list: vi.fn(() => Promise.resolve({ data: [] })),
  },
}));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};
const abrir = async (ancho, tema, nodo) => {
  await page.viewport(ancho, ancho > 768 ? 900 : 844);
  setTheme(tema);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(<div style={{ padding: 'var(--space-4)' }}>{nodo}</div>);
  await quieto();
  return screen;
};

beforeEach(() => {
  window.localStorage.clear();
  publicacionesMlAPI.stockAudit.mockImplementation((params) => Promise.resolve({ data: stockAuditLevelResponse(params) }));
  publicacionesMlAPI.items.mockResolvedValue({ data: { items: [], total: 0, limit: 100, offset: 0 } });
});

const PRESETS = ['Hoy', 'Ayer', '3d', '7d', '14d', 'Mes actual', '30d', '3m'];

describe('Período', () => {
  for (const [ancho, tema] of [[360, 'dark'], [390, 'light']]) {
    it(`${ancho} ${tema}: every button is on screen and big enough, and the calendar opens whole`, async () => {
      const onChange = vi.fn();
      const screen = await abrir(ancho, tema, <DateRangeFilter fechaDesde="2026-12-01" fechaHasta="2026-12-23" filtroActivo="mesActual" onChange={onChange} />);
      sinAnchoDeMas();
      const botones = [screen.getByTitle('Seleccionar rango personalizado'), ...PRESETS.map((p) => screen.getByRole('button', { name: p, exact: true }))];
      for (const boton of botones) {
        seToca(boton.element());
        expect(boton.element().getBoundingClientRect().height).toBeGreaterThanOrEqual(40);
      }
      await screen.getByRole('button', { name: '3m', exact: true }).click();
      expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ filtro: '3m' }));

      await botones[0].click();
      await quieto();
      sinAnchoDeMas();
      const desde = screen.getByLabelText('Desde').element();
      // Under 16px an iPhone zooms the page when the field takes the focus.
      expect(parseFloat(getComputedStyle(desde).fontSize)).toBeGreaterThanOrEqual(16);
      [desde, screen.getByLabelText('Hasta').element(), screen.getByRole('button', { name: 'Aplicar' }).element()].forEach(seToca);
      await shot(`periodo-${ancho}-${tema}`);
    });
  }

  it('1366: one line, as it was', async () => {
    const screen = await abrir(1366, 'light', <DateRangeFilter fechaDesde="" fechaHasta="" onChange={() => {}} />);
    const altos = PRESETS.map((p) => screen.getByRole('button', { name: p, exact: true }).element().getBoundingClientRect().top);
    expect(new Set(altos).size).toBe(1);
  });
});

function Auditoria() {
  const audit = useMetricasAuditoria({ canal: 'todo', searchQuery: '', productFilters: { marcas: [], categorias: [], subcategorias: [], pms: [] }, ocultarSinStock: false, enabled: true });
  return <AuditoriaTable audit={audit} />;
}

const anchoFija = () => document.querySelector('tbody [data-pinned]').getBoundingClientRect().width;

describe('The pinned column of TableShell', () => {
  for (const [ancho, tema] of [[360, 'dark'], [390, 'light']]) {
    it(`${ancho} ${tema}: Auditoría de stock shows data beside the name, whole, and slides to its last column`, async () => {
      const screen = await abrir(ancho, tema, <Auditoria />);
      await expect.element(screen.getByText('DEMO', { exact: true }).first()).toBeVisible();
      await screen.getByRole('button', { name: 'Abrir DEMO' }).click();
      await expect.element(screen.getByText('INSUMOS', { exact: true })).toBeVisible();
      await quieto();
      const caja = document.querySelector('[data-table-shell-scroller]');
      expect(anchoFija()).toBeLessThanOrEqual(caja.clientWidth * 0.6);
      // Nothing of the name's cell runs under the next column.
      for (const celda of document.querySelectorAll('tbody [data-pinned]')) expect(celda.scrollWidth).toBeLessThanOrEqual(celda.clientWidth + 1);
      caja.scrollIntoView({ block: 'center' });
      await shot(`auditoria-${ancho}-${tema}`);
      caja.scrollLeft = caja.scrollWidth;
      const borde = caja.getBoundingClientRect();
      const fila = document.querySelector('tbody tr');
      expect(fila.lastElementChild.getBoundingClientRect().right).toBeLessThanOrEqual(borde.right + 1);
      expect(fila.firstElementChild.getBoundingClientRect().left).toBeLessThanOrEqual(borde.left + 2);
      await shot(`auditoria-final-${ancho}-${tema}`);
    });
  }

  const COLUMNAS = [
    { key: 'nombre', header: 'Nombre', width: 400, resizable: true, render: (r) => r.nombre },
    { key: 'a', header: 'A', width: 300, render: () => 'a' },
  ];
  const tabla = (props) => <TableShell columns={COLUMNAS} rows={[{ id: 1, nombre: 'Uno' }]} getRowKey={(r) => r.id} {...props} />;

  it('390: the width the user saved on the computer does not cover the phone either', async () => {
    await abrir(390, 'light', tabla({ columnWidths: { nombre: 600 }, onColumnResize: () => {} }));
    expect(anchoFija()).toBeLessThanOrEqual(170);
  });

  it('390: a narrow first column keeps its width', async () => {
    await abrir(390, 'light', tabla({ columnWidths: { nombre: 90 }, onColumnResize: () => {} }));
    expect(anchoFija()).toBe(90);
  });

  it('1366: the first column keeps the width it had', async () => {
    await abrir(1366, 'light', tabla({ onColumnResize: () => {} }));
    expect(anchoFija()).toBe(400);
  });
});
