/**
 * CRM → Mail templates (owner 17/12): real page and CSS, real Chromium, invented data. The picker, its fields and
 * "Mis plantillas" fit without cutting anything sideways, and Enviar stays in view. With `VITE_MAIL_CHIPS_SHOTS_DIR` it
 * takes the PR screenshots.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import MailBandeja from '../../pages/MailBandeja';
import ComposeWindow from '../../components/mail/ComposeWindow';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import { useAuthStore } from '../../store/authStore';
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
const plantilla = (t) => ({ subject: '', mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [], ...t });
const own = (v) => ({ mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [], ...v });
const VARIABLES = [
  own({ id: 6, name: 'direccion', value: 'Av. Siempreviva 742, Planta Baja' }),
  own({ id: 7, name: 'horario', value: 'Lunes a viernes de 9 a 18' }),
];
const PLANTILLAS = [
  plantilla({
    id: 1,
    name: 'Presupuesto',
    subject: 'Presupuesto {numero_presupuesto}',
    body: 'Hola {nombre}:\n\nTe paso el presupuesto {numero_presupuesto} para {empresa}. Vale hasta el {vencimiento}.\n\nSaludos,\n{mi_nombre}',
  }),
  plantilla({ id: 2, name: 'Pedido listo para retirar por el depósito, con horarios y dirección de entrega', body: 'Te esperamos en {direccion}.', role_ids: [4], user_ids: [7], variables: [VARIABLES[0]],
    own_variables: [{ id: 6, name: 'direccion', shared: null, to: ['Bruno Demo', 'rol Ventas'], user_ids: [7], role_ids: [4] }] }),
  plantilla({ id: 3, name: 'Bienvenida', body: 'x', mine: false, can_edit: false, shared_by: 'Marta Ríos' }),
];
const DESTINOS = {
  users: ['Ana Vendedora', 'Bruno Demo', 'Carla Demo', 'Diego Demo', 'Elena Demo', 'Fabio Demo'].map((name, i) => ({ id: i + 6, name })),
  roles: [{ id: 4, name: 'Ventas' }, { id: 5, name: 'Depósito' }],
};

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ user: { id: 1, nombre: 'Ana Vendedora' } }); // before the store below: a new user empties it
  useMailComposeStore.setState(emptyCompose);
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 0, no_leidos: 0, mensajes: [] } });
    if (url === '/mail/templates') return Promise.resolve({ data: PLANTILLAS });
    if (url === '/text-variables') return Promise.resolve({ data: { my_name: null, variables: VARIABLES } });
    if (url === '/mail/text-values') return Promise.resolve({ data: { contact: 'Laura Gómez', company: 'López SA', nombre: null, variables: {} } });
    if (url === '/mail/templates/recipients' || url === '/text-variables/recipients') return Promise.resolve({ data: DESTINOS });
    return Promise.resolve({ data: [] });
  });
});

describe.each([
  [1366, 768, 'light'],
  [1366, 768, 'dark'],
  [1920, 1080, 'light'],
  [1920, 1080, 'dark'],
  [390, 844, 'light'],
])('Mail templates (%i x %i, %s)', (width, height, theme) => {
  const shot = (name) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/plantillas-${name}-${width}-${theme}.png` });
  const fitsSideways = (el) => expect(el.scrollWidth).toBeLessThanOrEqual(el.clientWidth);

  const open = async () => {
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
    await userEvent.fill(page.getByRole('combobox', { name: 'Para' }), 'laura@example.org,');
  };
  const inside = (el) => {
    const { top, left, bottom, right } = el.getBoundingClientRect();
    expect(Math.min(top, left)).toBeGreaterThanOrEqual(0);
    expect(bottom).toBeLessThanOrEqual(height);
    expect(right).toBeLessThanOrEqual(width);
  };

  it('"{" opens the list next to what is being typed, in the message and in the subject', async () => {
    await open();
    const list = page.getByRole('listbox', { name: 'Variables' });
    await userEvent.click(page.getByLabelText('Asunto', { exact: true }));
    await userEvent.keyboard('Para {{empr');
    await expect.element(list).toBeVisible();
    await shot('lista-asunto');
    inside(list.element());
    await userEvent.keyboard('{Enter}');
    await expect.element(page.getByLabelText('Asunto', { exact: true })).toHaveValue('Para López SA');
    await userEvent.click(page.getByLabelText('Mensaje', { exact: true }));
    await userEvent.keyboard('Hola {{nombre}, te esperamos en {{');
    await expect.element(list).toBeVisible();
    await shot('lista-mensaje');
    inside(list.element());
    await userEvent.click(page.getByRole('option', { name: /direccion/ }));
    await expect.element(list).not.toBeInTheDocument();
    expect(page.getByLabelText('Mensaje', { exact: true }).element().textContent).toBe('Hola Laura Gómez, te esperamos en Av. Siempreviva 742, Planta Baja');
    expect(document.activeElement).toBe(page.getByLabelText('Mensaje', { exact: true }).element());
    const name = page.getByRole('textbox', { name: 'Nombre', exact: true });
    expect(name.element().offsetWidth).toBeGreaterThan(130); // a name fits in one line
    await userEvent.fill(name, 'Lau');
    await shot('panel');
    expect(page.getByLabelText('Mensaje', { exact: true }).element().textContent).toContain('Hola Lau, te');
    fitsSideways(page.getByRole('form', { name: 'Redactar mail' }).element());
  });

  it('the fields fit in the composer and the manager in its window', async () => {
    await open();
    await userEvent.selectOptions(page.getByLabelText('Plantilla', { exact: true }), 'Presupuesto');
    await userEvent.fill(page.getByRole('textbox', { name: 'Numero presupuesto' }), '0012');
    await expect.element(page.getByLabelText('Asunto', { exact: true })).toHaveValue('Presupuesto 0012');
    await shot('redactar');
    const dock = page.getByRole('form', { name: 'Redactar mail' }).element();
    fitsSideways(dock);
    const picker = page.getByRole('group', { name: 'Datos del mensaje' }).element();
    fitsSideways(picker.parentElement);
    // The first line of the message is in view while the fields are filled in.
    const linea = page.getByLabelText('Mensaje', { exact: true }).element().querySelector('p').getBoundingClientRect();
    const adjuntar = page.getByRole('button', { name: 'Adjuntar' }).element().getBoundingClientRect();
    expect(linea.bottom).toBeLessThan(adjuntar.top);
    const enviar = page.getByRole('button', { name: 'Enviar', exact: true }).element().getBoundingClientRect();
    expect(enviar.bottom).toBeLessThanOrEqual(height);

    await userEvent.click(page.getByRole('button', { name: 'Mis plantillas' }));
    await expect.element(page.getByText('Para: Bruno Demo, rol Ventas')).toBeVisible();
    await shot('lista');
    const modal = document.querySelector('.modal-body-tesla');
    fitsSideways(modal);
    await userEvent.click(page.getByRole('button', { name: /^Editar Pedido listo/ }));
    await expect.element(page.getByLabelText('Rol Ventas')).toBeChecked();
    await shot('editar');
    fitsSideways(modal);
    await userEvent.click(page.getByRole('button', { name: 'Cancelar' }));
    await userEvent.click(page.getByRole('tab', { name: 'Variables' }));
    await expect.element(page.getByText('Lunes a viernes de 9 a 18')).toBeVisible();
    await shot('variables');
    fitsSideways(modal);
  });
});
