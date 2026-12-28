/**
 * Preparación → Códigos Postales by cordón and barrio, and the matrix "Zonas por logística" -- real CSS in Chromium at
 * 1440 and on a phone, both themes: nothing overflows the window and the zone's column stays pinned while the
 * logísticas scroll. Invented people and shipments. With `VITE_ZONAS_SHOTS_DIR` it takes the screenshots.
 *
 *   VITE_ZONAS_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual logisticasZonas
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import TabCodigosPostales from '../../components/TabCodigosPostales';
import api from '../../services/api';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_ZONAS_SHOTS_DIR;
const cp = (codigo_postal, barrio, cordon, cantidad_envios) => ({
  codigo_postal: String(codigo_postal), barrio, localidad: barrio, barrio_a_mano: false, cordon, cantidad_envios,
});
const varios = (desde, n, barrio, cordon) => Array.from({ length: n }, (_, i) => cp(desde + i, barrio, cordon, 12 - i));
const CPS = [
  cp(8400, 'Bariloche', null, 2),
  ...varios(1080, 10, 'Balvanera', 'CABA'),
  ...varios(1170, 8, 'Almagro', 'CABA'),
  ...varios(1425, 2, 'Palermo', 'CABA'),
  ...varios(1824, 3, 'Lanús', 'Cordón 1'),
  cp(1766, 'Tapiales', 'Cordón 1', 6),
  cp(1772, 'Tapiales', 'Cordón 2', 3),
  ...varios(1744, 2, 'Moreno', 'Cordón 2'),
  cp(1814, 'Cañuelas', 'Cordón 3', 7),
  ...varios(1900, 9, 'La Plata', 'Cordón 3'),
  ...varios(1629, 2, 'Pilar', 'Cordón 3'),
  cp(1727, null, 'Cordón 3', 1),
];
const NOMBRES = ['ADRIAN', 'ALEX', 'AUGUSTO', 'BRUNO', 'COLO', 'DOBLE FLEX GRANDES', 'DOBLE FLEX MOTOS', 'ELITE', 'EZEQUIEL', 'GAUSS', 'MATIAS', 'NSA', 'TURBO'];
const logisticas = () => NOMBRES.map((nombre, i) => ({ id: i + 1, nombre, color: null, apagados: nombre === 'TURBO' ? ['1900', '1901'] : [] }));

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => {
    if (url === '/codigos-postales') return { data: CPS };
    if (url === '/codigos-postales/estadisticas') {
      return { data: { total_cps: CPS.length, sin_asignar: 1, por_cordon: { CABA: 20, 'Cordón 1': 4, 'Cordón 2': 3, 'Cordón 3': 13 } } };
    }
    return { data: { logisticas: logisticas(), codigos_postales: CPS } };
  });
  api.put.mockResolvedValue({ data: { cambiados: ['1814'], apagados: ['1814'] } });
});

const PANTALLAS = [
  ['1440', 1440, 1000],
  ['390', 390, 1500],
];

describe.each(['light', 'dark'])('Códigos postales and zones (%s)', (theme) => {
  it.each(PANTALLAS)('%s: the list by cordón and barrio, and ELITE without Cañuelas', async (nombre, ancho, alto) => {
    const foto = (que) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/${que}-${nombre}-${theme}.png` });
    setTheme(theme);
    await page.viewport(ancho, alto);
    const screen = await render(<TabCodigosPostales />);
    await screen.getByRole('button', { name: /^CABA/ }).click();
    await screen.getByRole('button', { name: /^Balvanera/ }).click();
    await expect.element(screen.getByText('1080', { exact: true })).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(ancho);
    await foto('1-codigos-postales');

    await screen.getByRole('button', { name: 'Zonas por logística' }).click();
    await screen.getByRole('button', { name: /^Cordón 3/ }).click();
    await screen.getByRole('checkbox', { name: 'ELITE hace Cañuelas, Cordón 3' }).click();
    await expect.element(screen.getByRole('button', { name: 'Deshacer' })).toBeVisible();
    await expect.element(screen.getByRole('checkbox', { name: 'ELITE hace Cañuelas, Cordón 3' })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'ELITE hace Cordón 3' }).element().indeterminate).toBe(true);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(ancho);

    const zona = screen.getByRole('columnheader', { name: 'Zona' }).element();
    const izquierda = zona.getBoundingClientRect().left;
    const caja = zona.closest('table').parentElement;
    if (ancho < 600) caja.scrollLeft = 480;
    expect(Math.abs(zona.getBoundingClientRect().left - izquierda)).toBeLessThanOrEqual(1);
    await foto('2-zonas-por-logistica');
  });
});
