/**
 * CRM → Mail composer, recipients as chips and CCO (handoffs/mail-destinatarios-cco-plantillas-tarea.md PR 1): real page
 * and CSS, real Chromium, invented data, at 1366 and 1920 in light and dark. Chips wrap inside their line, a wrong one
 * reads apart, and the footer's Enviar stays in view. With `VITE_MAIL_CHIPS_SHOTS_DIR` it takes the PR screenshots.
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

const SHOTS_DIR = import.meta.env.VITE_MAIL_CHIPS_SHOTS_DIR;
const ROOT_ID = 'capturas-root';

const ENVIADO = {
  id: 1, buzon_id: 1, entrante: false, leido: true, de: 'ventas@example.com', de_nombre: 'Ventas', para: ['compras@distribuidora-demo.com'],
  contraparte: 'compras@distribuidora-demo.com', asunto: 'Lista de precios diciembre', fecha: '2026-12-13T09:20:00Z',
  extracto: 'Te paso la lista actualizada con los precios mayoristas.', tiene_adjuntos: false, vinculo: null,
};
const ABIERTO = {
  ...ENVIADO, cc: ['administracion@distribuidora-demo.com'], bcc: ['gerencia@example.com'], html: null, adjuntos: [], hilo: [],
  texto: 'Hola,\n\nTe paso la lista actualizada con los precios mayoristas.', texto_visible: 'Hola,\n\nTe paso la lista actualizada con los precios mayoristas.',
};

beforeEach(() => {
  vi.clearAllMocks();
  useMailComposeStore.setState(emptyCompose);
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 1, no_leidos: 0, mensajes: [ENVIADO] } });
    if (url.startsWith('/mail/mensajes/')) return Promise.resolve({ data: ABIERTO });
    return Promise.resolve({ data: url === '/tipo-cambio/actual' ? null : [] });
  });
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const renderEn = (ruta, pantalla) =>
  render(
    <MemoryRouter initialEntries={[ruta]}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            {pantalla}
          </main>
        </div>
      </div>
      <ComposeWindow />
    </MemoryRouter>,
  );

describe.each([
  [1366, 768, 'light'],
  [1366, 768, 'dark'],
  [1920, 1080, 'light'],
  [1920, 1080, 'dark'],
])('Mail recipients (%i x %i, %s)', (width, height, theme) => {
  it('chips wrap inside the line, the wrong one reads apart and Enviar stays in view', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    renderEn('/mail', <MailBandeja />);
    await userEvent.click(page.getByText('Lista de precios diciembre', { exact: true }));
    await expect.element(page.getByText(/CCO: gerencia@example.com/)).toBeVisible();
    const ocultos = page.getByText(/CCO: gerencia@example.com/).element();
    expect(ocultos.scrollWidth).toBeLessThanOrEqual(ocultos.clientWidth); // whole, never cut
    await shot(`enviado-cco-${width}-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Nuevo mail' }));
    await shot(`vacio-${width}-${theme}`);
    const para = page.getByRole('combobox', { name: 'Para', exact: true });
    await userEvent.type(para, 'compras@distribuidora-demo.com laura.gomez@distribuidora-demo.com,martin.ruiz@cliente-demo.com;sofia@{Enter}');
    await userEvent.type(page.getByRole('combobox', { name: 'CC', exact: true }), 'administracion@distribuidora-demo.com');
    await userEvent.keyboard('{Tab}'); // closes it and moves on to CCO
    await expect.element(page.getByRole('combobox', { name: 'CCO', exact: true })).toHaveFocus();
    await userEvent.keyboard('gerencia@example.com ');
    await userEvent.click(page.getByRole('button', { name: 'Enviar' }));
    await expect.element(page.getByRole('alert')).toHaveTextContent('Corregí o quitá esta dirección de Para: sofia@');
    expect(api.post).not.toHaveBeenCalled();
    const form = page.getByRole('form', { name: 'Redactar mail' }).element();
    const dock = form.getBoundingClientRect();
    const chips = [...form.querySelectorAll('li')];
    expect(chips).toHaveLength(6);
    const linea = chips[0].closest('ul').parentElement;
    expect(linea.scrollHeight).toBeLessThanOrEqual(linea.clientHeight); // three rows fit without cutting a chip
    for (const li of chips) {
      const r = li.getBoundingClientRect();
      expect(r.left).toBeGreaterThanOrEqual(dock.left);
      expect(r.right).toBeLessThanOrEqual(dock.right);
    }
    expect(rgba(getComputedStyle(chips[3]).borderColor)).not.toEqual(rgba(getComputedStyle(chips[0]).borderColor));
    const enviar = page.getByRole('button', { name: 'Enviar' }).element().getBoundingClientRect();
    expect(enviar.bottom).toBeLessThanOrEqual(Math.min(dock.bottom, height));
    await shot(`chips-${width}-${theme}`);
    // Mouse: one click selects nothing, a double click edits the address in its place.
    await userEvent.dblClick(page.getByRole('button', { name: /^sofia@/ }));
    await expect.element(page.getByRole('textbox', { name: 'Editar sofia@' })).toHaveFocus();
    await shot(`editar-${width}-${theme}`);
    await userEvent.keyboard('estudio-demo.com{Enter}');
    await expect.element(page.getByRole('button', { name: 'sofia@estudio-demo.com', exact: true })).toBeVisible();
  });
});
