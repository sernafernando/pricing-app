/**
 * CRM → Mail composer, address suggestions (handoffs/mail-destinatarios-cco-plantillas-tarea.md): real page and CSS,
 * real Chromium, invented data. The list stays inside the composer, over its lines, and no address is cut without its
 * ellipsis. With `VITE_MAIL_CHIPS_SHOTS_DIR` it takes the PR screenshots.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { rgba, setTheme } from './visualHelpers';
import api from '../../services/api';
import MailBandeja from '../../pages/MailBandeja';
import ComposeWindow from '../../components/mail/ComposeWindow';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import layout from '../../components/AppLayout.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const SHOTS_DIR = import.meta.env.VITE_MAIL_CHIPS_SHOTS_DIR;
const ROOT_ID = 'capturas-root';
const SUGERENCIAS = [
  { direccion: 'laura.gomez@distribuidora-demo.com', nombre: 'Laura Gómez', empresa: 'Distribuidora Demo SA', tipo: 'cliente' },
  { direccion: 'compras@distribuidora-demo.com', nombre: null, empresa: 'Distribuidora Demo SA', tipo: 'cliente' },
  { direccion: 'distribucion@mayorista-demo.com', nombre: 'Marta Ríos', empresa: 'Mayorista Demo', tipo: 'proveedor' },
  { direccion: 'sofia.distribucion@example.com', nombre: 'Sofía Distribución', empresa: null, tipo: 'usuario' },
  { direccion: 'avisos-de-distribucion-y-logistica-del-interior@transporte-con-un-nombre-muy-largo-demo.com', nombre: null, empresa: null, tipo: 'mail' },
  ...[1, 2, 3, 4].map((n) => ({ direccion: `distri${n}@example.org`, nombre: null, empresa: null, tipo: 'mail' })),
];

beforeEach(() => {
  vi.clearAllMocks();
  useMailComposeStore.setState(emptyCompose);
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 0, no_leidos: 0, mensajes: [] } });
    if (url === '/mail/sugerencias') return Promise.resolve({ data: SUGERENCIAS });
    return Promise.resolve({ data: [] });
  });
});

describe.each([
  [1366, 768, 'light'],
  [1366, 768, 'dark'],
  [1920, 1080, 'light'],
  [1920, 1080, 'dark'],
  [390, 844, 'light'],
])('Mail suggestions (%i x %i, %s)', (width, height, theme) => {
  it('the list fits in the composer and the keyboard’s choice reads apart', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    render(
      <MemoryRouter initialEntries={['/mail']}>
        <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
          <div className={layout.mainWrapper} data-sidebar-expanded="false" data-sidebar-hidden="true">
            <main className={layout.mainContent} style={{ marginTop: 0 }}>
              <MailBandeja />
            </main>
          </div>
        </div>
        <ComposeWindow />
      </MemoryRouter>,
    );
    await userEvent.click(page.getByRole('button', { name: 'Nuevo mail' }));
    // CCO is the lowest of the three: if its list fits, so do the others.
    for (const campo of ['Para', 'CCO']) {
      await userEvent.click(page.getByRole('combobox', { name: campo, exact: true }));
      await userEvent.keyboard('distri');
      const lista = page.getByRole('listbox', { name: `Sugerencias para ${campo}` });
      await expect.element(lista).toBeVisible();
      await userEvent.keyboard('{ArrowDown}{ArrowDown}');
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/sugerencias-${campo}-${width}-${theme}.png`, element: document.getElementById(ROOT_ID) });
      const dock = page.getByRole('form', { name: 'Redactar mail' }).element().getBoundingClientRect();
      const caja = lista.element().getBoundingClientRect();
      expect(caja.left).toBeGreaterThanOrEqual(dock.left);
      expect(caja.right).toBeLessThanOrEqual(dock.right);
      expect(caja.bottom).toBeLessThanOrEqual(Math.min(dock.bottom, height));
      const opciones = [...lista.element().querySelectorAll('[role="option"]')];
      expect(opciones).toHaveLength(8);
      expect(lista.element().scrollWidth).toBeLessThanOrEqual(lista.element().clientWidth);
      const [primera, elegida] = opciones.map((o) => rgba(getComputedStyle(o).backgroundColor));
      expect(elegida).not.toEqual(primera);
      // Nothing of the lines below shows through or on top of it.
      const r = opciones[2].getBoundingClientRect();
      expect(lista.element().contains(document.elementFromPoint(r.left + 20, r.top + r.height / 2))).toBe(true);
      await userEvent.keyboard('{Enter}');
      await expect.element(page.getByRole('button', { name: 'compras@distribuidora-demo.com', exact: true })).toBeVisible();
      if (campo === 'Para') await userEvent.click(page.getByRole('button', { name: 'Quitar compras@distribuidora-demo.com' }));
    }
  });
});
