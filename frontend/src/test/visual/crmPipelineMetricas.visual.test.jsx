/**
 * CRM → Métricas del pipeline -- the real page, real CSS, real Chromium, with invented sellers and amounts, seen by
 * the team (team total rows). Checks the wide tables never widen the page in both themes and on a phone, and with
 * `VITE_CRM_METRICAS_SHOTS_DIR` takes the screenshots.
 *
 *   VITE_CRM_METRICAS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/crmPipelineMetricas.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import CrmPipelineMetricas from '../../pages/CrmPipelineMetricas';

const DATOS = vi.hoisted(() => {
  const etapas = [
    { id: 1, nombre: 'Cotizado', orden: 1, probabilidad: 25, resultado: 'abierta', activa: true },
    { id: 2, nombre: 'Negociación', orden: 2, probabilidad: 50, resultado: 'abierta', activa: true },
    { id: 3, nombre: 'Ganado', orden: 3, probabilidad: 100, resultado: 'ganada', activa: true },
    { id: 4, nombre: 'Perdido', orden: 4, probabilidad: 0, resultado: 'perdida', activa: true },
  ];
  const fila = (mes, extra) => ({
    mes,
    total: 6,
    abiertas: 2,
    ganadas: 3,
    perdidas: 1,
    tasa_cierre: 0.75,
    monto_total: '14800000.00',
    monto_ganado: '9200000.00',
    monto_ponderado_abierto: '1350000.00',
    por_etapa: [
      { etapa_id: 1, cantidad: 1, monto: '1400000.00' },
      { etapa_id: 2, cantidad: 1, monto: '2000000.00' },
      { etapa_id: 3, cantidad: 3, monto: '9200000.00' },
      { etapa_id: 4, cantidad: 1, monto: '2200000.00' },
    ],
    ...extra,
  });
  return {
    desde: '2026-07',
    hasta: '2026-12',
    etapas,
    filas: [
      { ...fila('2026-11'), usuario_id: 1, vendedor: 'Vendedora Demo Uno' },
      { ...fila('2026-11', { ganadas: 0, perdidas: 2, tasa_cierre: 0 }), usuario_id: 2, vendedor: 'Vendedor Demo Dos' },
      { ...fila('2026-12', { ganadas: 0, perdidas: 0, tasa_cierre: null }), usuario_id: 1, vendedor: 'Vendedora Demo Uno' },
    ],
    totales: [fila('2026-11', { total: 12, tasa_cierre: 0.5 }), fila('2026-12', { tasa_cierre: null })],
  };
});

vi.mock('../../services/api', () => ({
  default: {
    get: vi.fn((url) =>
      Promise.resolve({
        data: url === '/crm/vendedores' ? { items: [{ usuario_id: 1, nombre: 'Vendedora Demo Uno' }] } : DATOS,
      }),
    ),
  },
}));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const SHOTS_DIR = import.meta.env.VITE_CRM_METRICAS_SHOTS_DIR;

const abrir = async ({ width = 1440, height = 900, theme = 'light' } = {}) => {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(
    <MemoryRouter>
      <CrmPipelineMetricas />
    </MemoryRouter>,
  );
  await expect.element(screen.getByRole('cell', { name: 'Vendedor Demo Dos' }).first()).toBeVisible();
  return screen;
};

describe('CRM Métricas del pipeline (visual)', () => {
  beforeEach(() => window.scrollTo(0, 0));

  for (const theme of ['light', 'dark']) {
    it(`fits the window in ${theme}`, async () => {
      await abrir({ theme });
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/crm-metricas-${theme}.png` });
    });
  }

  it('fits a phone', async () => {
    await abrir({ width: 390, height: 844 });
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/crm-metricas-phone.png` });
  });
});
