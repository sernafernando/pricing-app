/** The mail being written when the session ends (owner, 23/12: "an expired session must not lose the mail"), with the
 * app's real session store. Invented data. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ComposeWindow from './ComposeWindow';
import { useAuthStore } from '../../store/authStore';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import api, { authAPI } from '../../services/api';

const session = vi.hoisted(() => ({ expire: null }));
vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  authAPI: { login: vi.fn(), me: vi.fn() },
  registerAuthFailureHandler: (handler) => {
    session.expire = handler; // what api.js calls on a 401 that could not be renewed
  },
}));
vi.mock('../../store/authStore', (importOriginal) => importOriginal()); // the real one, setup.js replaces it
// As in the app: without a session there are no permissions.
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => Boolean(useAuthStore.getState().user) }) }));

const login = async (id) => {
  authAPI.login.mockResolvedValue({ data: { access_token: 't', refresh_token: 'r', usuario: { id, nombre: `Usuario ${id}` } } });
  await act(() => useAuthStore.getState().login('x', 'y'));
};
const store = () => useMailComposeStore.getState();
const open = (initial) => act(() => store().open(initial));
const form = () => screen.queryByRole('form', { name: 'Redactar mail' });
const subject = () => screen.getByLabelText('Asunto');
const message = () => screen.getByLabelText('Mensaje');
const click = (name) => fireEvent.click(screen.getByRole('button', { name }));
const expire = () => act(() => session.expire());

const writeMail = () => {
  open({ buzon_id: 1, para: ['laura@example.org'], cc: ['jefa@example.org'], bcc: ['oculta@example.org'] });
  fireEvent.change(subject(), { target: { value: 'Presupuesto' } });
  act(() => message().editor.commands.setContent('<p>Hola <strong>Laura</strong></p>', { emitUpdate: true }));
  fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [new File(['x'], 'lista.pdf')] } });
};

beforeEach(async () => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => (url === '/mail/templates' ? Promise.resolve({ data: [] }) : new Promise(() => {})));
  api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
  await act(() => useAuthStore.getState().logout());
  await login(7);
  act(() => useMailComposeStore.setState({ ...emptyCompose, mailboxes: [{ id: 1, direccion: 'ventas@example.com' }] }));
  render(<ComposeWindow />);
});

describe('ComposeWindow when the session ends', () => {
  it('an expired session keeps everything for the same user, and meanwhile nothing of it is in the page', async () => {
    writeMail();
    click('Minimizar');
    expire();
    expect(document.body.textContent).toBe('');
    expect(document.querySelector('form, input, [contenteditable]')).toBeNull();
    await login(7);
    expect(form()).toHaveAttribute('data-minimized', 'false');
    expect(subject()).toHaveValue('Presupuesto');
    expect(message().querySelector('strong')).toHaveTextContent('Laura');
    click('Enviar');
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar-con-adjuntos', expect.any(FormData)));
    const sent = api.post.mock.calls[0][1];
    expect(sent.getAll('archivos').map((f) => f.name)).toEqual(['lista.pdf']);
    expect(JSON.parse(sent.get('datos'))).toMatchObject({
      buzon_id: 1,
      para: ['laura@example.org'],
      cc: ['jefa@example.org'],
      bcc: ['oculta@example.org'],
      asunto: 'Presupuesto',
    });
  });

  it('another user who logs in gets nothing, and it does not come back afterwards', async () => {
    writeMail();
    expire();
    await login(8);
    expect(form()).not.toBeInTheDocument();
    expect(store()).toMatchObject(emptyCompose);
    expire();
    await login(7);
    expect(form()).not.toBeInTheDocument();
  });

  it('Cerrar sesión drops it, for the same user too', async () => {
    writeMail();
    await act(() => useAuthStore.getState().logout());
    expect(store()).toMatchObject(emptyCompose);
    await login(7);
    expect(form()).not.toBeInTheDocument();
  });

  it('Cerrar sesión drops it too when the session expires while it closes', async () => {
    writeMail();
    expire();
    expect(store().waitingFor).toBe(7);
    await act(() => useAuthStore.getState().logout());
    expect(store()).toMatchObject(emptyCompose);
    await login(7);
    expect(form()).not.toBeInTheDocument();
  });

  it('a send refused because the session expired comes back with its text to send again', async () => {
    writeMail();
    api.post.mockImplementation(() => {
      session.expire();
      return Promise.reject(new Error('401'));
    });
    await act(async () => click('Enviar'));
    expect(document.body.textContent).toBe('');
    await login(7);
    expect(subject()).toHaveValue('Presupuesto');
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Enviar' })).toBeEnabled();
  });

  it('a mail with nothing to lose is not kept', async () => {
    open({ buzon_id: 1 });
    expire();
    expect(store()).toMatchObject(emptyCompose);
  });

  it('its templates dialog does not stay over the login page', () => {
    writeMail();
    click('Mis plantillas');
    expect(screen.getByText('Plantillas de mail')).toBeInTheDocument();
    expire();
    expect(document.body.textContent).toBe('');
  });
});
