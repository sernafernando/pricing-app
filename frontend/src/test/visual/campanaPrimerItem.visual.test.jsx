/**
 * The bell's first notification is on screen when the dropdown opens (owner, prod 2026-12-11:
 * "el primer item de la campana no se ve, queda oculto cuando se despliega").
 *
 * The real bell inside the real top bar, real CSS, real Chromium, invented data. The dropdown is
 * a column capped at 600px; the list wanted all of it, and the family tab strip (overflow-x:
 * auto, so flexbox may shrink it to nothing) was squeezed until its pills were ~10px tall,
 * "Todas" first, unreadable. Measured by geometry: the strip and its first tab keep their
 * natural height, the first row starts below them, and the middle of the first tab and of the
 * first row hit themselves, nothing painted over them. Light and dark, with and
 * without the sidebar. With `VITE_CAMPANA_SHOTS_DIR` it also takes the review screenshots.
 *
 *   VITE_CAMPANA_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/campanaPrimerItem.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import NotificationBell from '../../components/NotificationBell';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';
import topbar from '../../components/TopBar.module.css';

vi.mock('../../contexts/SSEContext', () => ({
  SSEProvider: ({ children }) => children,
  useSSE: () => ({ isDegraded: () => false, subscribe: () => () => {} }),
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const SHOTS_DIR = import.meta.env.VITE_CAMPANA_SHOTS_DIR;
const WIDTH = 1440;
const HEIGHT = 900;

const grupo = (i) => ({
  item_id: 1000 + i,
  tipo: i % 3 === 0 ? 'compras.factura_cargada' : 'markup_bajo',
  markup_real: i % 3 === 0 ? null : -2 - i,
  codigo_producto: i % 3 === 0 ? null : `DEMO-${1000 + i}`,
  descripcion_producto: i % 3 === 0 ? null : `Producto Demo ${i}`,
  pm: i % 3 === 0 ? null : 'Usuario Demo',
  count: i % 2 ? 1 : 3,
  primera_fecha: '2026-12-11T09:00:00Z',
  ultima_fecha: '2026-12-11T09:00:00Z',
  notificacion_reciente: {
    id: 5000 + i,
    tipo: i % 3 === 0 ? 'compras.factura_cargada' : 'markup_bajo',
    mensaje: i === 0 ? 'PRIMERA notificación de la lista' : `Notificación demo número ${i + 1}`,
    leida: i > 4,
    severidad: 'INFO',
    estado: 'PENDIENTE',
  },
  notificaciones_ids: [5000 + i],
});

const GRUPOS = Array.from({ length: 14 }, (_, i) => grupo(i));
const STATS = {
  total: 40,
  no_leidas: 5,
  por_tipo: {},
  no_leidas_por_familia: { compras: 2, markup: 3, tecnicas: 0, otras: 0 },
};

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/notificaciones/agrupadas') return Promise.resolve({ data: GRUPOS });
    if (url === '/notificaciones/stats') return Promise.resolve({ data: STATS });
    return Promise.resolve({ data: [] });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

const ROOT_ID = 'campana-root';

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

// The app's layout: sidebar, the fixed top bar with the bell on its right, the page under it.
const renderLayout = (withSidebar) =>
  render(
    <MemoryRouter initialEntries={['/']}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        {withSidebar && <Sidebar />}
        <header className={topbar.topbar} data-sidebar-expanded={withSidebar} data-sidebar-hidden={!withSidebar}>
          <div className={topbar.left} />
          <div className={topbar.right}>
            <NotificationBell />
          </div>
        </header>
        <main className={layout.mainContent}>
          <div className={layout.pageContent}>Contenido de la página</div>
        </main>
      </div>
    </MemoryRouter>,
  );

const abrir = async (withSidebar) => {
  await page.viewport(WIDTH, HEIGHT);
  renderLayout(withSidebar);
  await userEvent.click(page.getByRole('button', { name: 'Notificaciones' }));
  await expect.element(page.getByText('PRIMERA notificación de la lista')).toBeVisible();
};

describe.each(['light', 'dark'])('bell dropdown (%s)', (theme) => {
  beforeEach(() => setTheme(theme));

  it.each([false, true])('shows its first notification uncovered (sidebar=%s)', async (withSidebar) => {
    await abrir(withSidebar);

    const primero = document.querySelector('[data-testid="notif-item"]');
    const tabs = document.querySelector('[role="tablist"]');
    const fila = primero.getBoundingClientRect();
    const pestañas = tabs.getBoundingClientRect();
    expect(pestañas.height).toBeGreaterThan(0);

    // The tab strip is not squeezed by the list: the whole strip and its first tab ("Todas")
    // keep their natural height, and the middle of that tab hits the tab.
    const todas = tabs.querySelector('[role="tab"]');
    const tab = todas.getBoundingClientRect();
    expect(tabs.clientHeight).toBeGreaterThanOrEqual(tabs.scrollHeight);
    expect(tab.height).toBeGreaterThanOrEqual(20);
    expect(todas.contains(document.elementFromPoint(tab.left + tab.width / 2, tab.top + tab.height / 2))).toBe(true);
    // The first row starts below the header and tabs, inside the viewport.
    expect(fila.top).toBeGreaterThanOrEqual(pestañas.bottom - 1);
    expect(fila.bottom).toBeLessThanOrEqual(HEIGHT);
    // Nothing is painted over it: the middle of the row hits the row itself.
    const hit = document.elementFromPoint(fila.left + fila.width / 2, fila.top + fila.height / 2);
    expect(primero.contains(hit)).toBe(true);

    await shot(`campana-${theme}${withSidebar ? '-sidebar' : ''}`);
  });
});
