/**
 * The open chat live (owner 23/12: "no se tiene que actualizar toda la pantalla sino entrar el mensaje como un chat"):
 * an event brings only its message, the bubbles already there keep their DOM nodes, the reply box keeps focus, text,
 * file and quote, the scroll follows only from the bottom, and the list moves only the affected row. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { useChatDrafts } from '../store/whatsappDraftsStore';

const sse = vi.hoisted(() => ({ listeners: new Set() }));
vi.mock('../hooks/useSSEChannel', async () => {
  const { useEffect, useRef } = await import('react');
  return {
    useSSEChannel: (channel, handler, options) => {
      const latest = useRef(null);
      useEffect(() => {
        latest.current = { channel, handler, onOpen: options?.onOpen };
      });
      useEffect(() => {
        sse.listeners.add(latest);
        return () => sse.listeners.delete(latest);
      }, []);
    },
  };
});
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(async () => ({ data: null })) } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));

const emit = (data) =>
  act(async () => sse.listeners.forEach((l) => l.current.channel === 'whatsapp:changed' && l.current.handler({ data })));
const falla = (status, message) => ({ response: { status, data: { detail: message } } });
const reopen = () => act(async () => sse.listeners.forEach((l) => l.current.onOpen?.()));

const chat = (chat_id, nombre, extra) => ({
  chat_id,
  telefono: `549115555014${chat_id}`,
  nombre,
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'pendiente',
  volvio_a_escribir: false,
  ultimo_mensaje: `2026-12-03T13:4${9 - chat_id}:00Z`,
  sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: 'Hola', tiene_media: false, eliminado: false },
  cust_id: null,
  cliente: null,
  vendedor: { sm_id: null, nombre: null, fuente: null },
  ...extra,
});
const mensaje = (id, texto, extra) => ({
  id,
  ts: `2026-12-03T13:${id}:00Z`,
  de_mi: false,
  tipo: 'chat',
  texto,
  ack: null,
  tiene_media: false,
  media_tipo: null,
  media_bytes: null,
  editado: false,
  eliminado: false,
  cita: null,
  delivered_at: null,
  read_at: null,
  ...extra,
});

let server;
const pedidos = (url) => api.get.mock.calls.filter(([u]) => u === url).map(([, c]) => c.params);
const MENSAJES = '/whatsapp/chats/1/mensajes';

beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between tests
  api.get.mockReset();
  api.post.mockReset();
  api.put.mockReset().mockResolvedValue({ data: null });
  sse.listeners.clear();
  server = {
    chats: [chat(1, 'Martín'), chat(2, 'Lucía'), chat(3, 'Pedro')],
    mensajes: [mensaje(10, 'Primero'), mensaje(11, 'Nuestro', { de_mi: true, ack: 1 }), mensaje(12, 'Tercero')],
  };
  api.get.mockImplementation(async (url, config) => {
    const p = config?.params ?? {};
    if (url === '/whatsapp/chats') {
      if (server.errorLista) throw server.errorLista;
      const pedidas = p.chat_ids?.split(',').map(Number);
      const filtrados = server.chats.filter((c) => !p.filtro || !server.filtra || server.filtra(c));
      const items = filtrados.sort((a, b) => b.ultimo_mensaje.localeCompare(a.ultimo_mensaje));
      return {
        data: {
          items: pedidas ? items.filter((c) => pedidas.includes(c.chat_id)) : items.slice(0, server.tope),
          total: items.length,
          conteos: { todos: 3, mios: null, sin_responder: server.sinResponder ?? 0, por_vincular: 3, internos: 0 },
          lineas: [{ phone_id: 1, linea: 'Ventas general' }],
        },
      };
    }
    if (url === MENSAJES) {
      if (server.error) throw server.error;
      const ids = p.message_ids?.split(',').map(Number) ?? [];
      const vivos = p.after_id != null || p.message_ids != null;
      const items = vivos ? server.mensajes.filter((m) => ids.includes(m.id) || m.id > (p.after_id ?? Infinity)) : [...server.mensajes];
      return { data: { items, hay_mas: false } };
    }
    if (url === '/whatsapp/chats/1') {
      return { data: { chat: server.chats[0], cliente: null, otros_chats: [], puede_responder: true } };
    }
    throw new Error(url);
  });
});

async function abrir() {
  const user = userEvent.setup();
  render(<WhatsappBandeja />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole('button', { name: /Martín/ }));
  const conv = await screen.findByRole('region', { name: 'Conversación' });
  await within(conv).findByText('Tercero');
  api.get.mockClear();
  return { user, conv, hilo: conv.querySelector('[aria-live="polite"]') };
}

/** jsdom has no layout: a thread 1000 px long in a 400 px window. */
function conAlto(hilo, scrollTop) {
  Object.defineProperty(hilo, 'scrollHeight', { value: 1000, configurable: true });
  Object.defineProperty(hilo, 'clientHeight', { value: 400, configurable: true });
  hilo.scrollTop = scrollTop;
  hilo.dispatchEvent(new Event('scroll', { bubbles: true }));
}

