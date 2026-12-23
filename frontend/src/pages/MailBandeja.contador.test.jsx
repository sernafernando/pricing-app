/**
 * The unread circle of CRM → Mail (Recibidos and the folder tree) changes at once with every action, everywhere, and
 * never stays apart from the server's count (owner 23/12: "si marco leido o leo algún mail el circulo con la cantidad
 * de no leidos no se borra hasta que refresheo"). The fake server keeps the mail, so each count is a real one.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import MailBandeja from './MailBandeja';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
// The live channel, with every listener of the page.
const canal = vi.hoisted(() => ({ oyentes: new Set(), alAbrir: new Set() }));
vi.mock('../contexts/SSEContext', () => ({
  useSSE: () => ({
    subscribe: (_, cb) => {
      canal.oyentes.add(cb);
      return () => canal.oyentes.delete(cb);
    },
    subscribeOpen: (cb) => {
      canal.alAbrir.add(cb);
      return () => canal.alAbrir.delete(cb);
    },
  }),
}));
const emitir = (data) => canal.oyentes.forEach((cb) => cb({ channel: 'mail:nuevo', data }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const mail = (id, extra = {}) => ({
  id,
  buzon_id: 1,
  entrante: true,
  de: 'cliente@example.org',
  de_nombre: 'Cliente Ejemplo',
  para: ['ventas@example.com'],
  asunto: `Mail ${id}`,
  fecha: '2026-12-14T13:00:00Z',
  tiene_adjuntos: false,
  extracto: '',
  leido: false,
  contraparte: 'cliente@example.org',
  vinculo: null,
  carpeta: 'INBOX',
  ...extra,
});
const NOMBRES = ['INBOX', 'INBOX.Archivo', 'INBOX.Trash'];

let servidor; // the mail as the server has it
let frenar; // url -> promise the answer waits for
const contar = (carpeta) => servidor.filter((m) => m.carpeta === carpeta && m.entrante && !m.leido).length;
const carpetas = () =>
  NOMBRES.map((nombre) => ({
    buzon_id: 1,
    nombre,
    delimitador: '.',
    papelera: nombre === 'INBOX.Trash',
    enviados: false,
    no_leidos: nombre === 'INBOX.Trash' ? 0 : contar(nombre),
  }));

const responder = (url) => {
  if (url === '/mail/mis-buzones') return [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }];
  if (url === '/mail/buzones/1/carpetas') return NOMBRES.map((nombre) => ({ nombre, destino: nombre !== 'INBOX.Trash' }));
  if (url === '/mail/carpetas') return carpetas();
  if (url === '/mail/mensajes')
    return { total: servidor.length, no_leidos: contar('INBOX'), mensajes: servidor.map((m) => ({ ...m })) };
  const id = Number(url.split('/').pop());
  const m = servidor.find((x) => x.id === id);
  m.leido = true;
  return { ...m, cc: [], bcc: [], texto: 'Hola', texto_visible: 'Hola', html: null, adjuntos: [], hilo: [] };
};

const aplicar = (url, { ids, leido, carpeta }) => {
  for (const m of servidor.filter((x) => ids.includes(x.id))) {
    if (url.endsWith('/leido')) m.leido = leido;
    if (url.endsWith('/mover')) m.carpeta = carpeta;
  }
  if (url.endsWith('/borrar')) servidor = servidor.filter((m) => !ids.includes(m.id));
  return { ok: ids, fallidos: [] };
};

beforeEach(() => {
  vi.clearAllMocks();
  servidor = [mail(1), mail(2), mail(3, { leido: true })];
  frenar = {};
  api.get.mockImplementation(async (url) => {
    const data = responder(url); // read now, answered when it is let go: a late answer carries old counts
    await frenar[url];
    return { data };
  });
  api.post.mockImplementation(async (url, cuerpo) => {
    await frenar[url];
    return { data: aplicar(url, cuerpo) };
  });
});
afterEach(() => vi.restoreAllMocks());

const nav = () => within(screen.getByRole('navigation', { name: 'Carpetas' }));
const circulo = (nombre) => {
  const c = within(nav().getByRole('button', { name: nombre })).queryByLabelText(/sin leer/);
  return c ? Number(c.textContent) : null;
};
const enTodos = (n) => {
  expect(circulo('Recibidos')).toBe(n);
  expect(circulo('INBOX')).toBe(n);
};
const abrir = async () => {
  render(
    <MemoryRouter initialEntries={['/mail']}>
      <MailBandeja />
    </MemoryRouter>,
  );
  await screen.findByText('Mail 1');
  await waitFor(() => enTodos(contar('INBOX') || null));
};
const elegir = (...ids) => ids.forEach((id) => fireEvent.click(screen.getByRole('checkbox', { name: `Seleccionar Mail ${id}` })));
const boton = (name) => fireEvent.click(screen.getByRole('button', { name }));
const puerta = () => {
  let abrirla;
  const promesa = new Promise((resolve, reject) => {
    abrirla = { ok: resolve, falla: () => reject(new Error('caído')) };
  });
  promesa.catch(() => {});
  return [promesa, abrirla];
};
const listas = () => api.get.mock.calls.filter(([url]) => url === '/mail/mensajes').length;

describe('the unread circle', () => {
  it('goes down in Recibidos and in the tree when a mail is read, without reloading the list', async () => {
    await abrir();
    const antes = listas();
    fireEvent.click(screen.getByText('Mail 1'));
    await screen.findByRole('article');
    await waitFor(() => enTodos(1));
    fireEvent.click(screen.getByText('Mail 2'));
    await waitFor(() => enTodos(null)); // zero: no circle
    await new Promise((r) => setTimeout(r, 300));
    expect(listas()).toBe(antes);
  });

  it('stays the same when the mail was already read', async () => {
    await abrir();
    fireEvent.click(screen.getByText('Mail 3'));
    await screen.findByRole('article');
    enTodos(2);
  });

  it.each([
    ['one mail read', [1], 'Marcar leído', '/mail/acciones/leido', 1],
    ['all of them read', [1, 2, 3], 'Marcar leído', '/mail/acciones/leido', null],
    ['one mail unread', [3], 'Marcar no leído', '/mail/acciones/leido', 3],
  ])('changes before the server answers: %s', async (_, ids, accion, url, queda) => {
    await abrir();
    const [espera, llave] = puerta();
    frenar[url] = espera;
    elegir(...ids);
    boton(accion);
    enTodos(queda);
    await act(async () => llave.ok());
    await waitFor(() => expect(contar('INBOX')).toBe(queda ?? 0));
    await waitFor(() => enTodos(queda));
  });

  it('goes back when the server refuses', async () => {
    await abrir();
    const [espera, llave] = puerta();
    frenar['/mail/acciones/leido'] = espera;
    elegir(1, 2);
    boton('Marcar leído');
    enTodos(null);
    frenar['/mail/carpetas'] = new Promise(() => {}); // the server's count never comes: it goes back by itself
    await act(async () => llave.falla());
    await waitFor(() => enTodos(2));
  });

  it('goes back when the mail could not be opened', async () => {
    await abrir();
    const real = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/mail/mensajes/1' ? Promise.reject(new Error('500')) : real(url)));
    fireEvent.click(screen.getByText('Mail 1'));
    await screen.findByText('No se pudo abrir el mail');
    await waitFor(() => enTodos(2));
  });

  it('follows an unread mail moved to another folder', async () => {
    await abrir();
    const [espera, llave] = puerta();
    frenar['/mail/acciones/mover'] = espera;
    elegir(1);
    boton('Mover');
    fireEvent.change(await screen.findByLabelText('Carpeta de destino'), { target: { value: 'INBOX.Archivo' } });
    boton('Mover 1 mail');
    enTodos(1);
    expect(circulo('Archivo')).toBe(1);
    await act(async () => llave.ok());
    await waitFor(() => expect(contar('INBOX.Archivo')).toBe(1));
    enTodos(1);
    expect(circulo('Archivo')).toBe(1);
  });

  it('drops an unread mail that is deleted', async () => {
    await abrir();
    const [espera, llave] = puerta();
    frenar['/mail/acciones/borrar'] = espera;
    elegir(1, 3);
    boton('Borrar');
    boton('Borrar 2 mails');
    enTodos(1);
    await act(async () => llave.ok());
    await waitFor(() => expect(servidor).toHaveLength(1));
    enTodos(1);
  });

  it('a late answer with the old count does not bring it back', async () => {
    await abrir();
    const [espera, llave] = puerta();
    frenar['/mail/carpetas'] = espera;
    act(() => window.dispatchEvent(new Event('online'))); // asks, and the answer is held with "2"
    await waitFor(() => expect(api.get.mock.calls.filter(([u]) => u === '/mail/carpetas')).toHaveLength(2));
    delete frenar['/mail/carpetas'];
    fireEvent.click(screen.getByText('Mail 1'));
    await waitFor(() => enTodos(1));
    await act(async () => llave.ok());
    enTodos(1);
  });
});

describe('the unread circle, from somewhere else', () => {
  it('another tab or user read a mail: circle and row change, the list is not reloaded', async () => {
    await abrir();
    const antes = listas();
    servidor[0].leido = true;
    act(() => emitir({ hint: 'leido', ids: [1] }));
    await waitFor(() => enTodos(1));
    expect(screen.getByText('Mail 1').closest('button[data-leido]')).toHaveAttribute('data-leido', 'true');
    await new Promise((r) => setTimeout(r, 300));
    expect(listas()).toBe(antes);
  });

  it.each([
    ['the tab is visible again', () => document.dispatchEvent(new Event('visibilitychange'))],
    ['the network is back', () => window.dispatchEvent(new Event('online'))],
    ['the live channel reopens', () => canal.alAbrir.forEach((cb) => cb())],
  ])('catches up when %s', async (_, vuelve) => {
    await abrir();
    servidor[0].leido = true;
    servidor.push(mail(4), mail(5)); // arrived meanwhile: the list and the circle say the same
    act(vuelve);
    await waitFor(() => enTodos(3));
    expect(await screen.findByText('Mail 5')).toBeInTheDocument();
    expect(screen.getByText('Mail 1').closest('button[data-leido]')).toHaveAttribute('data-leido', 'true');
  });

  it('Recibidos keeps its count when the folder tree never loaded', async () => {
    const real = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/mail/carpetas' ? Promise.reject(new Error('caído')) : real(url)));
    render(
      <MemoryRouter initialEntries={['/mail']}>
        <MailBandeja />
      </MemoryRouter>,
    );
    await screen.findByText('Mail 1');
    expect(circulo('Recibidos')).toBe(2);
    fireEvent.click(screen.getByText('Mail 1'));
    await waitFor(() => expect(circulo('Recibidos')).toBe(1));
    act(() => emitir({ hint: 'leido', ids: [1] })); // the notice of my own read: not counted twice
    expect(circulo('Recibidos')).toBe(1);
    act(() => emitir({ hint: 'leido', ids: [2] }));
    expect(circulo('Recibidos')).toBeNull();
  });

  it('a list read before the mail was opened does not show it unread again', async () => {
    await abrir();
    const antes = listas();
    const [espera, llave] = puerta();
    frenar['/mail/mensajes'] = espera;
    act(() => emitir({ hint: 'reload' })); // the list is asked, and its answer is held with Mail 1 unread
    await waitFor(() => expect(listas()).toBe(antes + 1));
    servidor[0].leido = true;
    act(() => emitir({ hint: 'leido', ids: [1] }));
    await act(async () => llave.ok());
    expect(screen.getByText('Mail 1').closest('button[data-leido]')).toHaveAttribute('data-leido', 'true');
  });

  it('keeps the last counts when the server does not answer', async () => {
    await abrir();
    api.get.mockRejectedValue(new Error('caído'));
    await act(async () => window.dispatchEvent(new Event('online')));
    await new Promise((r) => setTimeout(r, 200));
    enTodos(2);
  });
});
