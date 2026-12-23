/**
 * Mail grouped by conversation (odd/tasks/mail-conversaciones.md S1-S7): a switch each user turns on, off by default.
 * With it off, MailBandeja.test.jsx pins the plain list as it was. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { Link, MemoryRouter } from 'react-router-dom';
import MailBandeja from './MailBandeja';
import ComposeWindow from '../components/mail/ComposeWindow';
import { emptyCompose, useMailComposeStore } from '../store/mailComposeStore';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
const sse = vi.hoisted(() => ({ oyentes: new Set() })); // every listener of the page, as the real channel
vi.mock('../hooks/useSSEChannel', async () => {
  const { useEffect } = await import('react');
  return {
    useSSEChannel: (_, handler) =>
      useEffect(() => {
        sse.oyentes.add(handler);
        return () => sse.oyentes.delete(handler);
      }, [handler]),
  };
});
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const mail = (id, over) => ({
  id, buzon_id: 1, entrante: true, leido: true, de: 'ana@example.org', de_nombre: 'Ana Prueba', para: ['ventas@example.com'], cc: [],
  asunto: 'Consulta de stock', fecha: `2026-12-1${id}T13:00:00Z`, extracto: `extracto ${id}`, carpeta: 'INBOX', tiene_adjuntos: false,
  contraparte: 'ana@example.org', vinculo: null, ...over,
});
// 1 ← 2 (ours) ← 3 (unread, in Archivo); 5 on its own.
const M1 = mail(1);
const M2 = mail(2, { entrante: false, de: 'ventas@example.com', de_nombre: 'Ventas', carpeta: 'INBOX.Sent', asunto: 'Re: Consulta de stock' });
const M3 = mail(3, { leido: false, carpeta: 'INBOX.Archivo', asunto: 'Re: Consulta de stock' });
const M5 = mail(5, { asunto: 'Factura' });
const MAILS = [M1, M2, M3, M5];
const ARBOL = [{ ...M1, nivel: 0 }, { ...M2, nivel: 1 }, { ...M3, nivel: 2 }];
const conCarpetas = (c) => ({ carpetas: c.ids.map((id) => MAILS.find((m) => m.id === id)?.carpeta ?? 'INBOX'), ...c });
const conv = (over) => conCarpetas({
  clave: '<1@x>', buzon_id: 1, asunto: 'Consulta de stock', participantes: ['Ana Prueba', 'Ventas'], solo_enviados: false, cantidad: 3,
  ids_no_leidos: [3], fecha: M3.fecha, extracto: 'extracto 3', tiene_adjuntos: false, vinculo: null, ids: [1, 2, 3], ids_enviados: [2],
  coincidencias: [], ...over,
});
const SOLA = conv({ clave: '<5@x>', asunto: 'Factura', participantes: ['Ana Prueba'], cantidad: 1, ids_no_leidos: [], ids: [5], ids_enviados: [], extracto: 'extracto 5' });

let datos;
beforeEach(() => {
  vi.clearAllMocks();
  useMailComposeStore.setState(emptyCompose);
  datos = { agrupar: true, pagina: { total: 2, no_leidos: 0, conversaciones: [SOLA, conv()] }, arbol: ARBOL, posicion: 0 };
  api.put.mockResolvedValue({ data: {} });
  api.post.mockResolvedValue({ data: { ok: [], fallidos: [] } });
  api.get.mockImplementation((url) => {
    const uno = url.match(/^\/mail\/mensajes\/(\d+)$/);
    if (uno) {
      const m = MAILS.find((x) => x.id === Number(uno[1]));
      return Promise.resolve({ data: { ...m, leido: true, texto: `cuerpo ${m.id}\n> citado`, texto_visible: `cuerpo ${m.id}`, html: null, adjuntos: [], hilo: [] } });
    }
    if (/^\/mail\/mensajes\/\d+\/conversacion$/.test(url)) return Promise.resolve({ data: url.includes('/5/') ? [{ ...M5, nivel: 0 }] : datos.arbol });
    if (url === '/mail/preferencias') return Promise.resolve({ data: { agrupar: datos.agrupar } });
    if (url === '/mail/conversaciones') return Promise.resolve({ data: datos.pagina });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 4, no_leidos: 0, mensajes: [M5, M3, M2, M1] } });
    if (url === '/mail/posicion') return Promise.resolve({ data: { offset: datos.posicion } });
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/seleccion-conversaciones') return Promise.resolve({ data: { ids: [1, 2, 3, 5, 8, 9], total: 60, conversaciones: 4, ids_enviados: [2, 9] } });
    if (url === '/mail/buzones/1/carpetas') return Promise.resolve({ data: [{ nombre: 'INBOX.Archivo', destino: true }] });
    if (url === '/mail/carpetas')
      return Promise.resolve({
        data: [
          { buzon_id: 1, nombre: 'INBOX', delimitador: '.', no_leidos: 0 },
          { buzon_id: 1, nombre: 'INBOX.Sent', delimitador: '.', enviados: true, no_leidos: 0 },
          { buzon_id: 1, nombre: 'INBOX.Archivo', delimitador: '.', no_leidos: 1 },
        ],
      });
    return Promise.resolve({ data: [] });
  });
});

const abrir = (ruta = '/mail') =>
  render(
    <MemoryRouter initialEntries={[ruta]}>
      <MailBandeja />
      <ComposeWindow />
    </MemoryRouter>,
  );
const lista = () => screen.getByRole('list', { name: 'Mails' });
const filas = () => [...lista().querySelectorAll('button[data-fila]')];
// The list on screen is replaced when the view changes: look for it again on every try.
const fila = (texto) =>
  waitFor(() => {
    const boton = within(lista()).getByText(texto).closest('button[data-fila]');
    expect(boton).not.toBeNull(); // still the plain list
    return boton;
  });
const tilde = () => screen.getByRole('checkbox', { name: 'Agrupar por conversación' });
const pedidos = (url) => api.get.mock.calls.filter(([u]) => u === url);
const desplegar = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Abrir los 3 mails de Consulta de stock' }));
  await within(lista()).findByText('extracto 2');
};

describe('the switch', () => {
  it('is off by default: the plain list, and nothing of the grouped one is asked for', async () => {
    datos.agrupar = false;
    abrir();
    await screen.findByText('Factura');
    expect(tilde()).not.toBeChecked();
    expect(pedidos('/mail/conversaciones')).toEqual([]);
    expect(pedidos('/mail/mensajes')[0][1]).toEqual({ params: { offset: 0, limit: 50 } });
  });

  it('turning it on keeps the open mail, what is ticked, the filters and the place, and remembers it', async () => {
    datos.agrupar = false;
    datos.posicion = 73;
    abrir();
    fireEvent.click(screen.getByRole('button', { name: 'Recibidos' }));
    await screen.findByText('Factura');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar Factura' }));
    fireEvent.click(screen.getByText('extracto 1'));
    expect(await screen.findByRole('article')).toHaveTextContent('cuerpo 1');
    fireEvent.click(tilde());
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/mail/preferencias', { agrupar: true }));
    expect(api.get).toHaveBeenCalledWith('/mail/posicion', { params: { mensaje_id: 1, agrupar: true, carpeta: 'recibidos' } });
    await waitFor(() => expect(pedidos('/mail/conversaciones')).toEqual([['/mail/conversaciones', { params: { carpeta: 'recibidos', offset: 50, limit: 50 } }]]));
    expect(await screen.findByText('1 mail de 1 conversación')).toBeInTheDocument();
    expect(screen.getByRole('article')).toHaveTextContent('cuerpo 1');
    // And back.
    fireEvent.click(tilde());
    await waitFor(() => expect(api.put).toHaveBeenLastCalledWith('/mail/preferencias', { agrupar: false }));
    expect(await screen.findByText('1 seleccionado')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('article')).not.toHaveTextContent('3 mails')); // the plain reader
    expect(screen.getByRole('article')).toHaveTextContent('cuerpo 1');
  });

  it('says so when the choice could not be saved', async () => {
    datos.agrupar = false;
    api.put.mockRejectedValue(new Error('x'));
    abrir();
    await screen.findByText('Factura');
    fireEvent.click(tilde());
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo guardar');
    await fila('Factura'); // the grouped list is in: its load does not wipe the warning
    expect(screen.getByRole('alert')).toHaveTextContent('No se pudo guardar');
    expect(tilde()).toBeChecked();
  });
});

describe('the grouped list', () => {
  it('shows one closed row per conversation, and its tree when opened', async () => {
    abrir();
    const f = await fila('Consulta de stock');
    expect(filas()).toHaveLength(2);
    expect(f).toHaveTextContent('Ana Prueba, Ventas');
    expect(f).toHaveTextContent('1 sin leer');
    expect(within(f).getByTitle('3 mails')).toHaveTextContent('3');
    await desplegar();
    const hijas = [...lista().querySelectorAll('li[data-hija]')];
    expect(hijas.map((li) => li.style.getPropertyValue('--nivel'))).toEqual(['1', '2']);
    expect(hijas[0]).toHaveTextContent('Enviados');
    expect(hijas[1]).toHaveTextContent('Archivo');
    expect(screen.queryByRole('article')).not.toBeInTheDocument(); // the arrow opens no mail
  });

  it('moves and opens with the arrow keys, without reading anything', async () => {
    abrir();
    (await fila('Factura')).focus();
    const tecla = (key) => fireEvent.keyDown(document.activeElement, { key });
    tecla('ArrowDown');
    expect(document.activeElement).toBe(filas()[1]);
    tecla('ArrowRight');
    await within(lista()).findByText('extracto 2');
    tecla('ArrowRight');
    tecla('ArrowDown');
    expect(document.activeElement).toBe(filas()[3]);
    tecla('ArrowLeft');
    expect(document.activeElement).toBe(filas()[1]);
    tecla('ArrowLeft');
    expect(filas()).toHaveLength(2);
    expect(pedidos('/mail/mensajes/1').length + pedidos('/mail/mensajes/3').length).toBe(0);
  });

  it('marks what the search matched, on the closed row and in the tree', async () => {
    datos.pagina = { total: 1, no_leidos: 0, conversaciones: [conv({ coincidencias: [2] })] };
    abrir();
    expect(await fila('Consulta de stock')).toHaveTextContent('Coincide 1 de 3');
    await desplegar();
    expect([...lista().querySelectorAll('li[data-hija]')].map((li) => /Coincide/.test(li.textContent))).toEqual([true, false]);
  });
});

describe('actions', () => {
  const marcar = async () => fireEvent.click(await screen.findByRole('checkbox', { name: 'Seleccionar la conversación Consulta de stock' }));

  it('on a closed row are for the whole conversation, saying how many mails, and deleting asks first', async () => {
    abrir();
    await marcar();
    expect(screen.getByText('3 mails de 1 conversación')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Borrar$/ }));
    expect(screen.getByRole('alertdialog')).toHaveTextContent('¿Borrar 3 mails de 1 conversación?');
    expect(screen.getByRole('alertdialog')).toHaveTextContent('Incluye 1 que mandamos nosotros.');
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Borrar 3 mails' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/acciones/borrar', { ids: [1, 2, 3] }));
  });

  it('moving leaves our sent mail in Enviados and says so', async () => {
    abrir();
    await marcar();
    fireEvent.click(screen.getByRole('button', { name: /^Mover$/ }));
    fireEvent.change(await screen.findByLabelText('Carpeta de destino'), { target: { value: 'INBOX.Archivo' } });
    expect(screen.getByText(/Se mueven 2 mails de 1 conversación. El que mandamos nosotros queda en Enviados/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Mover 2 mails' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/acciones/mover', { ids: [1, 2, 3], carpeta: 'INBOX.Archivo', dejar_enviados: true }),
    );
  });

  it('never move our own mail out of Enviados, not even a conversation made only of it', async () => {
    datos.pagina = { total: 1, no_leidos: 0, conversaciones: [conv({ ids: [2], cantidad: 1, ids_no_leidos: [], ids_enviados: [2], solo_enviados: true })] };
    abrir();
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Seleccionar Consulta de stock' }));
    expect(screen.getByRole('button', { name: /^Mover$/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Mover$/ })).toHaveAttribute('title', 'Los mails que mandamos nosotros quedan en Enviados');
  });

  it('linking shows every address, ticks only the outside senders and links nothing before the last click', async () => {
    const direcciones = [
      { direccion: 'ana@example.org', nombre: 'Ana Prueba', mails: 2, propia: false, sugerida: true, vinculo: null },
      { direccion: 'transporte@example.net', nombre: null, mails: 1, propia: false, sugerida: false, vinculo: null },
      { direccion: 'compras@example.com', nombre: null, mails: 1, propia: true, sugerida: false, vinculo: null },
      { direccion: 'ya@example.org', nombre: null, mails: 1, propia: false, sugerida: false, vinculo: { tipo: 'cliente', id: 7, nombre: 'Otro SA' } },
    ];
    api.post.mockImplementation((url) => Promise.resolve({ data: url.endsWith('/direcciones') ? direcciones : { ok: [1, 3], fallidos: [] } }));
    const normal = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/mail/vincular/clientes' ? Promise.resolve({ data: [{ id: 100, nombre: 'Cliente SA' }] }) : normal(url)));
    const enlaces = () => api.post.mock.calls.filter(([url]) => url === '/mail/acciones/vincular');
    abrir();
    await marcar();
    fireEvent.click(screen.getByRole('button', { name: /Vincular a cliente/ }));
    const ana = await screen.findByRole('checkbox', { name: /ana@example.org/ });
    expect(api.post).toHaveBeenCalledWith('/mail/acciones/direcciones', { ids: [1, 2, 3] });
    expect(ana).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /transporte@example.net/ })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: /compras@example.com/ })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /ya@example.org.*Otro SA/ })).not.toBeChecked();
    fireEvent.change(screen.getByLabelText('Buscar cliente'), { target: { value: 'cliente' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Cliente SA' }));
    expect(enlaces()).toEqual([]);
    fireEvent.click(screen.getByRole('checkbox', { name: /transporte@example.net/ }));
    fireEvent.click(ana);
    fireEvent.click(screen.getByRole('checkbox', { name: /transporte@example.net/ }));
    expect(screen.getByRole('button', { name: /^Vincular 0 direcciones/ })).toBeDisabled();
    fireEvent.click(ana);
    fireEvent.click(screen.getByRole('button', { name: 'Vincular 1 dirección a Cliente SA' }));
    await waitFor(() => expect(enlaces()).toEqual([['/mail/acciones/vincular', { ids: [1, 2, 3], cliente_cust_id: 100, direcciones: ['ana@example.org'] }]]));
  });

  it('on an open row are for that mail only', async () => {
    abrir();
    await desplegar();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar Consulta de stock' }));
    fireEvent.click(screen.getByRole('button', { name: /Marcar no leído/ }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/acciones/leido', { ids: [1], leido: false }));
    // Closed again with one of its three ticked: neither ticked nor empty.
    fireEvent.click(screen.getByRole('checkbox', { name: /Seleccionar Ventas/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar los 3 mails de Consulta de stock' }));
    expect(screen.getByRole('checkbox', { name: 'Seleccionar la conversación Consulta de stock' }).indeterminate).toBe(true);
  });

  it('selects every conversation of the filter, saying how many it took', async () => {
    datos.pagina = { ...datos.pagina, total: 60 };
    abrir();
    await fila('Factura');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar todos' }));
    expect(screen.getByText('4 mails de 2 conversaciones')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Seleccionar las 60 conversaciones' }));
    expect(await screen.findByText('6 mails de 4 conversaciones')).toBeInTheDocument();
    // Unticking one keeps knowing which of the rest, never listed, are ours: 1, 2, 3, 8 and 9, with 2 and 9 sent.
    fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar Factura' }));
    expect(screen.getByText('5 mails')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Mover$/ }));
    expect(await screen.findByText(/Los 2 que mandamos nosotros quedan en Enviados/)).toBeInTheDocument();
  });
});

describe('the reader', () => {
  const pliegues = () => [...screen.getByRole('article').querySelectorAll('[data-mail] button[aria-expanded]')];

  it('shows the conversation in order with the unread open, and fetches (so reads) only that one', async () => {
    abrir();
    fireEvent.click(await fila('Consulta de stock'));
    await screen.findByText('cuerpo 3');
    expect(pliegues().map((b) => b.getAttribute('aria-expanded'))).toEqual(['false', 'false', 'true']);
    expect(pedidos('/mail/mensajes/1')).toEqual([]);
    expect(screen.queryByText(/citado/)).not.toBeInTheDocument();
    await waitFor(() => expect(filas()[1]).toHaveAttribute('data-leido', 'true'));
    // Reply answers the chosen mail.
    fireEvent.click(pliegues()[0]);
    await screen.findByText('cuerpo 1');
    fireEvent.click(screen.getAllByRole('button', { name: 'Responder' })[0]);
    expect(screen.getByRole('form', { name: 'Redactar mail' })).toBeInTheDocument();
    expect(screen.getByLabelText('Asunto')).toHaveValue('Re: Consulta de stock');
  });

  it('opens the newest when all of it is read, and the chosen one from the tree', async () => {
    datos.arbol = ARBOL.map((m) => ({ ...m, leido: true }));
    datos.pagina.conversaciones = [SOLA, conv({ ids_no_leidos: [] })];
    abrir();
    await desplegar();
    fireEvent.click(await fila('extracto 2'));
    await screen.findByText('cuerpo 2');
    expect(pliegues().map((b) => b.getAttribute('aria-expanded'))).toEqual(['false', 'true', 'false']);
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar mail' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar los 3 mails de Consulta de stock' }));
    fireEvent.click(filas()[1]);
    await screen.findByText('cuerpo 3');
    expect(pliegues().map((b) => b.getAttribute('aria-expanded'))).toEqual(['false', 'false', 'true']);
  });

  it('a mail arriving live joins the open conversation folded and unread, and nothing else moves', async () => {
    abrir();
    fireEvent.click(await fila('Consulta de stock'));
    await screen.findByText('cuerpo 3');
    const nuevo = mail(4, { leido: false, de_nombre: 'Beto Prueba', extracto: 'recién llegado', nivel: 3 });
    datos.arbol = [...ARBOL.map((m) => ({ ...m, leido: true })), nuevo];
    datos.pagina = { total: 2, no_leidos: 1, conversaciones: [conv({ ids: [1, 2, 3, 4], cantidad: 4, ids_no_leidos: [4] }), SOLA] };
    act(() => sse.oyentes.forEach((oir) => oir({})));
    expect(await within(screen.getByRole('article')).findByText('recién llegado')).toBeInTheDocument();
    expect(pliegues().map((b) => b.getAttribute('aria-expanded'))).toEqual(['false', 'false', 'true', 'false']);
    expect(pedidos('/mail/mensajes/4')).toEqual([]);
    expect(pedidos('/mail/mensajes/3')).toHaveLength(1);
  });

  it('deleting one of its mails keeps the rest open; deleting all closes it', async () => {
    abrir();
    await desplegar();
    fireEvent.click(await fila('extracto 2'));
    await screen.findByText('cuerpo 2');
    api.post.mockResolvedValue({ data: { ok: [2], fallidos: [] } });
    fireEvent.click(screen.getByRole('checkbox', { name: /Seleccionar Ventas/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Borrar$/ }));
    datos.arbol = [ARBOL[0], ARBOL[2]];
    datos.pagina = { total: 2, no_leidos: 0, conversaciones: [SOLA, conv({ ids: [1, 3], cantidad: 2, ids_enviados: [] })] };
    fireEvent.click(screen.getByRole('button', { name: 'Borrar 1 mail' }));
    await waitFor(() => expect(screen.queryByText('cuerpo 2')).not.toBeInTheDocument());
    expect(screen.getByRole('article')).toHaveTextContent('2 mails');
    // And the rest of it, once the list knows the first one is gone.
    await within(lista()).findByTitle('2 mails');
    api.post.mockResolvedValue({ data: { ok: [1, 3], fallidos: [] } });
    datos.pagina = { total: 1, no_leidos: 0, conversaciones: [SOLA] };
    fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar Consulta de stock' }));
    fireEvent.click(screen.getByRole('checkbox', { name: /Seleccionar Ana Prueba/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Borrar$/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Borrar 2 mails' }));
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
  });

  it('a conversation that could not be loaded can be closed or tried again', async () => {
    const normal = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url.endsWith('/conversacion') ? Promise.reject(new Error('x')) : normal(url)));
    abrir();
    fireEvent.click(await fila('Consulta de stock'));
    expect(await screen.findByText('No se pudo abrir la conversación')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cerrar mail' })).toBeInTheDocument();
    api.get.mockImplementation(normal);
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText('cuerpo 3')).toBeInTheDocument();
  });

  it('a tree that could not be loaded is asked for again on reopening the row', async () => {
    const normal = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url.endsWith('/conversacion') ? Promise.reject(new Error('x')) : normal(url)));
    abrir();
    fireEvent.click(await screen.findByRole('button', { name: /^Abrir los 3 mails/ }));
    await screen.findByText('No se pudo abrir la conversación');
    api.get.mockImplementation(normal);
    fireEvent.click(screen.getByRole('button', { name: /^Cerrar los 3 mails/ }));
    await desplegar();
    expect(screen.queryByText('No se pudo abrir la conversación')).not.toBeInTheDocument();
  });

  it('a mail asked for by the address replaces the open conversation', async () => {
    render(
      <MemoryRouter initialEntries={['/mail']}>
        <Link to="/mail?mensaje=5">ir al 5</Link>
        <MailBandeja />
      </MemoryRouter>,
    );
    fireEvent.click(await fila('Consulta de stock'));
    await screen.findByText('cuerpo 3');
    fireEvent.click(screen.getByRole('link', { name: 'ir al 5' }));
    expect(await screen.findByText('cuerpo 5')).toBeInTheDocument();
  });

  it('opens in its conversation the mail given in the address', async () => {
    abrir('/mail?mensaje=1');
    await fila('Factura');
    expect(await screen.findByText('cuerpo 1')).toBeInTheDocument();
    expect(screen.getByRole('article')).toHaveTextContent('3 mails');
  });
});
