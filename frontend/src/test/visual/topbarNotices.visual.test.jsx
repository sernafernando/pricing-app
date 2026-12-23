/**
 * The Mail and WhatsApp icons in the real top bar (owner 23/12), beside every other badge: at 1366 and 1920 their
 * panels stay on the screen; at 390 and 360 nothing leaves the bar. Both themes, real Chromium. Invented data.
 * Screenshots (review aid, never a committed baseline):
 *
 *   VITE_TOPBAR_NOTICES_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/topbarNotices.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { ThemeProvider } from '../../contexts/ThemeContext';
import { useAuthStore } from '../../store/authStore';
import TopBar from '../../components/TopBar';

const SHOTS_DIR = import.meta.env.VITE_TOPBAR_NOTICES_SHOTS_DIR;

const pms = vi.hoisted(() => ({ total: 0 })); // the badge of every PM's offers, off by default
const chats = vi.hoisted(() => ({ mine: 128, shared: 112 })); // both counts at their widest
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], rol: null, tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ isDegraded: () => false }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../hooks/useWeather', () => ({ useWeather: () => ({ weather: null }) }));

vi.mock('../../services/api', async (importOriginal) => {
  const original = await importOriginal();
  const answers = {
    '/ml-publications/view/mejores-ofertas/count': { pm_id: 17, count: 128, tienda_id: 57997 },
    '/ml-metricas/board': { kpis: { gross: { value: 187654321.5 } } },
    '/mail/carpetas': [{ buzon_id: 1, nombre: 'INBOX', no_leidos: 130 }],
    '/mail/mensajes': {
      no_leidos: 130,
      mensajes: [
        { id: 1, de_nombre: 'Distribuidora Ejemplo del Sur SRL', asunto: 'Consulta por la lista de precios de diciembre y plazos', fecha: '2026-12-03T13:40:00Z' },
        { id: 2, de: 'compras@example.com', asunto: 'Orden de compra 1234', fecha: '2026-12-02T18:05:00Z' },
      ],
    },
    '/whatsapp/unread-chats': {
      available: true,
      get mine() {
        return chats.mine;
      },
      get shared() {
        return chats.shared;
      },
      chats: [
        { chat_id: 1, cliente: 'Electricidad Demo SRL', ultimo_mensaje: '2026-12-03T14:32:00Z', ultimo: { texto: '¿Tienen la cámara domo en stock para retirar hoy?' } },
        { chat_id: 2, nombre: 'Lucía', ultimo_mensaje: '2026-12-02T14:10:00Z', ultimo: { tiene_media: true, tipo: 'image' } },
        { chat_id: 3, telefono: '5491100000333', ultimo_mensaje: '2026-12-01T10:00:00Z', ultimo: { texto: 'Gracias' } },
      ],
    },
    '/free-shipping-alerts/count': { count: 34 },
    '/notificaciones/agrupadas': [],
    '/notificaciones/stats': { total: 3, no_leidas: 3 },
    // The calendar icon at its widest: a count and the new-invitations dot.
    '/odoo/calendario/resumen': { hoy: 3, nuevos: 1, eventos_hoy: [], eventos_nuevos: [] },
  };
  return {
    ...original,
    default: {
      ...original.default,
      get: vi.fn(async (url) => ({
        data: url.endsWith('/por-pm') ? { pms: [], total: pms.total, tienda_id: 1 } : (answers[url] ?? {}),
      })),
    },
    ticketsAPI: {
      ...original.ticketsAPI,
      badgeCount: vi.fn(async () => ({
        data: { pendientes: 12, sin_asignar: 4, asignados_a_mi: 8, sync_vikunja_habilitado: false },
      })),
    },
    rrhhAPI: {
      ...original.rrhhAPI,
      cumpleanosHoy: vi.fn(async () => ({
        data: { empleados: [{ empleado_id: 1, nombre: 'Ana', apellido: 'Paz' }] },
      })),
    },
  };
});

beforeEach(() => {
  pms.total = 0;
  Object.assign(chats, { mine: 128, shared: 112 });
  useAuthStore.setState({ user: { id: 17, nombre: 'Carolina Lépore', username: 'clepore', rol: 'ADMIN' } });
});

const WHATSAPP = 'WhatsApp sin leer: 128 tuyos · 112 de líneas compartidas';
const mount = async (width, theme, whatsapp = WHATSAPP) => {
  await page.viewport(width, 700);
  localStorage.setItem('theme', theme);
  setTheme(theme);
  render(
    <MemoryRouter>
      <ThemeProvider>
        <TopBar />
      </ThemeProvider>
    </MemoryRouter>,
  );
  await expect.element(page.getByRole('button', { name: '130 mails sin leer' })).toBeVisible();
  await expect.element(page.getByRole('button', { name: whatsapp })).toBeVisible();
  await expect.element(page.getByRole('link', { name: 'tenés 128 promos mejores para revisar' })).toBeVisible();
  const logo = document.querySelector('header img');
  await expect.poll(() => logo.complete && logo.naturalWidth > 0).toBe(true);
};
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};
const box = (el) => el.getBoundingClientRect();

// The bar's content, the center's included (its box stretches), fits between its paddings.
const checkRoom = (header) => {
  const cs = getComputedStyle(header);
  const inner = header.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  const [left, center, right] = header.children;
  const used = [left, ...center.children, right].reduce((sum, el) => sum + box(el).width, 0);
  expect(used).toBeLessThanOrEqual(inner);
};

describe.each(['light', 'dark'])('Mail and WhatsApp in the top bar (%s)', (theme) => {
  it.each([1920, 1440, 1366, 1280, 390, 360])('at %i both fit with every other badge, and so do their panels', async (width) => {
    await mount(width, theme);
    const header = document.querySelector('header');
    expect(header.scrollWidth).toBeLessThanOrEqual(header.clientWidth);
    const [left, , right] = header.children;
    expect(box(left.querySelector('img')).right).toBeLessThanOrEqual(box(right).left);
    checkRoom(header); // with the menu open: the bar is 240 px narrower than the window
    const avatar = box(header.querySelector('[data-user-menu]'));
    expect(avatar.right).toBeLessThanOrEqual(box(header).right);

    // The icons sit at even steps.
    const centers = [...header.querySelectorAll('[class*="avisos"] > * > button')]
      .filter((b) => box(b).width > 0) // no calendar on phones
      .map((b) => box(b).left + box(b).width / 2);
    const steps = centers.slice(1).map((c, i) => c - centers[i]);
    steps.forEach((step) => expect(step).toBeCloseTo(steps[0], 0));

    // As big as the bell, on its line.
    const icon = (name) => {
      const svg = page.getByRole('button', { name }).element().querySelector('svg');
      const { top, height } = box(svg);
      return { width: getComputedStyle(svg).width, middle: top + height / 2 }; // the bell grows under the pointer
    };
    const bell = icon('Notificaciones');
    for (const name of ['130 mails sin leer', WHATSAPP]) {
      expect(icon(name).width).toBe(bell.width);
      expect(Math.abs(icon(name).middle - bell.middle)).toBeLessThanOrEqual(1);
    }
    // The two WhatsApp counts leave the logo in sight between them.
    const [own, shared] = [...page.getByRole('button', { name: WHATSAPP }).element().querySelectorAll('span:not(:has(svg))')].map(box);
    expect(shared.top - own.bottom).toBeGreaterThanOrEqual(13);
    expect(own.top).toBeGreaterThanOrEqual(box(header).top);
    expect(shared.bottom).toBeLessThanOrEqual(box(header).bottom);
    // No number covers another one.
    const numbers = [...header.querySelectorAll('[class*="avisos"] button span')]
      .filter((s) => /^\d+\+?$/.test(s.textContent) && s.children.length === 0)
      .map(box);
    expect(numbers.length).toBeGreaterThanOrEqual(4);
    const apart = (a, b) => a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
    numbers.forEach((n, i) => numbers.slice(i + 1).forEach((other) => expect(apart(n, other)).toBe(true)));
    await shot(`barra-${width}-${theme}`);

    for (const [name, title] of [
      ['130 mails sin leer', 'Mail'],
      [WHATSAPP, 'WhatsApp'],
    ]) {
      await page.getByRole('button', { name }).click();
      const panel = page.getByRole('dialog', { name: `${title} sin leer` });
      await expect.element(panel).toBeVisible();
      const p = box(panel.element());
      expect(p.left).toBeGreaterThanOrEqual(0);
      expect(p.right).toBeLessThanOrEqual(width);
      expect(p.top).toBeGreaterThanOrEqual(box(header).bottom - 1);
      await shot(`${title.toLowerCase()}-${width}-${theme}`);
    }
  });

  it.each([1536, 1440, 1280])('at %i there is room for the badge of every PM too', async (width) => {
    pms.total = 183;
    await mount(width, theme);
    await expect.element(page.getByRole('button', { name: 'Promos mejores por PM: 183 en total' })).toBeVisible();
    checkRoom(document.querySelector('header'));
  });

  it.each([1366, 390])('at %i everyday counts', async (width) => {
    Object.assign(chats, { mine: 3, shared: 12 });
    await mount(width, theme, 'WhatsApp sin leer: 3 tuyos · 12 de líneas compartidas');
    checkRoom(document.querySelector('header'));
    await shot(`barra-3-y-12-${width}-${theme}`);
  });
});
