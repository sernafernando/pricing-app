/** The floating compose window: it lives outside the routes, so a mail being written stays, with its text and files,
 * while the user goes through Pricing. Invented data. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import ComposeWindow from './ComposeWindow';
import { useAuthStore } from '../../store/authStore';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import api from '../../services/api';
import appSource from '../../App.jsx?raw';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../store/authStore', async () => ({ useAuthStore: (await import('zustand')).create(() => ({ user: null })) }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => p === 'mail.escribir' }) }));

const store = () => useMailComposeStore.getState();
const open = (initial) => act(() => store().open(initial));
const App = () => (
  <MemoryRouter initialEntries={['/mail']}>
    <Link to="/tienda">Tienda</Link>
    <Routes>
      <Route path="/mail" element={<p>Página de mail</p>} />
      <Route path="/tienda" element={<p>Página de tienda</p>} />
    </Routes>
    <ComposeWindow />
  </MemoryRouter>
);
const form = () => screen.queryByRole('form', { name: 'Redactar mail' });
const subject = () => screen.getByLabelText('Asunto');
const message = () => screen.getByLabelText('Mensaje');
const click = (name) => fireEvent.click(screen.getByRole('button', { name }));
const write = (text) => fireEvent.change(subject(), { target: { value: text } });
const attach = (file) => fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });

beforeEach(() => {
  vi.clearAllMocks();
  act(() => useAuthStore.setState({ user: { id: 7, nombre: 'Ana Vendedora' } }));
  act(() => useMailComposeStore.setState({ ...emptyCompose, mailboxes: [{ id: 1, direccion: 'ventas@example.com' }] }));
  api.get.mockImplementation((url) => (url === '/mail/templates' ? Promise.resolve({ data: [] }) : new Promise(() => {})));
  api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
});

describe('ComposeWindow', () => {
  it('keeps the text, the format and the files while going to another page, and sends them from there', async () => {
    render(<App />);
    open({ buzon_id: 1, para: ['laura@example.org'] });
    write('Presupuesto');
    act(() => message().editor.commands.setContent('<p>Hola <strong>Laura</strong></p>', { emitUpdate: true }));
    const file = new File(['x'], 'lista.pdf', { type: 'application/pdf' });
    attach(file);
    fireEvent.click(screen.getByText('Tienda'));
    expect(screen.getByText('Página de tienda')).toBeInTheDocument();
    expect(subject()).toHaveValue('Presupuesto');
    expect(message().querySelector('strong')).toHaveTextContent('Laura');
    click('Enviar');
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar-con-adjuntos', expect.any(FormData)));
    expect(api.post.mock.calls[0][1].getAll('archivos').map((f) => f.name)).toEqual(['lista.pdf']);
    await waitFor(() => expect(form()).not.toBeInTheDocument(), { timeout: 2500 }); // sent: it closes by itself
    expect(store().changes).toBe(1); // the Mail page reloads its list
  });

  it('is mounted in App outside the routes, so no page change or reload of the permissions takes it away', () => {
    const at = appSource.indexOf('lazyElement(ComposeWindow)');
    expect(at).toBeGreaterThan(appSource.indexOf('<BrowserRouter'));
    expect(at).toBeLessThan(appSource.indexOf('<Routes>'));
  });

  it('minimizes to its header and comes back with everything', () => {
    render(<App />);
    open({ buzon_id: 1 });
    write('Presupuesto');
    click('Minimizar');
    expect(form()).toHaveAttribute('data-minimized', 'true');
    click('Restaurar');
    expect(form()).toHaveAttribute('data-minimized', 'false');
    expect(subject()).toHaveValue('Presupuesto');
    click('Minimizar');
    fireEvent.click(screen.getByText('Presupuesto')); // its title too
    expect(form()).toHaveAttribute('data-minimized', 'false');
  });

  it('what is typed in it never reaches the shortcuts of the page behind, except the calculator', () => {
    const page = vi.fn();
    window.addEventListener('keydown', page);
    render(<App />);
    open({ buzon_id: 1 });
    ['j', '1', 'Backspace', 'Escape', 'Enter', 'Tab'].forEach((key) => fireEvent.keyDown(message(), { key }));
    fireEvent.keyDown(screen.getByRole('button', { name: 'Minimizar' }), { key: 'Enter' });
    expect(page).not.toHaveBeenCalled();
    fireEvent.keyDown(message(), { key: 'p', ctrlKey: true });
    expect(page).toHaveBeenCalledTimes(1);
    window.removeEventListener('keydown', page);
  });

  it('asks before another mail takes the place of an unsaved one', () => {
    render(<App />);
    open({ buzon_id: 1 });
    write('Sin guardar');
    click('Minimizar');
    open({ buzon_id: 1, asunto: 'Re: Consulta', en_respuesta_a: 9 });
    expect(form()).toHaveAttribute('data-minimized', 'false');
    expect(screen.getByRole('alert')).toHaveTextContent('Tenés un mail sin guardar');
    click('Seguir con este');
    expect(subject()).toHaveValue('Sin guardar');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    open({ buzon_id: 1, asunto: 'Re: Consulta', en_respuesta_a: 9 });
    click('Descartar este');
    expect(subject()).toHaveValue('Re: Consulta');
    open({ buzon_id: 1 }); // nothing written in the reply: nothing to ask
    expect(subject()).toHaveValue('');
  });

  it('files alone, or a format a draft does not keep, are unsaved too', () => {
    render(<App />);
    open({ buzon_id: 1 });
    expect(store().mail.unsaved).toBe(false);
    attach(new File(['x'], 'lista.pdf'));
    expect(store().mail.unsaved).toBe(true);
    click(/Quitar/);
    expect(store().mail.unsaved).toBe(false);
    act(() => message().editor.commands.setContent('<p><strong>Hola</strong></p>', { emitUpdate: true }));
    expect(store().mail.unsaved).toBe(true);
  });

  it('the same mail opened again is the one already being written', () => {
    render(<App />);
    open({ buzon_id: 1, en_respuesta_a: 9 });
    write('Con cambios');
    click('Minimizar');
    open({ buzon_id: 1, en_respuesta_a: 9 });
    expect(form()).toHaveAttribute('data-minimized', 'false');
    expect(subject()).toHaveValue('Con cambios');
  });

  it('a saved draft is not unsaved, and changing it makes it so again', async () => {
    api.post.mockResolvedValue({ data: { id: 5 } });
    render(<App />);
    open({ buzon_id: 1 });
    write('Presupuesto');
    expect(store().mail.unsaved).toBe(true);
    click('Guardar borrador');
    await waitFor(() => expect(store().mail.unsaved).toBe(false));
    write('Presupuesto 2');
    expect(store().mail.unsaved).toBe(true);
  });

  it('comes back when a send made from the minimized window fails', async () => {
    let fail;
    api.post.mockReturnValue(new Promise((_, reject) => { fail = reject; }));
    render(<App />);
    open({ buzon_id: 1, para: ['laura@example.org'] });
    click('Enviar');
    click('Minimizar');
    await act(async () => fail(new Error('x')));
    expect(form()).toHaveAttribute('data-minimized', 'false');
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('a mail opened just after sending another one is not closed with it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<App />);
    open({ buzon_id: 1, para: ['laura@example.org'] });
    click('Enviar');
    await waitFor(() => expect(store().mail.sent).toBe(true));
    open({ buzon_id: 1, para: ['laura@example.org'] }); // the same one: a new mail, the other is gone
    act(() => vi.advanceTimersByTime(3000));
    vi.useRealTimers();
    expect(form()).toBeInTheDocument();
    expect(screen.queryByText('Enviado')).not.toBeInTheDocument();
  });

  it('another mail asked for while one is being sent opens when that one is sent', async () => {
    let finish;
    api.post.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    render(<App />);
    open({ buzon_id: 1, para: ['laura@example.org'] });
    write('El primero');
    click('Enviar');
    open({ buzon_id: 1, asunto: 'Re: Consulta', en_respuesta_a: 9 });
    expect(subject()).toHaveValue('El primero');
    await act(async () => finish({ data: { copia_en_enviados: true } }));
    expect(subject()).toHaveValue('Re: Consulta');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(store().changes).toBe(1);
  });

  it('warns before reloading the page only while something is unsaved', () => {
    const leave = () => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    render(<App />);
    open({ buzon_id: 1 });
    expect(leave()).toBe(false);
    write('x');
    expect(leave()).toBe(true);
  });

  it('ends with the session: the next user never sees it', () => {
    render(<App />);
    open({ buzon_id: 1 });
    write('De Ana');
    act(() => useAuthStore.setState({ user: { id: 7, nombre: 'Ana V.' } })); // the same user, read again
    expect(subject()).toHaveValue('De Ana');
    act(() => useAuthStore.setState({ user: null }));
    expect(form()).not.toBeInTheDocument();
    act(() => useAuthStore.setState({ user: { id: 8, nombre: 'Bruno' } }));
    open({});
    expect(subject()).toHaveValue('');
    expect(screen.queryByText('ventas@example.com')).not.toBeInTheDocument(); // nor its mailboxes
  });
});
