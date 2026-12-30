/**
 * Unread messages per Pricing user (owner 23/12): the badge on each chat, cleared for me alone when I have the chat on
 * screen (a hidden tab or a thread scrolled up is not seeing it), and "Marcar como no leído". Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import WhatsappBandeja from './WhatsappBandeja';
import { TAB_ID } from '../components/whatsappBandeja/live';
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
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));

const emit = (data) =>
  act(async () => sse.listeners.forEach((l) => l.current.channel === 'whatsapp:changed' && l.current.handler({ data })));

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

const LEIDO = '/whatsapp/chats/1/read';
const leidos = () => api.put.mock.calls.filter(([u]) => u === LEIDO).map(([, cuerpo]) => cuerpo.message_id);
function pestana(oculta) {
  Object.defineProperty(document, 'hidden', { value: oculta, configurable: true });
  act(() => document.dispatchEvent(new Event('visibilitychange')));
}

const llega = (m, chatId = 1) => {
  server.mensajes = [...server.mensajes.filter((x) => x.id !== m.id), m];
  return emit({ chats: [{ chat_id: chatId, message_ids: [m.id], new: true }] });
};

describe('WhatsappBandeja unread', () => {
  afterEach(() => pestana(false));

  it('shows the number on each chat, 99+ from a hundred, and a mark without a number', async () => {
    server.chats = [
      chat(1, 'Martín', { unread: 2 }),
      chat(2, 'Lucía', { unread: 100 }),
      chat(3, 'Pedro', { marked_unread: true }),
      chat(4, 'Sin nada', { unread: 0, marked_unread: false }),
    ];
    render(<WhatsappBandeja />, { wrapper: MemoryRouter });
    const fila = async (nombre) => within(await screen.findByRole('button', { name: new RegExp(nombre) }));
    expect((await fila('Martín')).getByLabelText('2 mensajes sin leer')).toHaveTextContent('2');
    expect((await fila('Lucía')).getByLabelText('Más de 99 mensajes sin leer')).toHaveTextContent('99+');
    expect((await fila('Pedro')).getByLabelText('Marcado como no leído')).toHaveTextContent('');
    expect((await fila('Sin nada')).queryByLabelText(/leer|leído/)).not.toBeInTheDocument();
  });

  it('opening the chat tells the newest message seen and clears the badge at once', async () => {
    server.chats[0].unread = 2;
    await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    expect(screen.queryByLabelText(/sin leer/)).not.toBeInTheDocument();
  });

  it('a message that arrives on screen is seen; in a hidden tab only when it is shown again', async () => {
    const { conv } = await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    await llega(mensaje(13, 'A la vista'));
    await within(conv).findByText('A la vista');
    await waitFor(() => expect(leidos()).toEqual([12, 13]));
    pestana(true);
    await llega(mensaje(14, 'Con la pestaña oculta'));
    await within(conv).findByText('Con la pestaña oculta', {}, { timeout: 3000 });
    expect(leidos()).toEqual([12, 13]);
    pestana(false);
    await waitFor(() => expect(leidos()).toEqual([12, 13, 14]));
  });

  it('scrolled up, what arrives below is not seen until the user goes to the end', async () => {
    const { user, conv, hilo } = await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    act(() => conAlto(hilo, 100));
    await llega(mensaje(13, 'Abajo'));
    await within(conv).findByText('Abajo');
    expect(leidos()).toEqual([12]);
    await user.click(await screen.findByRole('button', { name: '1 mensaje nuevo' }));
    await waitFor(() => expect(leidos()).toEqual([12, 13]));
  });

  it('our own messages and ticks tell nothing', async () => {
    const { conv } = await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    await llega(mensaje(13, 'Mandado desde el teléfono', { de_mi: true, ack: 1 }));
    await within(conv).findByText('Mandado desde el teléfono');
    expect(leidos()).toEqual([12]);
  });

  it('"Marcar como no leído" marks the chat and closes it, so it is not seen again by itself', async () => {
    const { user, conv } = await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    await user.click(within(conv).getByRole('button', { name: 'Marcar como no leído' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/unread', null, { params: { origin: TAB_ID } }));
    expect(await screen.findByText('Elegí un chat para ver la conversación')).toBeInTheDocument();
    const fila = screen.getByRole('button', { name: /Martín/ });
    expect(within(fila).getByLabelText('Marcado como no leído')).toBeInTheDocument();
    expect(leidos()).toEqual([12]);
    await user.click(fila);
    await waitFor(() => expect(leidos()).toEqual([12, 12]));
    expect(screen.queryByLabelText('Marcado como no leído')).not.toBeInTheDocument();
  });

  it('when it cannot be marked, it says so and the chat stays open', async () => {
    const { user, conv } = await abrir();
    api.put.mockRejectedValue({ response: { status: 500, data: { detail: 'No se pudo marcar' } } });
    await user.click(within(conv).getByRole('button', { name: 'Marcar como no leído' }));
    expect(await within(conv).findByRole('alert')).toHaveTextContent('No se pudo marcar');
    expect(within(conv).getByText('Tercero')).toBeInTheDocument();
  });

  it('a late answer to "Marcar como no leído" never closes the chat opened meanwhile', async () => {
    const { user, conv } = await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    let responder;
    api.put.mockImplementation((url) => (url.endsWith('/1/unread') ? new Promise((r) => (responder = r)) : Promise.resolve({ data: null })));
    await user.click(within(conv).getByRole('button', { name: 'Marcar como no leído' }));
    await waitFor(() => expect(responder).toBeDefined());
    await user.click(screen.getByRole('button', { name: /Lucía/ }));
    await act(async () => responder({ data: null }));
    expect(screen.queryByText('Elegí un chat para ver la conversación')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Lucía/ })).toHaveAttribute('aria-current', 'true');
  });

  it('the mark waits for a read on its way, and nothing is told as seen while it is being saved', async () => {
    const orden = [];
    const pendientes = [];
    api.put.mockImplementation((url) => {
      orden.push(url);
      return new Promise((r) => pendientes.push(r));
    });
    const { user, conv } = await abrir();
    await waitFor(() => expect(orden).toEqual([LEIDO]));
    await user.click(within(conv).getByRole('button', { name: 'Marcar como no leído' }));
    expect(orden).toEqual([LEIDO]);
    await act(async () => pendientes[0]({ data: null }));
    await waitFor(() => expect(orden).toEqual([LEIDO, '/whatsapp/chats/1/unread']));
    await llega(mensaje(13, 'Justo ahora'));
    await within(conv).findByText('Justo ahora');
    expect(orden).toEqual([LEIDO, '/whatsapp/chats/1/unread']);
    await act(async () => pendientes[1]({ data: null }));
    expect(await screen.findByLabelText('Marcado como no leído')).toBeInTheDocument();
  });

  it('the notice of its own read asks for nothing; the one of another tab asks for that row', async () => {
    await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    expect(api.put).toHaveBeenCalledWith(LEIDO, { message_id: 12 }, { params: { origin: TAB_ID } });
    const visto = (origin) => emit({ origin, chats: [{ chat_id: 2, message_ids: [], new: true }] });
    const filas = () => pedidos('/whatsapp/chats').filter((p) => p.chat_ids);
    await visto(TAB_ID);
    await new Promise((r) => setTimeout(r, 1500));
    expect(filas()).toEqual([]);
    await visto('otra');
    await waitFor(() => expect(filas().map((p) => p.chat_ids)).toEqual(['2']), { timeout: 3000 });
  });

  it('a list answer computed before the chat was seen does not bring its number back', async () => {
    const { user, conv } = await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    const normal = api.get.getMockImplementation();
    let soltar;
    api.get.mockImplementation(async (url, config) => {
      if (url !== '/whatsapp/chats' || !config.params.chat_ids) return normal(url, config);
      const { data } = await normal(url, config);
      const vieja = { data: { ...data, items: data.items.map((c) => ({ ...c, unread: 1 })) } };
      return new Promise((r) => (soltar = () => r(vieja)));
    });
    let leido;
    api.put.mockImplementation(() => new Promise((r) => (leido = r)));
    await llega(mensaje(13, 'A la vista'));
    await within(conv).findByText('A la vista');
    await waitFor(() => expect(soltar && leido).toBeTruthy(), { timeout: 3000 });
    await act(async () => leido({ data: null }));
    await act(async () => soltar());
    await user.click(screen.getByRole('button', { name: /Lucía/ }));
    expect(screen.queryByLabelText(/sin leer/)).not.toBeInTheDocument();
  });

  it('a message that arrives while the read of the previous one is being saved keeps its number', async () => {
    const { user, conv } = await abrir();
    await waitFor(() => expect(leidos()).toEqual([12]));
    let leido;
    api.put.mockImplementation(() => new Promise((r) => (leido = r)));
    await llega(mensaje(13, 'A la vista'));
    await within(conv).findByText('A la vista');
    await waitFor(() => expect(leido).toBeDefined());
    pestana(true);
    server.chats[0].unread = 1;
    await waitFor(() => expect(pedidos('/whatsapp/chats').filter((p) => p.chat_ids)).toHaveLength(1), { timeout: 3000 });
    await llega(mensaje(14, 'Con la pestaña oculta'));
    await within(conv).findByText('Con la pestaña oculta', {}, { timeout: 3000 });
    // The list has already answered with 1 when the read of 13 ends.
    await waitFor(() => expect(pedidos('/whatsapp/chats').filter((p) => p.chat_ids)).toHaveLength(2), { timeout: 3000 });
    await act(async () => leido({ data: null }));
    await user.click(screen.getByRole('button', { name: /Lucía/ }));
    expect(await screen.findByLabelText('1 mensaje sin leer', {}, { timeout: 3000 })).toBeInTheDocument();
  });
});
