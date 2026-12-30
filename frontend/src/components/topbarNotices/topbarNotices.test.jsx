/** The top bar's Mail and WhatsApp icons (owner 23/12): count, panel, live changes and who sees them. Invented data. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import api from '../../services/api';
import { useMailUnreadStore } from '../../store/mailUnreadStore';
import MailNotice from './MailNotice';
import WhatsappNotice from './WhatsappNotice';
import { useWhatsappWindow } from '../../store/whatsappWindowStore';
import { useWhatsappWindowChoice } from '../../store/whatsappWindowChoiceStore';
import styles from './TopbarNotice.module.css';

const sse = vi.hoisted(() => ({ listeners: new Set() }));
vi.mock('../../hooks/useSSEChannel', async () => {
  const { useEffect, useRef } = await import('react');
  return {
    useSSEChannel: (channel, handler, { enabled = true, onOpen } = {}) => {
      const latest = useRef({});
      useEffect(() => {
        latest.current = { channel, handler, onOpen };
      });
      useEffect(() => {
        if (!enabled) return undefined;
        sse.listeners.add(latest);
        return () => sse.listeners.delete(latest);
      }, [enabled]);
    },
  };
});
vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => perms.granted.includes(codigo) }),
}));

const emit = (canal, data) =>
  act(async () => sse.listeners.forEach((l) => l.current.channel === canal && l.current.handler({ data })));
const reopen = () => act(async () => sse.listeners.forEach((l) => l.current.onOpen()));

const mail = (id, extra) => ({ id, de: 'ana@example.com', de_nombre: 'Ana Prueba', asunto: `Pedido ${id}`, fecha: `2026-12-03T13:${id}:00Z`, ...extra });
const chat = (chat_id, extra) => ({
  chat_id,
  telefono: '5491100000142',
  nombre: 'Martín',
  cliente: null,
  ultimo_mensaje: `2026-12-03T13:${10 + chat_id}:00Z`,
  ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen stock?', tiene_media: false, eliminado: false },
  ...extra,
});

let server;
const asked = (url) => api.get.mock.calls.filter(([u]) => u === url).length;
beforeEach(() => {
  sse.listeners.clear();
  perms.granted = ['mail.ver', 'whatsapp.ver'];
  useWhatsappWindow.getState().close();
  useWhatsappWindowChoice.setState({ floating: true });
  server = {
    folders: [
      { buzon_id: 1, nombre: 'INBOX', no_leidos: 2 },
      { buzon_id: 1, nombre: 'Spam', no_leidos: 9 },
    ],
    mail: { mensajes: [mail(12), mail(11, { asunto: null, de_nombre: null })] },
    chats: { available: true, mine: 1, shared: 0, chats: [chat(1)] },
  };
  api.get.mockReset().mockImplementation(async (url) => {
    if (server.error) throw server.error;
    if (url === '/mail/carpetas') return { data: server.folders };
    if (url === '/mail/mensajes') return { data: server.mail };
    if (url === '/whatsapp/unread-chats') return { data: server.chats };
    throw new Error(url);
  });
});

function Where() {
  const { pathname, search } = useLocation();
  return <output aria-label="where">{pathname + search}</output>;
}
const mount = (node) =>
  render(
    <MemoryRouter>
      {node}
      <Where />
      <button type="button">Afuera</button>
    </MemoryRouter>,
  );

describe('top bar inbox icons', () => {
  it('mail: the count of my unread INBOX and the newest ones, each opening its mail', async () => {
    const user = userEvent.setup();
    mount(<MailNotice />);
    const button = await screen.findByRole('button', { name: '2 mails sin leer' });
    expect(button).toHaveTextContent('2');
    expect(api.get).toHaveBeenCalledWith('/mail/mensajes', { params: { carpeta: 'recibidos', no_leidos: true, limit: 8 } });
    await user.click(button);
    const panel = screen.getByRole('dialog', { name: 'Mail sin leer' });
    expect(within(panel).getByText('Ana Prueba')).toBeInTheDocument();
    expect(within(panel).getByText('ana@example.com')).toBeInTheDocument();
    expect(within(panel).getByText('(sin asunto)')).toBeInTheDocument();
    await user.click(within(panel).getByRole('link', { name: /Pedido 12/ }));
    expect(screen.getByLabelText('where')).toHaveTextContent('/mail?mensaje=12');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('WhatsApp: each chat opens in the floating window, without leaving the page', async () => {
    const user = userEvent.setup();
    mount(<WhatsappNotice />);
    await user.click(await screen.findByRole('button', { name: 'WhatsApp sin leer: 1 tuyo' }));
    await user.click(screen.getByRole('link', { name: /Martín/ }));
    expect(useWhatsappWindow.getState()).toMatchObject({ open: true, chatId: 1 });
    expect(screen.getByLabelText('where')).toHaveTextContent(/^\/$/);
  });

  it('WhatsApp without the window: the chats with something unread, green only then, each opening its chat', async () => {
    const user = userEvent.setup();
    useWhatsappWindowChoice.setState({ floating: false });
    server.chats.chats[0].ultimo = { de_mi: true, tipo: 'chat', texto: 'Dale', tiene_media: false, eliminado: false };
    mount(<WhatsappNotice />);
    const button = await screen.findByRole('button', { name: 'WhatsApp sin leer: 1 tuyo' });
    expect(button).toHaveClass(styles.whatsapp);
    await user.click(button);
    expect(screen.getByText('Vos: Dale')).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: /Martín/ }));
    expect(screen.getByLabelText('where')).toHaveTextContent('/whatsapp?chat=1');
    server.chats = { available: true, mine: 0, shared: 0, chats: [] };
    await emit('whatsapp:changed', { chats: [{ chat_id: 1, message_ids: [], new: true }] });
    const idle = await screen.findByRole('button', { name: 'WhatsApp' }, { timeout: 3000 });
    expect(idle).not.toHaveClass(styles.whatsapp);
    expect(idle).toHaveTextContent('');
    await user.click(idle);
    expect(screen.getByText('No tenés chats sin leer.')).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Ver todo' }));
    expect(screen.getByLabelText('where')).toHaveTextContent(/^\/whatsapp$/);
  });

  it('WhatsApp: mine and the shared lines apart, in another color and in words, and one at 0 is hidden', async () => {
    server.chats = { available: true, mine: 3, shared: 120, chats: [chat(1)] };
    mount(<WhatsappNotice />);
    const button = await screen.findByRole('button', { name: 'WhatsApp sin leer: 3 tuyos · 120 de líneas compartidas' });
    expect(button).toHaveAttribute('title', 'WhatsApp sin leer: 3 tuyos · 120 de líneas compartidas');
    expect(within(button).getByText('3')).not.toHaveClass(styles.shared);
    expect(within(button).getByText('99+')).toHaveClass(styles.shared);
    server.chats = { available: true, mine: 0, shared: 1, chats: [chat(1)] }; // reassigned to another seller
    await emit('whatsapp:changed', { chats: [{ chat_id: 1, message_ids: [], new: true }] });
    await screen.findByRole('button', { name: 'WhatsApp sin leer: 1 de líneas compartidas' }, { timeout: 3000 });
    expect(button).toHaveClass(styles.whatsapp);
    expect(button.querySelectorAll(`.${styles.badge}`)).toHaveLength(1);
  });

  it('WhatsApp: a colleague answering a chat I have unread is no arrival', async () => {
    const { container } = mount(<WhatsappNotice />);
    await screen.findByRole('button', { name: 'WhatsApp sin leer: 1 tuyo' });
    const answered = { de_mi: true, tipo: 'chat', texto: 'Sí', tiene_media: false, eliminado: false };
    server.chats = { available: true, mine: 2, shared: 0, chats: [chat(5, { ultimo: answered }), chat(1)] };
    await emit('whatsapp:changed', { chats: [{ chat_id: 5, message_ids: [9], new: true }] });
    await screen.findByRole('button', { name: 'WhatsApp sin leer: 2 tuyos' }, { timeout: 3000 });
    expect(container.querySelector(`.${styles.arrived}`)).toBeNull();
  });

  it('shows 99+ at most and reads the real number out', async () => {
    server.folders[0].no_leidos = 130;
    mount(<MailNotice />);
    expect(await screen.findByRole('button', { name: '130 mails sin leer' })).toHaveTextContent('99+');
  });

  it('follows the live events and moves only when something newer arrives', async () => {
    const { container } = mount(<MailNotice />);
    await screen.findByRole('button', { name: '2 mails sin leer' });
    expect(container.querySelector(`.${styles.arrived}`)).toBeNull();
    server.folders = [{ buzon_id: 1, nombre: 'INBOX', no_leidos: 1 }];
    server.mail = { mensajes: [mail(11)] }; // the newest was read elsewhere
    await emit('mail:nuevo', { hint: 'leido', ids: [12] });
    await screen.findByRole('button', { name: '1 mail sin leer' }, { timeout: 3000 });
    expect(container.querySelector(`.${styles.arrived}`)).toBeNull();
    server.folders = [{ buzon_id: 1, nombre: 'INBOX', no_leidos: 2 }];
    server.mail = { mensajes: [mail(13), mail(11)] };
    await emit('mail:nuevo', { hint: 'reload' });
    await screen.findByRole('button', { name: '2 mails sin leer' }, { timeout: 3000 });
    await waitFor(() => expect(container.querySelector(`.${styles.arrived}`)).not.toBeNull(), { timeout: 3000 });
  });

  it('a WhatsApp tick asks for nothing, and a reconnection asks for what was missed', async () => {
    mount(<WhatsappNotice />);
    await screen.findByRole('button', { name: 'WhatsApp sin leer: 1 tuyo' });
    const before = asked('/whatsapp/unread-chats');
    await emit('whatsapp:changed', { chats: [{ chat_id: 1, message_ids: [5], new: false }] });
    await new Promise((r) => setTimeout(r, 2200));
    expect(asked('/whatsapp/unread-chats')).toBe(before);
    server.chats.mine = 4;
    await reopen();
    expect(await screen.findByRole('button', { name: 'WhatsApp sin leer: 4 tuyos' })).toBeInTheDocument();
  });

  it('is not there without the permission, a mailbox or a line, and asks nothing without the permission', async () => {
    server.folders = [];
    server.chats = { available: false, mine: 0, shared: 0, chats: [] };
    const both = (
      <>
        <MailNotice />
        <WhatsappNotice />
      </>
    );
    const { unmount } = mount(both);
    await waitFor(() => expect(asked('/mail/carpetas') && asked('/whatsapp/unread-chats')).toBeTruthy());
    expect(screen.getAllByRole('button')).toHaveLength(1);
    expect(asked('/mail/mensajes')).toBe(0);
    unmount();
    api.get.mockClear();
    perms.granted = [];
    mount(both);
    expect(screen.getAllByRole('button')).toHaveLength(1);
    expect(api.get).not.toHaveBeenCalled();
  });

  it('keeps the last number when an answer fails', async () => {
    mount(<MailNotice />);
    await screen.findByRole('button', { name: '2 mails sin leer' });
    server.error = { response: { status: 502 } };
    const before = asked('/mail/carpetas');
    await reopen();
    await waitFor(() => expect(asked('/mail/carpetas')).toBeGreaterThan(before));
    await act(async () => {});
    expect(screen.getByRole('button', { name: '2 mails sin leer' })).toBeInTheDocument();
  });

  it('says it is loading when the count is there and the list is not yet', async () => {
    const user = userEvent.setup();
    let answer;
    api.get.mockImplementation((url) =>
      url === '/mail/carpetas' ? Promise.resolve({ data: server.folders }) : new Promise((resolve) => (answer = resolve)),
    );
    mount(<MailNotice />);
    await user.click(await screen.findByRole('button', { name: '2 mails sin leer' }));
    expect(screen.getByText('Cargando los últimos…')).toBeInTheDocument();
    await waitFor(() => expect(answer).toBeDefined());
    await act(async () => answer({ data: server.mail }));
    expect(screen.queryByText('Cargando los últimos…')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Pedido 12/ })).toBeInTheDocument();
  });

  it('follows the circles of CRM → Mail at once, before the server answers', async () => {
    mount(<MailNotice />);
    await screen.findByRole('button', { name: '2 mails sin leer' });
    const row = { buzon_id: 1, carpeta: 'INBOX', entrante: true, leido: false };
    let finish;
    act(() => {
      finish = useMailUnreadStore.getState().anticipar([row], { leido: true });
    });
    expect(screen.getByRole('button', { name: '1 mail sin leer' })).toBeInTheDocument();
    act(() => finish(true));
  });

  it('closes with Escape (back to the icon), with a click outside and when the focus leaves', async () => {
    const user = userEvent.setup();
    mount(<MailNotice />);
    const button = await screen.findByRole('button', { name: '2 mails sin leer' });
    button.focus();
    await user.keyboard('{Enter}');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.tab();
    expect(screen.getByRole('link', { name: /Pedido 12/ })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    await user.click(button);
    await user.click(screen.getByRole('button', { name: 'Afuera' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(button);
    for (let i = 0; i < 4; i += 1) await user.tab();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
