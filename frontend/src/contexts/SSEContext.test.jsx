/** The shared live stream comes back by itself (deploy, sleep, wifi) and says so, so screens ask for what they missed. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render } from '@testing-library/react';
import { fetchEventSource } from '@microsoft/fetch-event-source';
import { SSEProvider } from './SSEContext';
import { useSSEChannel } from '../hooks/useSSEChannel';

vi.mock('@microsoft/fetch-event-source', () => ({ fetchEventSource: vi.fn() }));

const onOpen = vi.fn();
const onEvent = vi.fn();
function Pantalla() {
  useSSEChannel('whatsapp:changed', onEvent, { onOpen });
  return null;
}
const pass = (ms) => act(() => vi.advanceTimersByTimeAsync(ms));
const last = () => fetchEventSource.mock.calls.at(-1)[1];
const abre = () => act(() => last().onopen({ ok: true, status: 200 }));

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, 'random').mockReturnValue(0);
  fetchEventSource.mockReset().mockReturnValue(new Promise(() => {}));
  onOpen.mockReset();
  onEvent.mockReset();
  localStorage.setItem('token', 'x');
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe('SSEProvider', () => {
  it('tells the screen each time the stream opens', async () => {
    render(<SSEProvider><Pantalla /></SSEProvider>);
    await pass(60);
    await abre();
    expect(onOpen).toHaveBeenCalledTimes(1);
    act(() => last().onclose()); // the server restarts
    await pass(1100);
    expect(fetchEventSource).toHaveBeenCalledTimes(2);
    await abre();
    expect(onOpen).toHaveBeenCalledTimes(2);
  });

  it('keeps trying after three failures in a row', async () => {
    render(<SSEProvider><Pantalla /></SSEProvider>);
    await pass(60);
    for (let i = 0; i < 3; i += 1) {
      expect(() => last().onerror(new Error('502'))).toThrow();
      await pass(5000);
    }
    const intentos = fetchEventSource.mock.calls.length;
    await pass(15000);
    expect(fetchEventSource.mock.calls.length).toBe(intentos + 1);
    await abre();
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it('while it cannot connect, screens are told to ask once a minute', async () => {
    fetchEventSource.mockImplementation((_url, opciones) => {
      try {
        opciones.onerror(new Error('503'));
      } catch {
        // what the library does: it gives up
      }
      return Promise.reject(new Error('503'));
    });
    render(<SSEProvider><Pantalla /></SSEProvider>);
    await pass(30000);
    const previos = onOpen.mock.calls.length;
    await pass(300000);
    const avisos = onOpen.mock.calls.length - previos;
    expect(avisos).toBeGreaterThanOrEqual(3);
    expect(avisos).toBeLessThanOrEqual(5);
  });

  it('replaces a stream without heartbeats, not one that has them', async () => {
    render(<SSEProvider><Pantalla /></SSEProvider>);
    await pass(60);
    await abre();
    for (let i = 0; i < 5; i += 1) {
      await pass(30000);
      last().onmessage({ data: '', id: '' });
    }
    expect(fetchEventSource).toHaveBeenCalledTimes(1);
    await pass(95000);
    expect(fetchEventSource).toHaveBeenCalledTimes(2);
  });

  it('reconnects when the network is back', async () => {
    render(<SSEProvider><Pantalla /></SSEProvider>);
    await pass(60);
    await abre();
    act(() => window.dispatchEvent(new Event('online')));
    expect(fetchEventSource).toHaveBeenCalledTimes(2);
  });
});
