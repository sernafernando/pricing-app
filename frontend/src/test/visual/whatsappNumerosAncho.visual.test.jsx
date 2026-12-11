/**
 * "Números para vincular" — owner report (2026-12-04): the page does not use the
 * full width, and in the internal-numbers list the Guardar button paints over
 * the label text box.
 *
 * Both are claims about painted geometry, so they are measured in real Chromium:
 * the page must fill the width it is given at 1440, 1024 and 390, and every
 * internal row must leave the label field and its buttons side by side, never
 * stacked on top of each other. Both themes are checked because the editor uses
 * theme-aware tokens.
 *
 * Screenshots are written only when VITE_NUMEROS_SHOTS_DIR is set (a DEV aid,
 * never a committed baseline):
 *
 *   VITE_NUMEROS_SHOTS_DIR=/tmp/numeros pnpm exec vitest run --project=visual whatsappNumerosAncho
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import WhatsappNumeros from '../../pages/WhatsappNumeros';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
// Lineas.jsx reads the signed-in user; the real store pulls in the whole api module.
vi.mock('../../store/authStore', () => ({ useAuthStore: (selector) => selector({ user: { id: 1 } }) }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => ['whatsapp.vincular', 'whatsapp.config'].includes(codigo) }),
}));

const SHOTS_DIR = import.meta.env.VITE_NUMEROS_SHOTS_DIR;

const numero = (extra) => ({
  telefono_whatsapp: 'Ventas',
  estado: 'interno',
  volvio_a_escribir: false,
  nota: null,
  ultimo_mensaje: '2026-12-03T12:00:00Z',
  interno: null,
  sugerido_interno: false,
  ...extra,
});

const CHATS_INTERNOS = [
  numero({ chat_id: 7, telefono: '5491100000007', nombre: 'Depósito', interno: 'Depósito' }),
  numero({ chat_id: 8, telefono: '5491100000008', nombre: 'Juan de Gauss', sugerido_interno: true }),
];

const LISTA_INTERNOS = [
  { id: 3, telefono: '1100000007', etiqueta: 'Depósito' },
  { id: 4, telefono: '1100000008', etiqueta: 'Administración y cobranzas' },
];

beforeEach(() => {
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/numeros-para-vincular') {
      return Promise.resolve({ data: { items: CHATS_INTERNOS, total: CHATS_INTERNOS.length, conteos: { pendiente: 0, prospecto: 0, no_cliente: 0, interno: 2 } } });
    }
    if (url === '/whatsapp/internos') return Promise.resolve({ data: LISTA_INTERNOS });
    return Promise.reject(new Error(url));
  });
});

const pagina = () => document.querySelector('[class*="pagina"]');
const rect = (el) => el.getBoundingClientRect();

/** Mount the page and open the Internos tab, where both complaints show. */
const renderInternos = async (width, theme) => {
  await page.viewport(width, 1200);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(<WhatsappNumeros />);
  await screen.getByRole('tab', { name: /Internos/ }).click();
  await vi.waitFor(() => {
    if (!document.querySelector('[aria-label="Lista de números internos"]')) throw new Error('internal list not rendered yet');
  });
  return screen;
};

describe.each([
  { width: 1440, theme: 'light' },
  { width: 1440, theme: 'dark' },
  { width: 1024, theme: 'light' },
  { width: 1024, theme: 'dark' },
  { width: 390, theme: 'light' },
  { width: 390, theme: 'dark' },
])('"Números para vincular" at $width px, $theme', ({ width, theme }) => {
  it('fills the width it is given instead of stopping at a fixed maximum', async () => {
    await renderInternos(width, theme);

    const box = rect(pagina());
    expect(box.left).toBeLessThanOrEqual(1);
    expect(Math.abs(box.width - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
  });

  it('keeps Guardar and Quitar beside the label field, never over it', async () => {
    await renderInternos(width, theme);

    const tabla = document.querySelector('[aria-label="Lista de números internos"]');
    const filas = [...tabla.querySelectorAll('tbody tr')];
    expect(filas.length).toBe(LISTA_INTERNOS.length);

    for (const fila of filas) {
      const campo = fila.querySelector('input');
      const [guardar, quitar] = [...fila.querySelectorAll('button')];
      expect(guardar.textContent).toBe('Guardar');
      expect(quitar.textContent).toBe('Quitar');

      // The bug: the actions cell could not honour its own content width, so
      // the buttons overflowed backwards out of the cell and painted inside the
      // input. Zero gap is already the boundary; anything negative is overlap.
      expect(rect(campo).right).toBeLessThanOrEqual(rect(guardar).left + 0.5);
      // And the fix must not buy that by pushing the actions out of the table.
      expect(rect(quitar).right).toBeLessThanOrEqual(rect(tabla).right + 0.5);
    }

    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/numeros-internos-${width}-${theme}.png`, fullPage: true });
  });
});
