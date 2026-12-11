/**
 * "Productos mencionados" (WhatsApp <-> producto) in real Chromium, at the customer panel's narrow and wide widths,
 * light and dark, with made-up products: nothing overflows the panel and price and stock stay on one line.
 *
 *   VITE_WHATSAPP_SHOTS_DIR=/tmp/shots pnpm exec vitest run --project=visual whatsappProductos   (also saves screenshots)
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import ProductosMencionados from '../../components/whatsappBandeja/ProductosMencionados';
import styles from '../../components/whatsappBandeja/WhatsappBandeja.module.css';

const PRODUCTOS = [
  {
    item_id: 456,
    codigo: 'ARCHER-AX55',
    descripcion: 'ROUTER ARCHER AX55 DUAL BAND WIFI 6 GIGABIT CON CONTROL PARENTAL',
    precio_lista_ml: 129900,
    stock: 3,
    mlas: ['MLA1100000001', 'MLA1100000002'],
    menciones: 2,
    ultima_mencion: '2026-12-09T14:00:00-03:00',
  },
  {
    item_id: 457,
    codigo: '0010343960000',
    descripcion: 'TINTA EPSON 544',
    precio_lista_ml: null,
    stock: 0,
    mlas: [],
    menciones: 1,
    ultima_mencion: '2026-12-08T10:00:00-03:00',
  },
];

vi.mock('../../services/api', () => ({
  default: {
    get: vi.fn(() => Promise.resolve({ data: { items: PRODUCTOS } })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
}));

// The name links to Tienda only with its permission; the widths are measured with the link painted.
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo === 'productos.ver_tienda' }),
}));

const SHOTS_DIR = import.meta.env.VITE_WHATSAPP_SHOTS_DIR;

describe('ProductosMencionados (visual)', () => {
  for (const ancho of [300, 380]) {
    for (const theme of ['light', 'dark']) {
      it(`fits a ${ancho}px customer panel, ${theme}`, async () => {
        await page.viewport(1280, 900);
        setTheme(theme);
        document.body.style.background = 'var(--cf-bg-app)';
        const screen = await render(
          <MemoryRouter>
            <div data-testid="panel" style={{ width: ancho, background: 'var(--cf-bg-card)' }}>
              <ProductosMencionados chatId={1} ahora={new Date('2026-12-09T15:00:00-03:00')} />
            </div>
          </MemoryRouter>,
        );
        await expect.element(screen.getByText('Productos mencionados')).toBeVisible();

        const panel = screen.getByTestId('panel').element();
        expect(panel.scrollWidth, 'wider than the panel').toBeLessThanOrEqual(panel.clientWidth + 1);
        const datos = panel.querySelectorAll(`.${styles.productoDatos.split(' ')[0]}`);
        expect(datos.length).toBe(2);
        for (const fila of datos) expect(fila.getBoundingClientRect().height, fila.textContent).toBeLessThan(24);
        if (SHOTS_DIR) {
          await page.screenshot({ path: `${SHOTS_DIR}/whatsapp-productos-${ancho}-${theme}.png`, element: panel });
        }
      });
    }
  }
});
