/**
 * The unread mail count outside the Mail page: many components, one request and one channel, the same number in all.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import api from '../services/api';
import { useMailUnread } from './useMailUnread';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));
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
const emitir = () => act(() => canal.oyentes.forEach((cb) => cb({ channel: 'mail:nuevo', data: { hint: 'reload' } })));
const pausa = () => act(() => new Promise((r) => setTimeout(r, 200)));

const carpeta = (buzon_id, nombre, no_leidos) => ({ buzon_id, nombre, no_leidos, papelera: false });
let tree;
beforeEach(() => {
  tree = [carpeta(1, 'INBOX', 2), carpeta(1, 'INBOX.Spam', 9), carpeta(2, 'INBOX', 3)];
  api.get.mockReset();
  api.get.mockImplementation(async () => ({ data: tree }));
});

function Numero({ id, buzon, enabled }) {
  const { recibidos } = useMailUnread({ enabled });
  return <span data-testid={id}>{recibidos(buzon) ?? 'sin dato'}</span>;
}
const dice = (id, n) => expect(screen.getByTestId(id)).toHaveTextContent(String(n));

describe('useMailUnread', () => {
  it('shares one request between components, first and on every live event', async () => {
    render([<Numero key="a" id="a" />, <Numero key="b" id="b" />, <Numero key="c" id="c" buzon={2} />]);
    await waitFor(() => dice('a', 5)); // the INBOXes only
    dice('b', 5);
    dice('c', 3);
    expect(api.get).toHaveBeenCalledTimes(1);
    tree = [carpeta(1, 'INBOX', 0), carpeta(2, 'INBOX', 1)];
    emitir();
    emitir();
    await waitFor(() => dice('a', 1));
    dice('b', 1);
    await pausa();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('a long run of events does not hold the count back', async () => {
    render(<Numero id="a" />);
    await waitFor(() => dice('a', 5));
    tree = [carpeta(1, 'INBOX', 1)];
    for (let i = 0; i < 12; i += 1) {
      emitir();
      await act(() => new Promise((r) => setTimeout(r, 15)));
    }
    dice('a', 1);
  });

  it('a slow answer still counts while newer ones are on their way, and never replaces a newer one', async () => {
    render(<Numero id="a" />);
    await waitFor(() => dice('a', 5));
    const responder = [];
    api.get.mockImplementation(() => new Promise((r) => responder.push((n) => r({ data: [carpeta(1, 'INBOX', n)] }))));
    for (let i = 1; i <= 3; i += 1) {
      emitir();
      await waitFor(() => expect(responder).toHaveLength(i));
    }
    await act(async () => responder[0](4));
    dice('a', 4);
    await act(async () => responder[2](2));
    dice('a', 2);
    await act(async () => responder[1](3));
    dice('a', 2);
  });

  it('catches up once for all when the live channel reopens', async () => {
    render([<Numero key="a" id="a" />, <Numero key="b" id="b" />]);
    await waitFor(() => dice('a', 5));
    tree = [carpeta(1, 'INBOX', 1)];
    act(() => canal.alAbrir.forEach((cb) => cb()));
    await waitFor(() => dice('b', 1));
    await pausa();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('catches up once for all when the tab comes back', async () => {
    render([<Numero key="a" id="a" />, <Numero key="b" id="b" />]);
    await waitFor(() => dice('a', 5));
    tree = [];
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    await waitFor(() => dice('b', 0));
    await pausa();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('asks nothing while it is off', async () => {
    render(<Numero id="a" enabled={false} />);
    emitir();
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    await pausa();
    dice('a', 'sin dato');
    expect(api.get).not.toHaveBeenCalled();
  });

  it('forgets the counts when nobody uses it, also those still on their way', async () => {
    const primero = render(<Numero id="a" />);
    await waitFor(() => dice('a', 5));
    let responder;
    api.get.mockImplementation(() => new Promise((r) => (responder = r)));
    emitir();
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    primero.unmount(); // logged out
    await act(async () => responder({ data: tree }));
    render(<Numero id="b" />); // another user, no answer yet
    dice('b', 'sin dato');
  });

  it('keeps the counts while another component still uses it', async () => {
    render(<Numero id="barra" />);
    const pantalla = render(<Numero id="mail" />);
    await waitFor(() => dice('barra', 5));
    pantalla.unmount();
    dice('barra', 5);
  });
});
