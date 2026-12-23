/**
 * The unread circle of CRM → Mail with "Agrupar por conversación" on: the same numbers, from the same source
 * (`useMailUnread`), changing at once with every action on a conversation. The fake server keeps the mail.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import MailBandeja from './MailBandeja';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
const canal = vi.hoisted(() => ({ oyentes: new Set() }));
vi.mock('../contexts/SSEContext', () => ({
  useSSE: () => ({
    subscribe: (_, cb) => {
      canal.oyentes.add(cb);
      return () => canal.oyentes.delete(cb);
    },
    subscribeOpen: () => () => {},
  }),
}));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const NOMBRES = ['INBOX', 'INBOX.Sent', 'INBOX.Archivo'];
const mail = (id, extra) => ({
  id, clave: '<a@x>', buzon_id: 1, entrante: true, leido: false, carpeta: 'INBOX', de: 'ana@example.org', de_nombre: 'Ana Prueba',
  para: ['ventas@example.com'], cc: [], asunto: 'Consulta', fecha: `2026-12-14T1${id}:00:00Z`, extracto: `extracto ${id}`, nivel: 0,
  tiene_adjuntos: false, contraparte: 'ana@example.org', vinculo: null, ...extra,
});
let servidor;
let frenar; // url -> promise the answer waits for
const contar = (carpeta) => servidor.filter((m) => m.carpeta === carpeta && m.entrante && !m.leido).length;
const conversaciones = () =>
  [...new Set(servidor.map((m) => m.clave))].map((clave) => {
    const suyos = servidor.filter((m) => m.clave === clave);
    return {
      clave, buzon_id: 1, asunto: suyos[0].asunto, participantes: ['Ana Prueba'], solo_enviados: false, cantidad: suyos.length,
      ids_no_leidos: suyos.filter((m) => m.entrante && !m.leido).map((m) => m.id), fecha: suyos.at(-1).fecha, extracto: suyos.at(-1).extracto,
      tiene_adjuntos: false, vinculo: null, ids: suyos.map((m) => m.id), carpetas: suyos.map((m) => m.carpeta),
      ids_enviados: suyos.filter((m) => !m.entrante).map((m) => m.id), coincidencias: [],
    };
  });
const responder = (url) => {
  if (url === '/mail/preferencias') return { agrupar: true };
  if (url === '/mail/mis-buzones') return [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }];
  if (url === '/mail/buzones/1/carpetas') return NOMBRES.map((nombre) => ({ nombre, destino: true }));
  if (url === '/mail/carpetas')
    return NOMBRES.map((nombre) => ({ buzon_id: 1, nombre, delimitador: '.', papelera: false, enviados: nombre.endsWith('Sent'), no_leidos: contar(nombre) }));
  if (url === '/mail/posicion') return { offset: 0 };
  if (url === '/mail/mensajes') return { total: servidor.length, no_leidos: contar('INBOX'), mensajes: servidor.map((m) => ({ ...m })) };
  if (url === '/mail/conversaciones') return { total: 2, no_leidos: contar('INBOX'), conversaciones: conversaciones() };
  const id = Number(url.match(/\d+/)[0]);
  const m = servidor.find((x) => x.id === id);
  if (url.endsWith('/conversacion')) return servidor.filter((x) => x.clave === m.clave).map((x) => ({ ...x }));
  m.leido = true;
  return { ...m, texto: `cuerpo ${id}`, texto_visible: `cuerpo ${id}`, html: null, adjuntos: [], hilo: [] };
};

beforeEach(() => {
  vi.clearAllMocks();
  frenar = {};
  servidor = [
    mail(1),
    mail(2, { entrante: false, leido: true, carpeta: 'INBOX.Sent' }),
    mail(3),
    mail(4, { carpeta: 'INBOX.Archivo' }),
    mail(5, { clave: '<b@x>', asunto: 'Factura' }),
  ];
  api.put.mockResolvedValue({ data: {} });
  api.get.mockImplementation(async (url) => {
    const espera = frenar[url];
    if (espera) await espera;
    return { data: responder(url) };
  });
  api.post.mockImplementation(async (url, { ids, leido, carpeta }) => {
    if (frenar[url]) await frenar[url];
    const suyos = servidor.filter((m) => ids.includes(m.id));
    if (url.endsWith('/leido')) suyos.forEach((m) => (m.leido = leido));
    if (url.endsWith('/mover')) suyos.filter((m) => m.entrante).forEach((m) => (m.carpeta = carpeta));
    if (url.endsWith('/borrar')) servidor = servidor.filter((m) => !ids.includes(m.id));
    return { data: { ok: ids, fallidos: [] } };
  });
});
afterEach(() => vi.restoreAllMocks());

const circulo = (nombre) => {
  const nav = within(screen.getByRole('navigation', { name: 'Carpetas' }));
  const c = within(nav.getByRole('button', { name: nombre })).queryByLabelText(/sin leer/);
  return c ? Number(c.textContent) : 0;
};
const circulos = () => ['Recibidos', 'INBOX', 'Archivo'].map(circulo);
const abrir = async () => {
  render(
    <MemoryRouter initialEntries={['/mail']}>
      <MailBandeja />
    </MemoryRouter>,
  );
  await screen.findByRole('checkbox', { name: 'Seleccionar la conversación Consulta' });
  await waitFor(() => expect(circulos()).toEqual([3, 3, 1]));
};
const puerta = () => {
  let ok;
  let falla;
  const promesa = new Promise((resolve, reject) => {
    ok = resolve;
    falla = () => reject(new Error('down'));
  });
  promesa.catch(() => {});
  return { promesa, ok, falla };
};
const elegir = () => fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar la conversación Consulta' }));
const boton = (name) => fireEvent.click(screen.getByRole('button', { name }));
const filaDe = (asunto) => within(screen.getByRole('list', { name: 'Mails' })).getByText(asunto).closest('button[data-fila]');

describe('grouped, the unread circles', () => {
  it('go down before the server answers when a conversation is read, folder by folder, and its row with them', async () => {
    await abrir();
    const [uno, tres, cuatro] = [puerta(), puerta(), puerta()];
    Object.assign(frenar, { '/mail/mensajes/1': uno.promesa, '/mail/mensajes/3': tres.promesa, '/mail/mensajes/4': cuatro.promesa });
    fireEvent.click(filaDe('Consulta'));
    await waitFor(() => expect(circulos()).toEqual([1, 1, 0]));
    [uno, tres, cuatro].forEach((p) => p.ok());
    await waitFor(() => expect(filaDe('Consulta')).toHaveAttribute('data-leido', 'true'));
    await waitFor(() => expect(circulos()).toEqual([1, 1, 0]));
  });

  it('come back when a mail could not be opened', async () => {
    await abrir();
    const cinco = puerta();
    frenar['/mail/mensajes/5'] = cinco.promesa;
    fireEvent.click(filaDe('Factura'));
    await waitFor(() => expect(circulos()).toEqual([2, 2, 1]));
    await act(async () => cinco.falla());
    await waitFor(() => expect(circulos()).toEqual([3, 3, 1]));
  });

  it.each([
    ['marking it read', '/mail/acciones/leido', () => boton('Marcar leído'), [1, 1, 0]],
    ['deleting it', '/mail/acciones/borrar', () => (boton(/^Borrar$/), boton('Borrar 4 mails')), [1, 1, 0]],
    [
      'moving it',
      '/mail/acciones/mover',
      async () => {
        boton(/^Mover$/);
        fireEvent.change(await screen.findByLabelText('Carpeta de destino'), { target: { value: 'INBOX.Archivo' } });
        boton('Mover 3 mails');
      },
      [1, 1, 3],
    ],
  ])('%s changes them at once, and a refusal puts them back', async (_, url, accion, despues) => {
    await abrir();
    const p = puerta();
    frenar[url] = p.promesa;
    elegir();
    await accion();
    await waitFor(() => expect(circulos()).toEqual(despues));
    await act(async () => p.falla());
    await waitFor(() => expect(circulos()).toEqual([3, 3, 1]));
  });

  it('a mail read in another tab changes its row without reloading the list', async () => {
    await abrir();
    const listas = () => api.get.mock.calls.filter(([url]) => url === '/mail/conversaciones').length;
    const antes = listas();
    servidor.find((m) => m.id === 5).leido = true;
    act(() => canal.oyentes.forEach((cb) => cb({ channel: 'mail:nuevo', data: { hint: 'leido', ids: [5] } })));
    await waitFor(() => expect(filaDe('Factura')).toHaveAttribute('data-leido', 'true'));
    await waitFor(() => expect(circulos()).toEqual([2, 2, 1]));
    expect(listas()).toBe(antes);
  });

  it('a mail marked unread and opened again in the reader is read again', async () => {
    await abrir();
    fireEvent.click(filaDe('Factura'));
    await screen.findByText('cuerpo 5');
    await waitFor(() => expect(circulos()).toEqual([2, 2, 1]));
    fireEvent.click(screen.getByRole('checkbox', { name: /^Seleccionar .*Factura/ }));
    boton('Marcar no leído');
    await waitFor(() => expect(filaDe('Factura')).toHaveAttribute('data-leido', 'false'));
    const linea = () => within(screen.getByRole('article')).getByRole('button', { name: /Ana Prueba/ });
    await waitFor(() => expect(linea()).toHaveTextContent('No leído'));
    fireEvent.click(linea()); // folded
    fireEvent.click(linea());
    await waitFor(() => expect(linea()).not.toHaveTextContent('No leído'));
    await waitFor(() => expect(circulos()).toEqual([2, 2, 1]));
    expect(servidor.find((m) => m.id === 5).leido).toBe(true);
  });

  const lineas = () => within(screen.getByRole('article')).getAllByRole('button', { name: /Ana Prueba/ });

  it('the conversation answering after its mail was read does not bring its "No leído" back', async () => {
    await abrir();
    fireEvent.click(screen.getByRole('button', { name: 'Abrir los 4 mails de Consulta' }));
    const enElArbol = await within(screen.getByRole('list', { name: 'Mails' })).findByText('extracto 1');
    const p = puerta();
    const responde = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) => {
      if (url !== '/mail/mensajes/1/conversacion') return responde(url);
      const data = responder(url); // read before the mail, answered after it
      await p.promesa;
      return { data };
    });
    fireEvent.click(enElArbol);
    await waitFor(() => expect(circulos()).toEqual([2, 2, 1]));
    await waitFor(() => expect(servidor.find((m) => m.id === 1).leido).toBe(true));
    await act(async () => p.ok());
    await screen.findByText('cuerpo 1');
    expect(lineas()[0]).not.toHaveTextContent('No leído');
    expect(lineas()[2]).toHaveTextContent('No leído'); // the others stay as they are
  });

  it('a mail of the open conversation read in another tab loses its "No leído" there too', async () => {
    servidor = servidor.map((m) => ({ ...m, leido: true }));
    render(
      <MemoryRouter initialEntries={['/mail']}>
        <MailBandeja />
      </MemoryRouter>,
    );
    await waitFor(() => expect(filaDe('Consulta')).toBeInTheDocument());
    fireEvent.click(filaDe('Consulta'));
    await screen.findByText('cuerpo 4');
    servidor.find((m) => m.id === 1).leido = false;
    act(() => canal.oyentes.forEach((cb) => cb({ channel: 'mail:nuevo', data: { hint: 'nuevo' } })));
    await waitFor(() => expect(lineas()[0]).toHaveTextContent('No leído'));
    servidor.find((m) => m.id === 1).leido = true;
    act(() => canal.oyentes.forEach((cb) => cb({ channel: 'mail:nuevo', data: { hint: 'leido', ids: [1] } })));
    await waitFor(() => expect(lineas()[0]).not.toHaveTextContent('No leído'));
  });

  it('the saved choice arriving late does not undo the one just made', async () => {
    const p = puerta();
    frenar['/mail/preferencias'] = p.promesa;
    render(
      <MemoryRouter initialEntries={['/mail']}>
        <MailBandeja />
      </MemoryRouter>,
    );
    const tilde = await screen.findByRole('checkbox', { name: 'Agrupar por conversación' });
    fireEvent.click(tilde);
    await waitFor(() => expect(tilde).toBeChecked());
    fireEvent.click(tilde);
    await waitFor(() => expect(tilde).not.toBeChecked());
    await act(async () => p.ok());
    expect(tilde).not.toBeChecked();
  });
});
