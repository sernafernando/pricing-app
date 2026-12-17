/**
 * Vinculaciones TN, Fallan en GBP: the bulk "Empujar ahora" (L-bulk). Ticked rows get "Empujar ahora (N)", the pilot
 * gets "Empujar todos los del piloto", one reason confirms the batch and the summary sits above the table, in both
 * themes. Real Chromium geometry: jsdom does no layout.
 *
 *   VITE_TN_EMPUJAR_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual vinculacionesEmpujarVarios   (also saves screenshots)
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import FallanGbpTab from '../../components/vinculacionesTN/FallanGbpTab';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';

const SHOTS_DIR = import.meta.env.VITE_TN_EMPUJAR_SHOTS_DIR;

vi.mock('../../services/vinculacionesTNAPI', () => ({
  vinculacionesTNAPI: {
    listar: vi.fn(),
    historial: vi.fn(),
    tnEnVivo: vi.fn(),
    piloto: vi.fn(),
    empujarAhora: vi.fn(),
    empujarVarios: vi.fn(),
  },
}));

const item = (item_id, codigo, descripcion) => ({ item_id, codigo, descripcion });
const fila = (tn_variant_id, producto_nombre, en_piloto, it) => ({
  tn_variant_id,
  tn_product_id: tn_variant_id + 1000,
  producto_nombre,
  variant_sku: it.codigo,
  published: true,
  activo: true,
  precio_tn: '165000.00',
  precio_promocional_tn: null,
  item: it,
  origen: 'gbp',
  estado: 'falla_gbp',
  motivo_estado: 'ultimos_en_cero',
  gbp_item: it,
  sku_item: null,
  candidatos_ean: [],
  en_piloto,
  gbp_last_price: '0',
  gbp_last_promo: '0',
  gbp_last_stock: '0',
  gbp_last_update: '2025-07-02T10:00:00',
  motivo: null,
  updated_by: null,
  updated_at: null,
});
const FILAS = [
  fila(222, 'Glc-Plug RJ45 x50', false, item(2658, '7790001000011', 'Glc-Plug RJ45 x50')),
  fila(333, 'Memoria 16GB DDR5', true, item(2659, '7790001000028', 'Memoria 16GB DDR5')),
  fila(444, 'Mouse inalámbrico', true, item(4990, '7790001000035', 'Mouse inalámbrico')),
];

beforeEach(() => {
  vi.clearAllMocks();
  vinculacionesTNAPI.listar.mockResolvedValue({ data: { filas: FILAS, total: FILAS.length, page: 1, page_size: 50 } });
  vinculacionesTNAPI.historial.mockResolvedValue({ data: [] });
  vinculacionesTNAPI.empujarVarios.mockResolvedValue({
    data: { enviadas: [333, 444], fallidas: [{ tn_variant_id: 222, motivo: 'La variante no está en el piloto.' }] },
  });
});

const box = (el) => el.getBoundingClientRect();

describe.each([
  { width: 1366, height: 768, theme: 'light' },
  { width: 1366, height: 768, theme: 'dark' },
])('Fallan en GBP bulk push at $width px, $theme', ({ width, height, theme }) => {
  it('ticks rows, confirms once with one reason and shows the summary above the table, inside the viewport', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <MemoryRouter>
        <div style={{ padding: 'var(--space-4)' }}>
          <FallanGbpTab version={0} puedePublicar onHecho={() => {}} />
        </div>
      </MemoryRouter>,
    );
    await expect.element(screen.getByText('Glc-Plug RJ45 x50').first()).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Empujar todos los del piloto' })).toBeVisible();
    for (const id of [222, 333, 444]) await screen.getByRole('checkbox', { name: `Seleccionar la variante ${id}` }).click();
    const boton = screen.getByRole('button', { name: 'Empujar ahora (3)' });
    await expect.element(boton).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/empujar-seleccionadas-${theme}-${width}.png` });

    await boton.click();
    await expect.element(screen.getByText('3 variantes seleccionadas')).toBeVisible();
    await userEvent.fill(screen.getByLabelText('Motivo'), 'Lista de precios nueva');
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/empujar-confirmar-${theme}-${width}.png` });

    await screen.getByRole('button', { name: 'Empujar', exact: true }).click();
    const resumen = screen.getByRole('status', { name: 'Resultado del envío a Tienda Nube' });
    await expect.element(resumen).toHaveTextContent('2 enviadas, 1 falló');
    expect(vinculacionesTNAPI.empujarVarios).toHaveBeenCalledWith({ tnVariantIds: [222, 333, 444], motivo: 'Lista de precios nueva' });
    expect(box(resumen.element()).bottom).toBeLessThanOrEqual(box(document.querySelector('table')).top + 0.5);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/empujar-resumen-${theme}-${width}.png` });
  });
});