const llega = (m, chatId = 1) => {
  server.mensajes = [...server.mensajes.filter((x) => x.id !== m.id), m];
  return emit({ chats: [{ chat_id: chatId, message_ids: [m.id], new: true }] });
};

describe('WhatsappBandeja live', () => {
  it('puts only the new message in: same nodes, same reply box, nothing asked again', async () => {
    const { user, conv } = await abrir();
    const antes = [...conv.querySelectorAll('[data-mensaje]')];
    const caja = within(conv).getByRole('textbox', { name: 'Responder' });
    await user.upload(within(conv).getByLabelText('Adjuntar archivo'), new File(['x'], 'lista.pdf', { type: 'application/pdf' }));
    await user.click(within(antes[0]).getByRole('button', { name: 'Responder este mensaje' }));
    await user.type(caja, 'Estoy escribi');

    await llega(mensaje(13, 'Llegó solo'));
    expect(await within(conv).findByText('Llegó solo')).toBeInTheDocument();
    await user.keyboard('endo');

    const despues = [...conv.querySelectorAll('[data-mensaje]')];
    expect(despues).toHaveLength(4);
    antes.forEach((nodo, i) => expect(despues[i]).toBe(nodo));
    expect(within(conv).getByRole('textbox', { name: 'Responder' })).toBe(caja);
    expect(caja).toHaveFocus();
    expect(caja).toHaveValue('Estoy escribiendo');
    expect(within(conv).getByRole('group', { name: 'Archivo adjunto' })).toHaveTextContent('lista.pdf');
    expect(within(conv).getByRole('group', { name: 'Respondiendo a' })).toHaveTextContent('Primero');
    expect(pedidos(MENSAJES)).toEqual([{ message_ids: '13', limit: 200 }]);
    expect(pedidos('/whatsapp/chats/1')).toEqual([]);
  });

  it('a repeated event shows the message once', async () => {
    const { conv } = await abrir();
    await llega(mensaje(13, 'Una vez'));
    await within(conv).findByText('Una vez');
    await llega(mensaje(13, 'Una vez'));
    await waitFor(() => expect(pedidos(MENSAJES)).toHaveLength(2), { timeout: 3000 });
    expect(within(conv).getAllByText('Una vez')).toHaveLength(1);
  });

  it('raises the ticks with their time and leaves the list alone', async () => {
    const { user, conv } = await abrir();
    const burbuja = conv.querySelector('[data-mensaje="11"]');
    expect(within(burbuja).getByLabelText('Enviado')).toBeInTheDocument();
    server.mensajes[1] = { ...server.mensajes[1], ack: 3, read_at: '2026-12-03T17:32:00Z' };
    await emit({ chats: [{ chat_id: 1, message_ids: [11], new: false }] });
    const tilde = await within(burbuja).findByLabelText(/^Leído/);
    expect(tilde).toHaveAttribute('title', expect.stringMatching(/^Leído 0?3\/12 14:32$/));
    expect(conv.querySelector('[data-mensaje="11"]')).toBe(burbuja);
    expect(pedidos('/whatsapp/chats')).toEqual([]);

    await user.click(within(burbuja).getByRole('button', { name: 'Info. del mensaje' }));
    const dialogo = screen.getByText('Entregado').closest('dl');
    expect(dialogo).toHaveTextContent(/Enviado0?3\/12 10:11/);
    expect(dialogo).toHaveTextContent('EntregadoSí, sin hora registrada');
    expect(dialogo).toHaveTextContent(/Leído0?3\/12 14:32/);
  });

  it('offers the message times only on our own messages', async () => {
    const { conv } = await abrir();
    expect(within(conv).getAllByRole('button', { name: 'Info. del mensaje' })).toHaveLength(1);
  });

  it('follows the new message from the bottom', async () => {
    const { conv, hilo } = await abrir();
    conAlto(hilo, 600);
    await llega(mensaje(13, 'Abajo'));
    await within(conv).findByText('Abajo');
    expect(hilo.scrollTop).toBe(1000);
    expect(screen.queryByRole('button', { name: /mensajes? nuevos?/ })).not.toBeInTheDocument();
  });

  it('scrolled up it stays, counts what arrived, and the button goes to the end', async () => {
    const { user, conv, hilo } = await abrir();
    act(() => conAlto(hilo, 100));
    await llega(mensaje(13, 'Uno más'));
    expect(await screen.findByRole('button', { name: '1 mensaje nuevo' })).toBeInTheDocument();
    await llega(mensaje(14, 'Otro más'));
    const boton = await screen.findByRole('button', { name: '2 mensajes nuevos' }, { timeout: 3000 });
    expect(hilo.scrollTop).toBe(100);
    expect(within(conv).getByText('Otro más')).toBeInTheDocument();
    await user.click(boton);
    expect(hilo.scrollTop).toBe(1000);
    expect(screen.queryByRole('button', { name: /mensajes? nuevos?/ })).not.toBeInTheDocument();
  });

  it('after a reconnection brings what it missed, without repeating or reloading', async () => {
    const { conv } = await abrir();
    const antes = [...conv.querySelectorAll('[data-mensaje]')];
    server.mensajes.push(mensaje(13, 'Perdido uno'), mensaje(14, 'Perdido dos'));
    await reopen();
    await within(conv).findByText('Perdido dos');
    const despues = [...conv.querySelectorAll('[data-mensaje]')];
    expect(despues.map((n) => n.dataset.mensaje)).toEqual(['10', '11', '12', '13', '14']);
    antes.forEach((nodo, i) => expect(despues[i]).toBe(nodo));
    expect(pedidos(MENSAJES)).toEqual([{ after_id: 0, message_ids: '11', limit: 200 }]);
  });

  it('a chat the user may no longer read is closed', async () => {
    const { conv } = await abrir();
    server.error = { response: { status: 404, data: { detail: 'Chat no encontrado' } } };
    await emit({ chats: [{ chat_id: 1, message_ids: [13], new: true }] });
    expect(await screen.findByRole('alert')).toHaveTextContent('Chat no encontrado');
    expect(within(conv).queryByText('Tercero')).not.toBeInTheDocument();
  });

  it('a chat that left the filter goes from the list, and the open one keeps its header up to date', async () => {
    const { user, conv } = await abrir();
    server.chats = [chat(1, 'Martín', { sin_responder_desde: '2026-12-03T13:42:00Z' })];
    server.filtra = (c) => c.sin_responder_desde;
    await user.click(screen.getByRole('button', { name: /Sin responder/ }));
    const lista = screen.getByRole('region', { name: 'Chats' });
    await waitFor(() => expect(lista.querySelectorAll('li')).toHaveLength(1));
    await reopen();
    const listo = { name: /Listo \(no requiere respuesta\)/ };
    expect(await within(conv).findByRole('button', listo)).toBeInTheDocument();
    server.chats = [chat(1, 'Martín', { cierre: 'no_correspondia' })]; // answered from the phone and closed in Mi día
    await llega(mensaje(13, 'Ya te contesté', { de_mi: true, ack: 1 }));
    await waitFor(() => expect(lista.querySelectorAll('li')).toHaveLength(0), { timeout: 4000 });
    expect(await within(conv).findByRole('button', { name: 'Deshacer' })).toBeInTheDocument();
    expect(within(conv).queryByRole('button', listo)).not.toBeInTheDocument();
  });

  it('a chat the system marks while it is open says so, in its header and in the list', async () => {
    const { conv } = await abrir();
    server.chats[0] = { ...server.chats[0], cierre: 'no_correspondia', closed_by_system: true };
    await llega(mensaje(13, 'Gracias'));
    expect(await within(conv).findByText('Listo · lo marcó el sistema')).toBeInTheDocument();
    const lista = screen.getByRole('region', { name: 'Chats' });
    expect(within(lista).getByText('Listo · lo marcó el sistema')).toBeInTheDocument();
  });

  it('stops asking for the list once the user may no longer read it', async () => {
    await abrir();
    server.errorLista = falla(403, 'Sin permiso');
    await emit({ chats: [{ chat_id: 3, message_ids: [99], new: true }] });
    expect(await screen.findByText('Sin permiso')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Pedro/ })).not.toBeInTheDocument();
    await reopen();
    await new Promise((resolve) => setTimeout(resolve, 2500)); // past the first retry
    expect(pedidos('/whatsapp/chats')).toHaveLength(1);
  });

  it('a late 403 of the previous filter does not empty the list now shown', async () => {
    const { user } = await abrir();
    const lista = screen.getByRole('region', { name: 'Chats' });
    let rechazar;
    api.get.mockImplementationOnce(() => new Promise((_, reject) => (rechazar = reject)));
    await emit({ chats: [{ chat_id: 3, message_ids: [99], new: true }] });
    await waitFor(() => expect(rechazar).toBeDefined());
    await user.click(screen.getByRole('button', { name: /Sin responder/ }));
    await waitFor(() => expect(pedidos('/whatsapp/chats').some((p) => p.filtro)).toBe(true));
    await act(async () => rechazar(falla(403, 'Sin permiso')));
    expect(lista.querySelectorAll('li')).toHaveLength(3);
    expect(screen.queryByText('Sin permiso')).not.toBeInTheDocument();
  });

  it('an event during a full load of the list waits for it, so the older answer never undoes it', async () => {
    const { user } = await abrir();
    const lista = screen.getByRole('region', { name: 'Chats' });
    const normal = api.get.getMockImplementation();
    let soltar;
    api.get.mockImplementationOnce(async (url, config) => {
      const vieja = await normal(url, config); // the server had already computed it
      await new Promise((resolve) => (soltar = resolve));
      return vieja;
    });
    await user.click(screen.getByRole('button', { name: /Sin responder/ }));
    server.chats[2] = chat(3, 'Pedro', { ultimo: { ...server.chats[2].ultimo, texto: 'Recién llegado' } });
    await emit({ chats: [{ chat_id: 3, message_ids: [99], new: true }] });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(within(lista).queryByText('Recién llegado')).not.toBeInTheDocument();
    await act(async () => soltar());
    expect(await within(lista).findByText('Recién llegado')).toBeInTheDocument();
  });

  it('a change made in the open chat refreshes its row, also beyond the rows one page brings', async () => {
    server.chats = Array.from({ length: 120 }, (_, i) =>
      chat(i + 1, i === 0 ? 'Martín' : `Demo ${i}`, { ultimo_mensaje: new Date(Date.UTC(2026, 11, 3) - i * 60000).toISOString() }),
    );
    server.chats[0].ultimo_mensaje = '2026-11-01T00:00:00Z'; // the open chat is the last row
    api.put.mockImplementation(async () => {
      server.chats[0] = { ...server.chats[0], cierre: 'no_correspondia', nombre: 'Martín cerrado' };
      return { data: {} };
    });
    const { user, conv } = await abrir();
    server.tope = 100;
    await user.click(within(conv).getByRole('button', { name: /Listo \(no requiere respuesta\)/ }));
    const lista = screen.getByRole('region', { name: 'Chats' });
    expect(await within(lista).findByRole('button', { name: /Martín cerrado/ })).toBeInTheDocument();
  });

  it('a chat we answered last can be closed, and a new customer message reopens it, also with the filter on', async () => {
    server.filtra = (c) => c.sin_responder_desde;
    api.put.mockImplementation(async (url) => {
      if (url.endsWith('/cierre')) server.chats[0] = { ...server.chats[0], cierre: 'no_correspondia' };
      return { data: {} };
    });
    const { user, conv } = await abrir();
    const listo = { name: /Listo \(no requiere respuesta\)/ };
    await user.click(within(conv).getByRole('button', listo));
    expect(await within(conv).findByRole('button', { name: 'Deshacer' })).toBeInTheDocument();
    const [, body] = api.put.mock.calls.find(([url]) => url.endsWith('/cierre'));
    expect(body).toEqual({ tipo: 'no_correspondia', ultimo_visto: expect.any(Number) });
    await user.click(screen.getByRole('button', { name: /Sin responder/ }));
    const lista = screen.getByRole('region', { name: 'Chats' });
    await waitFor(() => expect(lista.querySelectorAll('li')).toHaveLength(0));
    server.chats[0] = { ...server.chats[0], cierre: null }; // under the hour: not "Sin responder" yet
    await llega(mensaje(13, 'Gracias'));
    expect(await within(conv).findByRole('button', listo, { timeout: 4000 })).toBeInTheDocument();
  });

  it('a reconnection also drops the last chat that no longer matches', async () => {
    await abrir();
    const lista = screen.getByRole('region', { name: 'Chats' });
    server.chats = server.chats.slice(0, 2);
    await reopen();
    await waitFor(() => expect(lista.querySelectorAll('li')).toHaveLength(2));
    expect(within(lista).queryByRole('button', { name: /Pedro/ })).not.toBeInTheDocument();
  });

  it('moves only the affected row of the list, with the counts', async () => {
    await abrir();
    const lista = screen.getByRole('region', { name: 'Chats' });
    const fila = (nombre) => within(lista).getByRole('button', { name: new RegExp(nombre) }).closest('li');
    const antes = { martin: fila('Martín'), lucia: fila('Lucía'), pedro: fila('Pedro') };
    server.chats[2] = chat(3, 'Pedro', { ultimo_mensaje: '2026-12-03T15:00:00Z', ultimo: { ...server.chats[2].ultimo, texto: '¿Hola?' } });
    server.sinResponder = 1;
    await emit({ chats: [{ chat_id: 3, message_ids: [99], new: true }] });
    await within(lista).findByText('¿Hola?');
    const orden = [...lista.querySelectorAll('li')];
    expect(orden).toEqual([antes.pedro, antes.martin, antes.lucia]);
    expect(within(lista).getByRole('button', { name: /Sin responder\s*1/ })).toBeInTheDocument();
    expect(pedidos('/whatsapp/chats')).toEqual([{ limit: 100, offset: 0, chat_ids: '3' }]);
    expect(pedidos(MENSAJES)).toEqual([]); // another chat: the open one asks nothing
  });
});
