/**
 * Envíos Flex, the Costo cell of a cancelled sale that was not delivered -- real CSS, real Chromium: the tick and its
 * text stay inside the cell. Invented data.
 *
 *   VITE_CANCELADOS_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual enviosFlexCancelados   (saves screenshots)
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import TabEnviosFlex from '../../components/TabEnviosFlex';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ isDegraded: () => false, subscribe: () => () => {} }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../components/MapaEnviosFlex', () => ({ default: () => null }));

const SHOTS_DIR = import.meta.env.VITE_CANCELADOS_SHOTS_DIR;
const fila = (n, nombre, extra) => ({
  shipping_id: `4700000000${n}`, mlreceiver_name: nombre, mlstreet_name: 'Calle Inventada', mlstreet_number: `${n}00`,
  mlzip_code: '1900', mlcity_name: 'La Plata', cordon: 'Cordón 2', logistica_id: 3, logistica_nombre: 'Elite Demo',
  fecha_envio: '2026-12-29', mlstatus: 'cancelled', es_manual: false, costo_override: null, ...extra,
});
const FILAS = [
  fila(1, 'Persona Uno', { flex_cancelado: true, visita_cobrada: true, visita_ml_at: '2026-12-28T15:20:00-03:00', costo_envio: 4280, costo_si_se_cobra: 4280 }),
  fila(2, 'Persona Dos', { flex_cancelado: true, visita_cobrada: false, costo_envio: 0, costo_si_se_cobra: 4280 }),
  fila(3, 'Persona Tres', { mlstatus: 'shipped', costo_envio: 5000 }),
  fila(4, 'Persona Cuatro', { mlstatus: 'shipped', costo_envio: 6100, costo_override: 6100 }),
];

describe('Envíos Flex, cancelled and not delivered (visual)', () => {
  for (const theme of ['light', 'dark']) {
    it(`keeps the tick inside its cell, ${theme}`, async () => {
      vi.spyOn(api, 'get').mockImplementation(async (url) => ({ data: url.startsWith('/etiquetas-envio?') ? FILAS : [] }));
      await page.viewport(1920, 900);
      setTheme(theme);
      document.body.style.background = 'var(--cf-bg-app)';
      const screen = await render(<TabEnviosFlex operador={{ operadorActivo: { id: 7 } }} />);
      const tildes = screen.getByRole('checkbox', { name: /Fueron hasta la casa del cliente/ });
      await expect.element(tildes.first()).toBeVisible();
      expect(tildes.elements()).toHaveLength(2);
      for (const tilde of tildes.elements()) {
        const celda = tilde.closest('td').getBoundingClientRect();
        const texto = tilde.closest('label').getBoundingClientRect();
        expect(texto.left).toBeGreaterThanOrEqual(celda.left);
        expect(texto.right).toBeLessThanOrEqual(celda.right + 1);
        expect(texto.bottom).toBeLessThanOrEqual(celda.bottom + 1);
      }
      tildes.first().element().scrollIntoView({ inline: 'center', block: 'center' });
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/envios-flex-cancelados-${theme}.png` });
    });
  }
});
