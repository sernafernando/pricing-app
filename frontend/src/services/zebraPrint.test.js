/**
 * Zebra Browser Print (etiquetas-presets-mensajeria S8): the local agent, its https port from an https page, the
 * SDK's write body, the printer remembered per PC, and what happens when the agent is missing, still asking to allow
 * the site, or fails to send. Invented printers.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { guardarImpresora, impresoraGuardada, listarImpresoras, printZpl } from './zebraPrint';

const ZD = { uid: 'z1', name: 'ZD420', connection: 'usb', deviceType: 'printer' };
const GK = { uid: 'z2', name: 'GK420', connection: 'usb', deviceType: 'printer' };

const ok = (body) => Promise.resolve({ ok: true, json: async () => body, text: async () => '' });

let anchors;
beforeEach(() => {
  localStorage.clear();
  anchors = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click() {
    anchors.push(this.download);
  });
  URL.createObjectURL = vi.fn(() => 'blob:x');
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function agente({ impresoras = [ZD], write = true } = {}) {
  const fetchMock = vi.fn((url) => {
    if (url.endsWith('/available')) return ok({ printer: impresoras });
    if (url.endsWith('/write')) return Promise.resolve({ ok: write });
    return Promise.reject(new TypeError('unexpected'));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('zebraPrint', () => {
  it('sends the ZPL with the SDK body to the first printer, and downloads nothing', async () => {
    const fetchMock = agente();
    expect(await printZpl('^XA^XZ', 'lote')).toEqual({ method: 'zebra', success: true, estado: 'ok', impresora: 'ZD420' });
    const [url, init] = fetchMock.mock.calls.find(([u]) => u.endsWith('/write'));
    expect(url).toMatch(/^http:\/\/(127\.0\.0\.1|localhost):9100\/write$/);
    expect(JSON.parse(init.body)).toEqual({ device: ZD, data: '^XA^XZ' });
    expect(anchors).toEqual([]);
  });

  it('uses the remembered printer of this PC', async () => {
    const fetchMock = agente({ impresoras: [ZD, GK] });
    guardarImpresora('z2');
    expect(impresoraGuardada()).toBe('z2');
    await printZpl('Z', 'x');
    const [, init] = fetchMock.mock.calls.find(([u]) => u.endsWith('/write'));
    expect(JSON.parse(init.body).device).toEqual(GK);
  });

  it('lists the printers, or says the agent is missing', async () => {
    agente({ impresoras: [ZD, GK] });
    expect(await listarImpresoras()).toEqual({ estado: 'ok', impresoras: [ZD, GK] });
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))));
    expect(await listarImpresoras()).toEqual({ estado: 'no_disponible', impresoras: [] });
  });

  it('only a refusal (401/403) means the site is not allowed yet; another error is the agent not usable', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: false, status: 403 })));
    expect(await listarImpresoras()).toEqual({ estado: 'permiso', impresoras: [] });
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: false, status: 500 })));
    expect(await listarImpresoras()).toEqual({ estado: 'no_disponible', impresoras: [] });
  });

  it('without the agent downloads the .zpl, even when retrying is allowed', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))));
    expect(await printZpl('Z', 'lote-chico', { reintentable: true })).toEqual({
      method: 'download',
      success: true,
      estado: 'no_disponible',
    });
    expect(anchors).toEqual(['etiqueta_lote-chico.zpl']);
  });

  it('while Browser Print waits for the operator to allow the site, asks to retry instead of downloading', async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      'fetch',
      vi.fn((url, { signal }) => new Promise((_, reject) => signal.addEventListener('abort', () => reject(new DOMException('', 'AbortError'))))),
    );
    const pendiente = printZpl('Z', 'x', { reintentable: true });
    await vi.runAllTimersAsync();
    expect(await pendiente).toEqual({ method: 'none', success: false, estado: 'permiso' });
    expect(anchors).toEqual([]);
    vi.useRealTimers();
  });

  it('a refused send is offered to retry or download; without retry it downloads as before', async () => {
    agente({ write: false });
    expect(await printZpl('Z', 'x', { reintentable: true })).toEqual({ method: 'none', success: false, estado: 'error_envio' });
    expect(anchors).toEqual([]);
    expect(await printZpl('Z', 'x')).toEqual({ method: 'download', success: true, estado: 'error_envio' });
    expect(anchors).toEqual(['etiqueta_x.zpl']);
  });
});
