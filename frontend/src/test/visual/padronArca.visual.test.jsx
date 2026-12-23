/**
 * Administración → Impuestos, tab "Padrón ARCA": the switch, the periods and the differences fit the viewport in both
 * themes. Real Chromium geometry: jsdom does no layout.
 *
 *   VITE_PADRON_ARCA_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual padronArca   (also saves screenshots)
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import AdministracionImpuestos from '../../pages/AdministracionImpuestos';
import { padronArcaAPI } from '../../components/padronArca/padronArcaApi';

const SHOTS_DIR = import.meta.env.VITE_PADRON_ARCA_SHOTS_DIR;

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../services/api', () => ({ default: { get: () => Promise.resolve({ data: { impuestos: [], total: 0 } }) } }));
vi.mock('../../components/padronArca/padronArcaApi', () => ({
  padronArcaAPI: { estado: vi.fn(), guardar: vi.fn(), revisiones: vi.fn(), marcar: vi.fn() },
}));

const fila = (id, partner_type, name, cuit, stored_condition, arca_condition) => ({
  id,
  partner_type,
  partner_id: id,
  name,
  cuit,
  stored_condition,
  arca_condition,
  detected_at: '2026-12-23T05:00:00Z',
  status: 'open',
  reviewed_at: null,
  reviewed_by: null,
});
const ARCA_CF = 'Consumidor Final (ARCA: sin impuestos activos)';

beforeEach(() => {
  padronArcaAPI.estado.mockResolvedValue({
    data: {
      config: { enabled: true, ttl_days: 30, active_days: 90, updated_at: '2026-12-23T12:00:00Z', updated_by: 'Ana Prueba' },
      can_manage: true,
      can_see_customers: true,
      counts: { active: 6850, up_to_date: 6012, failed: 3, last_checked_at: '2026-12-23T08:59:00Z' },
      open_reviews: 3,
    },
  });
  padronArcaAPI.revisiones.mockResolvedValue({
    data: {
      total: 130,
      page: 1,
      page_size: 50,
      items: [
        fila(1, 'customer', 'Cliente Inventado SRL', '20999999999', 'Responsable Monotributo', 'Responsable Inscripto'),
        fila(2, 'customer', 'Otra Persona Inventada', '27888888883', 'Responsable Monotributo', ARCA_CF),
        fila(3, 'supplier', 'Proveedor de Prueba SA', '27777777772', 'Monotributista', 'Responsable Inscripto'),
      ],
    },
  });
});

describe.each(['light', 'dark'])('Padrón ARCA tab, %s', (theme) => {
  it('fits the viewport with its switch, periods and differences', async () => {
    await page.viewport(1366, 768);
    setTheme(theme);
    const screen = await render(<AdministracionImpuestos />);
    await screen.getByRole('tab', { name: 'Padrón ARCA' }).click();

    await expect.element(screen.getByRole('switch', { name: 'Consultar ARCA automáticamente' })).toBeVisible();
    await expect.element(screen.getByText('Proveedor de Prueba SA')).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(1366);
    const color = (name) => getComputedStyle(screen.getByRole('tab', { name }).element()).color;
    expect(color('Padrón ARCA')).not.toBe(color('Impuestos'));
    const tabla = document.querySelector('table');
    expect(tabla.scrollWidth).toBeLessThanOrEqual(tabla.parentElement.clientWidth);
    await expect.element(screen.getByRole('tabpanel', { name: 'Padrón ARCA' })).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/padron-arca-${theme}.png` });
  });
});
