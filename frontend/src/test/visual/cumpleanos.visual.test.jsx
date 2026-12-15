/**
 * Consultas → Cumpleaños -- the real page, real CSS, real Chromium, opened at /cumpleanos with invented employees.
 * Checks the month fits the window in both themes and on a phone, and with `VITE_CUMPLEANOS_SHOTS_DIR` takes the
 * screenshots.
 *
 *   VITE_CUMPLEANOS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/cumpleanos.visual.test.jsx --project=visual
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import RRHHCumpleanos from '../../pages/RRHHCumpleanos';

const hoy = new Date();
const MES = hoy.getMonth() + 1;
const cumple = (id, nombre, apellido, dia, edad, puesto, area = null) => ({
  empleado_id: id,
  nombre,
  apellido,
  legajo: String(id),
  area,
  puesto,
  fecha_nacimiento: `${hoy.getFullYear() - edad}-${String(MES).padStart(2, '0')}-${String(dia).padStart(2, '0')}`,
  dia,
  mes: MES,
  edad,
});
const CUMPLES = [
  cumple(1, 'Ana María', 'Demo Uno', 3, 29, 'Armadora'),
  cumple(2, 'Beto', 'Ficticio', 9, 41, null, 'Depósito'),
  cumple(3, 'Carla', 'Inventada', 9, 35, 'Vendedora'),
  cumple(4, 'Dario', 'Prueba', hoy.getDate(), 24, 'Logística'),
  cumple(5, 'Elena', 'Ejemplo Largo', 27, 52, null),
];

vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  rrhhAPI: { listarCumpleanosMes: vi.fn(async () => ({ data: CUMPLES })) },
}));

const SHOTS_DIR = import.meta.env.VITE_CUMPLEANOS_SHOTS_DIR;

const abrir = async ({ width = 1440, height = 900, theme = 'light' } = {}) => {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(
    <MemoryRouter initialEntries={['/cumpleanos']}>
      <Routes>
        <Route path="/cumpleanos" element={<RRHHCumpleanos />} />
      </Routes>
    </MemoryRouter>,
  );
  await expect.element(screen.getByText('Ficticio, Beto')).toBeVisible();
  return screen;
};

describe('Cumpleaños (visual)', () => {
  beforeEach(() => window.scrollTo(0, 0));

  for (const theme of ['light', 'dark']) {
    for (const [width, height, nombre] of [[1440, 900, 'desktop'], [390, 844, 'phone']]) {
      it(`fits the window (${theme}, ${nombre})`, async () => {
        await abrir({ width, height, theme });
        expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
        if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/cumpleanos-after-${nombre}-${theme}.png` });
      });
    }
  }
});
