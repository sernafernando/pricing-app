/**
 * "Estado de WhatsApp" in real Chromium: at 1440, 1024 and 390, light and dark, the page fills its width without
 * sideways scroll, the table scrolls inside its own box when it does not fit, and every line shows its WAHA status and
 * polling mode. Demo data only (invented sessions).
 *
 *   VITE_WHATSAPP_ESTADO_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual whatsappEstado   (also saves screenshots)
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import WhatsappEstado from '../../pages/WhatsappEstado';
import api from '../../services/api';

vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

const SHOTS_DIR = import.meta.env.VITE_WHATSAPP_ESTADO_SHOTS_DIR;
const hace = (minutos) => new Date(Date.now() - minutos * 60_000).toISOString();
const linea = (extra) => ({
  vendedor: null,
  waha: { estado: 'WORKING', error: null },
  webhook_reciente: false,
  ultimo_sondeo: null,
  ultimo_mensaje: null,
  ...extra,
});
const LINEAS = [
  linea({
    phone_id: 1,
    linea: 'General',
    sesion: 'Ventas_Prueba',
    activa: true,
    sondeo: 'webhook',
    webhook_reciente: true,
    ultimo_sondeo: hace(14),
    ultimo_mensaje: hace(2),
  }),
  linea({
    phone_id: 2,
    linea: 'Vendedor Uno',
    sesion: 'Vendedor_Uno_Prueba',
    activa: true,
    vendedor: 'VENDEDOR PRUEBA UNO',
    sondeo: 'cada_5_min',
    webhook_reciente: false,
    ultimo_sondeo: hace(3),
    ultimo_mensaje: hace(41),
  }),
  linea({
    phone_id: 3,
    linea: 'Vendedor Dos',
    sesion: 'Vendedor_Dos_Prueba',
    activa: true,
    vendedor: 'VENDEDOR PRUEBA DOS',
    waha: { estado: null, error: 'WAHA no respondió' },
    sondeo: 'cada_5_min',
    ultimo_sondeo: hace(4),
  }),
  linea({
    phone_id: 4,
    linea: 'Línea nueva',
    sesion: 'Nueva_Prueba',
    activa: false,
    waha: { estado: 'SCAN_QR_CODE', error: null },
    sondeo: 'apagada',
  }),
];

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: { lineas: LINEAS } });
});

describe.each([
  { width: 1440, theme: 'light' },
  { width: 1440, theme: 'dark' },
  { width: 1024, theme: 'light' },
  { width: 390, theme: 'light' },
  { width: 390, theme: 'dark' },
])('"Estado de WhatsApp" at $width px, $theme', ({ width, theme }) => {
  it('fills its width, keeps the table inside its box and shows every line', async () => {
    await page.viewport(width, 900);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(<WhatsappEstado />);
    await expect.element(screen.getByRole('table', { name: 'Estado de las líneas de WhatsApp' })).toBeVisible();

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    const tabla = document.querySelector('table');
    const caja = tabla.parentElement;
    expect(caja.getBoundingClientRect().right).toBeLessThanOrEqual(width + 0.5);
    expect(tabla.querySelectorAll('tbody tr')).toHaveLength(LINEAS.length);
    await expect.element(screen.getByText('Webhook: lee cada 30 min')).toBeInTheDocument();
    await expect.element(screen.getByText('WAHA no respondió')).toBeInTheDocument();

    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/whatsapp-estado-${width}-${theme}.png`, fullPage: true });
  });
});
