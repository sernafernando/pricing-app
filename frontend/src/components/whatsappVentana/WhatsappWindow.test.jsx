/** WhatsApp's floating window: a chat over any page, with what is written kept per chat. Invented data. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import api from '../../services/api';
import { useAuthStore } from '../../store/authStore';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import { useChatDrafts } from '../../store/whatsappDraftsStore';
import { useWhatsappWindow } from '../../store/whatsappWindowStore';
import WhatsappBandeja from '../../pages/WhatsappBandeja';
import WhatsappNotice from '../topbarNotices/WhatsappNotice';
import WhatsappWindow from './WhatsappWindow';
import layoutSource from '../AppLayout.jsx?raw';

const sse = vi.hoisted(() => ({ listeners: new Set() }));
vi.mock('../../hooks/useSSEChannel', async () => {
  const { useEffect, useRef } = await import('react');
  return {
    useSSEChannel: (channel, handler, { enabled = true } = {}) => {
      const latest = useRef(handler);
      useEffect(() => {
        latest.current = handler;
      });
      useEffect(() => {
        if (!enabled) return undefined;
        const listener = (data) => latest.current({ data });
        sse.listeners.add(listener);
        return () => sse.listeners.delete(listener);
      }, [enabled]);
    },
  };
});
vi.mock('../../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../../store/authStore', async () => ({ useAuthStore: (await import('zustand')).create(() => ({ user: null })) }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => perms.granted.includes(p) }) }));

vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} }); // jsdom has none

const chat = (chat_id, nombre, extra) => ({
  chat_id, nombre, telefono: `549110000000${chat_id}`, phone_id: 1, linea: 'Ventas general', estado: 'pendiente', volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-03T13:42:00Z', sin_responder_desde: null, unread: 0, marked_unread: false, cust_id: null, cliente: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen stock?', tiene_media: false, eliminado: false },
  vendedor: { sm_id: null, nombre: null, fuente: null }, ...extra,
});
const message = (id, texto, extra) => ({
  id, texto, ts: '2026-12-03T13:42:00Z', de_mi: false, tipo: 'chat', ack: null, tiene_media: false, media_tipo: null, media_bytes: null,
  editado: false, eliminado: false, cita: null, ...extra,
});
let server;
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((ok, no) => { resolve = ok; reject = no; });
  return { promise, resolve, reject };
};
const reads = () => api.put.mock.calls.filter(([url]) => url.endsWith('/read'));

function Where() {
  const { pathname, search } = useLocation();
  return <output aria-label="where">{pathname + search}</output>;
}
const mount = (at = '/tienda') =>
  render(
    <MemoryRouter initialEntries={[at]}>
      <WhatsappNotice />
      <Link to="/tienda">Tienda</Link>
      <Link to="/pedidos">Pedidos</Link>
      <Link to="/whatsapp">Ir a WhatsApp</Link>
      <Where />
      <Routes>
        <Route path="/tienda" element={<p>Página de tienda</p>} />
        <Route path="/pedidos" element={<p>Página de pedidos</p>} />
        <Route path="/whatsapp" element={<WhatsappBandeja />} />
      </Routes>
      <WhatsappWindow />
    </MemoryRouter>,
  );
const win = () => screen.queryByRole('region', { name: 'Ventana de WhatsApp' });
const inWin = () => within(win());
const box = () => screen.findByRole('textbox', { name: 'Responder' });
const write = async (text) => fireEvent.change(await box(), { target: { value: text } });
const click = (name) => fireEvent.click(inWin().getByRole('button', { name }));
const show = (id) => act(() => useWhatsappWindow.getState().show(id));
const openWith = async (id) => {
  show(id);
  return box();
};

beforeEach(() => {
  vi.clearAllMocks();
  sse.listeners.clear();
  perms.granted = ['whatsapp.ver'];
  act(() => {
    useAuthStore.setState({ user: null, loggedOut: true });
    useAuthStore.setState({ user: { id: 7, nombre: 'Ana Vendedora' }, loggedOut: false });
    useMailComposeStore.setState(emptyCompose);
  });
  server = {
    chats: [chat(1, 'Martín', { unread: 2 }), chat(2, 'Lucía')],
    messages: { 1: [message(10, '¿Tienen stock?')], 2: [message(20, 'Hola')] },
    choice: { columns: null, preset_activo_id: null },
  };
  api.get.mockImplementation(async (url, { params = {} } = {}) => {
    if (url === '/whatsapp/unread-chats') return { data: { available: true, mine: 1, shared: 0, chats: [server.chats[0]] } };
    if (url === '/whatsapp/chats') {
      const ids = params.chat_ids?.split(',').map(Number);
      const items = server.chats.filter((c) => !ids || ids.includes(c.chat_id));
      return { data: { items, total: items.length, conteos: { todos: 2 }, lineas: [{ phone_id: 1, linea: 'Ventas general' }] } };
    }
    if (url === '/ml-publications/layouts/whatsapp_ventana') return { data: server.choice };
    const [, id, messages] = url.match(/^\/whatsapp\/chats\/(\d+)(\/mensajes)?$/) ?? [];
    if (messages) return { data: { items: server.messages[id], hay_mas: false } };
    if (id) return { data: { chat: server.chats.find((c) => c.chat_id === Number(id)), cliente: null, otros_chats: [], puede_responder: true, cliente_de_otro_vendedor: server.seller } };
    throw new Error(url);
  });
  api.put.mockImplementation(async (_, body) => ({ data: body }));
  api.post.mockImplementation(async () => ({ status: 200, data: message(30, 'ok', { de_mi: true }) }));
});

describe('opening a chat from the top bar', () => {
  const panel = async () => {
    fireEvent.click(await screen.findByRole('button', { name: /^WhatsApp sin leer/ }));
    return within(screen.getByRole('dialog', { name: 'WhatsApp sin leer' }));
  };

  it('opens the window over the page, without leaving it', async () => {
    mount();
    fireEvent.click((await panel()).getByRole('link', { name: /Martín/ }));
    expect(await screen.findByRole('region', { name: 'Ventana de WhatsApp' })).toBeInTheDocument();
    await box();
    expect(screen.getByLabelText('where')).toHaveTextContent(/^\/tienda$/);
    expect(screen.queryByRole('dialog', { name: 'WhatsApp sin leer' })).not.toBeInTheDocument();
  });

  it('"Buscar un chat" opens it on the list, and "Bandeja completa" goes to the inbox', async () => {
    mount();
    fireEvent.click((await panel()).getByRole('button', { name: 'Buscar un chat' }));
    await screen.findByRole('region', { name: 'Ventana de WhatsApp' });
    fireEvent.click(await inWin().findByRole('button', { name: /Lucía/ }));
    expect(await inWin().findByText('Hola')).toBeInTheDocument();
    fireEvent.click((await panel()).getByRole('link', { name: 'Bandeja completa' }));
    expect(screen.getByLabelText('where')).toHaveTextContent(/^\/whatsapp$/);
  });

  it('a click that asks for another tab is the link’s own', async () => {
    mount();
    const link = (await panel()).getByRole('link', { name: /Martín/ });
    fireEvent.click(link, { ctrlKey: true });
    expect(win()).toBeNull();
    expect(link).toHaveAttribute('href', '/whatsapp?chat=1');
  });

  it('in the inbox it opens the chat there', async () => {
    mount('/whatsapp');
    fireEvent.click((await panel()).getByRole('link', { name: /Martín/ }));
    expect(await screen.findByRole('textbox', { name: 'Responder' })).toBeInTheDocument();
    expect(win()).toBeNull();
    expect(useWhatsappWindow.getState().open).toBe(false);
  });

  it('unticked, the window goes away, the text is not lost and the icon leads to the inbox, as before', async () => {
    mount();
    await openWith(1);
    await write('Te paso el precio');
    const menu = await panel();
    const tick = menu.getByRole('checkbox', { name: 'Abrir los chats en ventana flotante' });
    expect(tick).toBeChecked();
    fireEvent.click(tick);
    expect(win()).toBeNull();
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/ml-publications/layouts/whatsapp_ventana', {
        columns: { visibility: { flotante: false }, order: [] },
        preset_activo_id: null,
      }),
    );
    expect(menu.queryByRole('button', { name: 'Buscar un chat' })).toBeNull();
    expect(menu.getByRole('link', { name: 'Ver todo' })).toBeInTheDocument();
    fireEvent.click(menu.getByRole('link', { name: /Martín/ }));
    expect(await box()).toHaveValue('Te paso el precio');
    expect(win()).toBeNull();
  });

  it('says so when the tick could not be saved, and goes back', async () => {
    mount();
    const menu = await panel();
    api.put.mockRejectedValue(new Error('red'));
    fireEvent.click(menu.getByRole('checkbox'));
    expect(await menu.findByRole('alert')).toHaveTextContent('No se pudo guardar');
    expect(menu.getByRole('checkbox')).toBeChecked();
  });
});

describe('the window', () => {
  it('lives in the layout of every page, inside the live stream', () => {
    expect(layoutSource).toMatch(/function AppLayoutInner[\s\S]*<WhatsappWindow \/>/);
  });

  it('stays open, with the text, while going to another page', async () => {
    mount();
    await openWith(1);
    await write('Te paso el precio');
    fireEvent.click(screen.getByText('Pedidos'));
    expect(screen.getByText('Página de pedidos')).toBeInTheDocument();
    expect(await box()).toHaveValue('Te paso el precio');
  });

  it('is not there without the permission, nor in the inbox', async () => {
    perms.granted = [];
    const view = mount();
    show(1);
    expect(win()).toBeNull();
    view.unmount();
    perms.granted = ['whatsapp.ver'];
    mount();
    await openWith(1);
    fireEvent.click(screen.getByText('Ir a WhatsApp'));
    expect(win()).toBeNull();
  });

  it('the full inbox opens the same chat with what was written, and closes the window', async () => {
    mount();
    await openWith(1);
    await write('Te paso el precio');
    click('Abrir en la bandeja completa');
    expect(win()).toBeNull();
    expect(await box()).toHaveValue('Te paso el precio');
    fireEvent.click(screen.getByText('Tienda'));
    expect(win()).toBeNull();
  });

  it('minimized, nothing is told as read; the bar has the name and the new messages', async () => {
    mount();
    await openWith(1);
    await waitFor(() => expect(reads()).toHaveLength(1));
    click('Minimizar');
    expect(inWin().getByText('Martín', { selector: '[data-title]' })).toBeInTheDocument();
    expect(inWin().queryByLabelText(/sin leer$/)).toBeNull();

    server.messages[1] = [...server.messages[1], message(11, '¿Hola?')];
    server.chats[0] = { ...server.chats[0], unread: 1, ultimo_mensaje: '2026-12-03T13:50:00Z' };
    await act(async () => sse.listeners.forEach((l) => l({ chats: [{ chat_id: 1, message_ids: [11], new: true }] })));
    expect(await inWin().findByLabelText('1 mensaje sin leer', {}, { timeout: 4000 })).toHaveTextContent('1');
    expect(reads()).toHaveLength(1);

    click('Restaurar');
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1][1]).toEqual({ message_id: 11 });
    click('Minimizar');
    await waitFor(() => expect(inWin().queryByLabelText(/sin leer$/)).toBeNull());
  });

  it('marked unread, the chat goes back to the list; if the user is elsewhere by then, they stay there', async () => {
    mount();
    await openWith(1);
    click('Marcar como no leído');
    expect(await inWin().findByRole('button', { name: /Lucía/ })).toBeInTheDocument();
    expect(useWhatsappWindow.getState().chatId).toBeNull();

    for (const [leave, stays] of [
      [() => show(2), { open: true, chatId: 2, minimized: false }],
      [() => click('Minimizar'), { open: true, chatId: null, minimized: true }],
      [() => click('Cerrar'), { open: false, chatId: null, minimized: false }],
    ]) {
      const slow = deferred();
      await openWith(1);
      api.put.mockImplementation((url, body) => (url.endsWith('/unread') ? slow.promise : Promise.resolve({ data: body })));
      click('Marcar como no leído');
      await waitFor(() => expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/unread', null, expect.anything()));
      leave();
      await act(async () => slow.resolve({ data: null }));
      expect(useWhatsappWindow.getState()).toMatchObject(stays);
      api.put.mockClear();
    }
  });

  it('closing the session, or another user, leaves nothing of the chat', async () => {
    mount();
    await openWith(1);
    await write('Te paso el precio');
    act(() => useAuthStore.setState({ user: null })); // it expired: the same user finds it as it was
    act(() => useAuthStore.setState({ user: { id: 7 } }));
    expect(await box()).toHaveValue('Te paso el precio');
    act(() => useAuthStore.setState({ user: null }));
    act(() => useAuthStore.setState({ user: { id: 8 } }));
    expect(win()).toBeNull();
    expect(await openWith(1)).toHaveValue('');
    await write('Otro texto');
    act(() => useAuthStore.setState({ user: null, loggedOut: true }));
    act(() => useAuthStore.setState({ user: { id: 8 }, loggedOut: false }));
    expect(useChatDrafts.getState().chats).toEqual({});
    expect(useWhatsappWindow.getState().open).toBe(false);
  });
});

describe('what is written in each chat', () => {
  const warns = () => {
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };

  it('stays in its chat, the file and the quote too, and reloading asks first', async () => {
    mount();
    await openWith(1);
    expect(warns()).toBe(false);
    await write('Para Martín');
    fireEvent.change(inWin().getByLabelText('Adjuntar archivo'), { target: { files: [new File(['x'], 'lista.pdf')] } });
    click('Responder este mensaje');
    click('Volver a los chats');
    fireEvent.click(await inWin().findByRole('button', { name: /Lucía/ }));
    expect(await box()).toHaveValue('');
    expect(inWin().queryByText('lista.pdf')).toBeNull();
    await write('Para Lucía');
    show(1);
    await waitFor(async () => expect(await box()).toHaveValue('Para Martín'));
    expect(inWin().getByText('lista.pdf')).toBeInTheDocument();
    expect(inWin().getByRole('group', { name: 'Respondiendo a' })).toHaveTextContent('¿Tienen stock?');
    expect(warns()).toBe(true);
  });

  it("a variable's value being changed stays in its chat, and never goes to another", async () => {
    const others = api.get.getMockImplementation();
    api.get.mockImplementation(async (url, options) => {
      if (url === '/text-variables') return { data: { my_name: null, variables: [] } };
      if (url.endsWith('/text-values')) return { data: { nombre: null, variables: {} } };
      return others(url, options);
    });
    mount();
    await openWith(1);
    await write('Hola {nombre}');
    await waitFor(async () => expect(await box()).toHaveValue('Hola Martín'));
    fireEvent.change(inWin().getByRole('textbox', { name: 'Nombre' }), { target: { value: 'Tincho' } }); // not left yet: not saved
    expect(await box()).toHaveValue('Hola Tincho');
    show(2);
    await waitFor(async () => expect(await box()).toHaveValue(''));
    await write('Hola {nombre}');
    await waitFor(async () => expect(await box()).toHaveValue('Hola Lucía'));
    show(1);
    await waitFor(async () => expect(await box()).toHaveValue('Hola Tincho'));
    await write('Hola Tincho, {nombre}');
    expect(await box()).toHaveValue('Hola Tincho, Tincho');
  });

  it('a send that ends in another chat clears only its own, and can not be sent twice meanwhile', async () => {
    const slow = deferred();
    api.post.mockReturnValueOnce(slow.promise);
    mount();
    await openWith(1);
    await write('Para Martín');
    click('Enviar');
    show(2);
    await waitFor(async () => expect(await box()).toHaveValue(''));
    await write('Para Lucía');
    show(1);
    await waitFor(async () => expect(await box()).toHaveValue('Para Martín'));
    expect(await box()).toHaveAttribute('readonly');
    expect(inWin().getByRole('button', { name: 'Enviar' })).toBeDisabled();
    show(2);
    await act(async () => slow.resolve({ status: 200, data: message(30, 'Para Martín', { de_mi: true }) }));
    expect(await box()).toHaveValue('Para Lucía');
    show(1);
    await waitFor(async () => expect(await box()).toHaveValue(''));
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('one that failed in another chat keeps its text, and "Reintentar" is the same attempt', async () => {
    const slow = deferred();
    api.post.mockReturnValueOnce(slow.promise);
    mount();
    await openWith(1);
    await write('Para Martín');
    click('Enviar');
    show(2);
    await act(async () => slow.reject(new Error('red')));
    show(1);
    fireEvent.click(await inWin().findByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
    expect(api.post.mock.calls[1][1].client_id).toBe(api.post.mock.calls[0][1].client_id);
  });

  it("another seller's customer, known after leaving the chat: it is asked on coming back", async () => {
    const slow = deferred();
    api.post.mockReturnValueOnce(slow.promise);
    mount();
    await openWith(1);
    await write('Para Martín');
    click('Enviar');
    show(2);
    const data = { codigo: 'cliente_de_otro_vendedor', vendedor: 'Carla Demo' };
    await act(async () => slow.reject(Object.assign(new Error('409'), { response: { status: 409, data } })));
    expect(screen.queryByText(/Este cliente es de/)).toBeNull();
    show(1);
    expect(await screen.findByText(/Este cliente es de/)).toHaveTextContent('Carla Demo');
    fireEvent.click(screen.getByRole('button', { name: 'Escribir igual' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
    expect(api.post.mock.calls[1][1]).toMatchObject({ texto: 'Para Martín', confirmar_cliente_ajeno: true });
  });

  it('"Escribir igual" is for as long as the chat is open, not for later', async () => {
    server.seller = 'Carla Demo';
    mount();
    await openWith(1);
    await write('Uno');
    click('Enviar');
    fireEvent.click(await screen.findByRole('button', { name: 'Escribir igual' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    show(2);
    await waitFor(async () => expect(await box()).toHaveValue(''));
    show(1);
    await inWin().findByText('¿Tienen stock?');
    await write('Dos');
    click('Enviar');
    expect(await screen.findByRole('button', { name: 'Escribir igual' })).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('a send of the user before says nothing to the next one', async () => {
    const slow = deferred();
    api.post.mockReturnValueOnce(slow.promise);
    mount();
    await openWith(1);
    await write('Para Martín');
    click('Enviar');
    act(() => useAuthStore.setState({ user: null, loggedOut: true }));
    act(() => useAuthStore.setState({ user: { id: 8 }, loggedOut: false }));
    await act(async () => slow.reject(new Error('red')));
    expect(useChatDrafts.getState().chats).toEqual({});
  });
});
