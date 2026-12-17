/**
 * Mail domains (handoffs/mail-dominios-servidor-tarea.md): real Admin page next to the real sidebar, real CSS, real
 * Chromium, invented data, at 1440 in light and dark. Admin → Mail shows Dominios above Buzones in direction A, the
 * domain is edited in the side panel, and a new mailbox typed with an address of a loaded domain gets its servers and
 * its user. With `VITE_MAIL_DOMINIOS_SHOTS_DIR` it also takes the PR screenshots.
 *   VITE_MAIL_DOMINIOS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/mailDominios.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Admin from '../../pages/Admin';
import Sidebar from '../../components/Sidebar';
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

const SHOTS_DIR = import.meta.env.VITE_MAIL_DOMINIOS_SHOTS_DIR;
const ROOT_ID = 'capturas-root';

const DOMINIOS = [
  {
    id: 1,
    dominio: 'example.com',
    imap_host: 'imap.example.com',
    imap_puerto: 993,
    smtp_host: 'smtp.example.com',
    smtp_puerto: 465,
    usuario_es_direccion: true,
    buzones: 2,
  },
  {
    id: 2,
    dominio: 'distribuidora-demo.com.ar',
    imap_host: 'mail.distribuidora-demo.com.ar',
    imap_puerto: 993,
    smtp_host: 'mail.distribuidora-demo.com.ar',
    smtp_puerto: 587,
    usuario_es_direccion: false,
    buzones: 0,
  },
];
const BUZON = (id, direccion, nombre) => ({
  id,
  direccion,
  nombre,
  imap_host: 'imap.example.com',
  imap_puerto: 993,
  smtp_host: 'smtp.example.com',
  smtp_puerto: 465,
  usuario: direccion,
  carpeta_enviados: 'INBOX.Sent',
  activo: true,
  ultimo_error: null,
  tiene_password: true,
  usuario_ids: [1],
  rol_ids: [],
});
const BUZONES = [BUZON(1, 'ventas@example.com', 'Ventas'), BUZON(2, 'compras@example.com', 'Compras')];

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => {
    if (url === '/mail/dominios') return Promise.resolve({ data: DOMINIOS });
    if (url === '/mail/buzones') return Promise.resolve({ data: BUZONES });
    if (url === '/mail/firmas') return Promise.resolve({ data: { usuarios: [], buzones: [] } });
    if (url === '/usuarios') return Promise.resolve({ data: [{ id: 1, nombre: 'Ana Torres' }] });
    if (url === '/roles') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: url === '/tipo-cambio/actual' ? null : [] });
  });
});

const shot = async (name, element = document.getElementById(ROOT_ID)) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element });
};

const renderAdmin = () =>
  render(
    <MemoryRouter initialEntries={['/admin']}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            <Admin />
          </main>
        </div>
      </div>
    </MemoryRouter>,
  );

describe.each(['light', 'dark'])('Mail domains (%s)', (theme) => {
  beforeEach(async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
  });

  it('Dominios sits above Buzones in direction A: centered headers, rows that line up', async () => {
    renderAdmin();
    await userEvent.click(page.getByRole('button', { name: /^Mail$/ }));
    const tabla = page.getByRole('table', { name: 'Dominios de mail' });
    await expect.element(tabla).toBeVisible();
    await expect.element(page.getByText('587 · STARTTLS')).toBeVisible();
    for (const th of tabla.element().querySelectorAll('th')) expect(getComputedStyle(th).textAlign).toBe('center');
    for (const tr of tabla.element().querySelectorAll('tbody tr')) {
      const fondos = [...tr.children].map((td) => Math.round(td.getBoundingClientRect().bottom));
      expect(new Set(fondos).size).toBe(1);
    }
    const buzones = page.getByRole('button', { name: /Nuevo buzón/ }).element().getBoundingClientRect();
    expect(buzones.top).toBeGreaterThan(tabla.element().getBoundingClientRect().bottom);
    await shot(`despues-01-admin-dominios-${theme}`);
  });

  it('a domain is edited in the side panel on the right, never a centered modal', async () => {
    renderAdmin();
    await userEvent.click(page.getByRole('button', { name: /^Mail$/ }));
    await userEvent.click(page.getByRole('button', { name: 'Editar example.com' }));
    const panel = page.getByRole('complementary', { name: 'Dominio example.com' });
    await expect.element(panel.getByText('Los 2 buzones ya cargados no cambian', { exact: false })).toBeVisible();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    const caja = panel.element().getBoundingClientRect();
    expect(Math.round(caja.right)).toBe(window.innerWidth);
    const guardar = panel.getByRole('button', { name: /Guardar dominio/ }).element().getBoundingClientRect();
    expect(guardar.bottom).toBeLessThanOrEqual(window.innerHeight);
    // Every action of the panel fits inside it (the delete button was cut off at the right edge in the footer).
    for (const b of panel.element().querySelectorAll('button')) {
      expect(b.getBoundingClientRect().right).toBeLessThanOrEqual(caja.right);
    }
    await shot(`despues-02-admin-editar-dominio-${theme}`, document.body);
  });

  it('a new mailbox typed with an address of a loaded domain gets its servers and its user', async () => {
    renderAdmin();
    await userEvent.click(page.getByRole('button', { name: /^Mail$/ }));
    await userEvent.click(page.getByRole('button', { name: /Nuevo buzón/ }));
    await expect.element(page.getByRole('combobox', { name: 'Dominio' })).toBeVisible();
    await userEvent.fill(page.getByLabelText('Dirección'), 'postventa@example.com');
    await expect.element(page.getByLabelText('Servidor IMAP')).toHaveValue('imap.example.com');
    await expect.element(page.getByLabelText('Usuario', { exact: true })).toHaveValue('postventa@example.com');
    page.getByRole('combobox', { name: 'Dominio' }).element().scrollIntoView({ block: 'center' });
    await shot(`despues-03-nuevo-buzon-con-dominio-${theme}`);
  });
});
