/**
 * The Pricing page's end of the side panel's catalog capture (owner L54/L55): the extension's content script posts
 * the sellers list it read from ML's `/p/{cpid}/s` page into this page, and the page -- the one holding the user's
 * session -- sends it to the backend. Only a well-formed message of this window, from this origin, with the exact type
 * is taken; the answer goes back the same way.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import useSidePanelCatalogCapture, {
  CAPTURE_MESSAGE,
  CAPTURE_RESULT_MESSAGE,
  PARSE_FAILED_MESSAGE,
  parseCatalogCapture,
} from './useSidePanelCatalogCapture';
import { promocionesAPI } from '../services/api';

let allowed = true;
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => allowed && codigo === 'promos.escribir' }),
}));

vi.mock('../services/api', async (importOriginal) => {
  const original = await importOriginal();
  return {
    ...original,
    promocionesAPI: {
      ...original.promocionesAPI,
      guardarCompetenciaSidePanel: vi.fn(),
      enviarDiagnosticoSidePanel: vi.fn(),
    },
  };
});

const competitor = (item_id, price, fields = {}) => ({
  item_id,
  seller_nickname: `VENDEDOR_${item_id.slice(-3)}`,
  price,
  currency_id: 'ARS',
  listing_type_id: 'gold_special',
  installments: 0,
  shipping_free: true,
  ...fields,
});

const CAPTURE = {
  type: CAPTURE_MESSAGE,
  catalog_product_id: 'MLA61813247',
  competitors: [competitor('MLA2000000001', 95000), competitor('MLA1000000001', 100000, { is_full: true })],
};

const post = (data, { source = window, origin = window.location.origin } = {}) =>
  window.dispatchEvent(new MessageEvent('message', { data, source, origin }));

// What the page answered: each `window.postMessage(result, targetOrigin)` of the hook.
let postMessage;
const replies = [];
const collectReplies = () => {
  replies.length = 0;
  postMessage.mock.calls
    .filter(([data]) => data?.type === CAPTURE_RESULT_MESSAGE)
    .forEach(([data, origin]) => replies.push({ data, origin }));
  return replies;
};

beforeEach(() => {
  allowed = true;
  postMessage = vi.spyOn(window, 'postMessage');
  promocionesAPI.guardarCompetenciaSidePanel.mockReset();
  promocionesAPI.guardarCompetenciaSidePanel.mockResolvedValue({
    data: { catalog_product_id: 'MLA61813247', mlas: ['MLA1000000001'], competitor_count: 2, c2_eligible: false },
  });
});

afterEach(() => vi.restoreAllMocks());

describe('useSidePanelCatalogCapture', () => {
  it('sends a capture of this window to the backend and answers with what was stored', async () => {
    renderHook(() => useSidePanelCatalogCapture());

    post(CAPTURE);

    await waitFor(() => expect(collectReplies()).toHaveLength(1));
    expect(promocionesAPI.guardarCompetenciaSidePanel).toHaveBeenCalledTimes(1);
    expect(promocionesAPI.guardarCompetenciaSidePanel).toHaveBeenCalledWith({
      catalog_product_id: 'MLA61813247',
      competitors: CAPTURE.competitors,
    });
    expect(replies[0]).toEqual({
      origin: window.location.origin,
      data: {
        type: CAPTURE_RESULT_MESSAGE,
        catalog_product_id: 'MLA61813247',
        ok: true,
        mlas: ['MLA1000000001'],
        // Stored for display only: ML's base had no winner price to check it against.
        c2_eligible: false,
      },
    });
  });

  it.each([
    ['another window', { source: null }],
    ['another origin', { origin: 'https://evil.example' }],
  ])('ignores a message from %s', async (_label, from) => {
    renderHook(() => useSidePanelCatalogCapture());
    post(CAPTURE, from);
    post({ ...CAPTURE, type: 'ml-open' });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(promocionesAPI.guardarCompetenciaSidePanel).not.toHaveBeenCalled();
    expect(collectReplies()).toEqual([]);
  });

  it('turns down a malformed capture without calling the backend', async () => {
    renderHook(() => useSidePanelCatalogCapture());

    post({ ...CAPTURE, catalog_product_id: 'MLA61813247/s' });

    await waitFor(() => expect(collectReplies()).toHaveLength(1));
    expect(replies[0].data).toEqual({
      type: CAPTURE_RESULT_MESSAGE,
      catalog_product_id: null,
      ok: false,
      error: 'La lista de vendedores no tiene el formato esperado.',
    });
    expect(promocionesAPI.guardarCompetenciaSidePanel).not.toHaveBeenCalled();
  });

  it('without promos.escribir it stores nothing and says why', async () => {
    allowed = false;
    renderHook(() => useSidePanelCatalogCapture());

    post(CAPTURE);

    await waitFor(() => expect(collectReplies()).toHaveLength(1));
    expect(replies[0].data).toEqual({
      type: CAPTURE_RESULT_MESSAGE,
      catalog_product_id: 'MLA61813247',
      ok: false,
      error: 'No tenés permiso para guardar la competencia de catálogo.',
    });
    expect(promocionesAPI.guardarCompetenciaSidePanel).not.toHaveBeenCalled();
  });

  it('answers a failed save as not stored', async () => {
    promocionesAPI.guardarCompetenciaSidePanel.mockRejectedValue({ response: { status: 422 } });
    renderHook(() => useSidePanelCatalogCapture());

    post(CAPTURE);

    await waitFor(() => expect(collectReplies()).toHaveLength(1));
    expect(replies[0].data).toEqual({
      type: CAPTURE_RESULT_MESSAGE,
      catalog_product_id: 'MLA61813247',
      ok: false,
      error: 'No se pudo guardar la lista de vendedores.',
    });
  });

  it('says when the backend found the list far from MercadoLibre\'s data and kept the base', async () => {
    promocionesAPI.guardarCompetenciaSidePanel.mockRejectedValue({ response: { status: 409 } });
    renderHook(() => useSidePanelCatalogCapture());

    post(CAPTURE);

    await waitFor(() => expect(collectReplies()).toHaveLength(1));
    expect(replies[0].data.error).toBe(
      'La lista no coincide con los datos de MercadoLibre (precio del ganador); no se guardó.',
    );
  });

  it('stops listening once unmounted', async () => {
    const { unmount } = renderHook(() => useSidePanelCatalogCapture());
    unmount();
    post(CAPTURE);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(promocionesAPI.guardarCompetenciaSidePanel).not.toHaveBeenCalled();
  });
});

describe('a sellers list the side panel could not read (#2411)', () => {
  const DIAGNOSTIC = {
    catalog_product_id: 'MLA61813247',
    extension_version: '0.8.5',
    reason: 'unreadable_rows',
    counts: { markers: 2, prices: 3, unreadable: 1 },
    root: { tag: 'tbody', classes: ['ui-pdp-other-sellers'] },
  };

  beforeEach(() => {
    promocionesAPI.enviarDiagnosticoSidePanel.mockReset();
    promocionesAPI.enviarDiagnosticoSidePanel.mockResolvedValue({ status: 204 });
  });

  it('sends its parse_failed diagnostic to the backend, and nothing is stored', async () => {
    renderHook(() => useSidePanelCatalogCapture());

    post({ type: PARSE_FAILED_MESSAGE, diagnostic: DIAGNOSTIC });

    await waitFor(() => expect(promocionesAPI.enviarDiagnosticoSidePanel).toHaveBeenCalledTimes(1));
    expect(promocionesAPI.enviarDiagnosticoSidePanel).toHaveBeenCalledWith(DIAGNOSTIC);
    expect(promocionesAPI.guardarCompetenciaSidePanel).not.toHaveBeenCalled();
  });

  it('takes it only from this window and origin, and only as an object', async () => {
    renderHook(() => useSidePanelCatalogCapture());

    post({ type: PARSE_FAILED_MESSAGE, diagnostic: DIAGNOSTIC }, { origin: 'https://evil.example' });
    post({ type: PARSE_FAILED_MESSAGE, diagnostic: DIAGNOSTIC }, { source: null });
    post({ type: PARSE_FAILED_MESSAGE, diagnostic: 'unreadable_rows' });
    post({ type: PARSE_FAILED_MESSAGE, diagnostic: [DIAGNOSTIC] });
    post({ type: PARSE_FAILED_MESSAGE, diagnostic: DIAGNOSTIC });

    await waitFor(() => expect(promocionesAPI.enviarDiagnosticoSidePanel).toHaveBeenCalledTimes(1));
  });

  it('a failed send stays quiet: it is only a diagnostic', async () => {
    promocionesAPI.enviarDiagnosticoSidePanel.mockRejectedValue(new Error('offline'));
    renderHook(() => useSidePanelCatalogCapture());

    post({ type: PARSE_FAILED_MESSAGE, diagnostic: DIAGNOSTIC });

    await waitFor(() => expect(promocionesAPI.enviarDiagnosticoSidePanel).toHaveBeenCalledTimes(1));
    expect(collectReplies()).toEqual([]);
  });
});

describe('parseCatalogCapture', () => {
  it('keeps only the known fields of each seller', () => {
    const parsed = parseCatalogCapture({
      ...CAPTURE,
      competitors: [{ ...competitor('MLA2000000001', 95000), html: '<b>x</b>', cookie: 'sid=1' }],
    });
    expect(parsed).toEqual({ catalog_product_id: 'MLA61813247', competitors: [competitor('MLA2000000001', 95000)] });
  });

  it.each([123456789, '123456789'])('takes a seller id as ML gives it (a number) or as text: %s', (sellerId) => {
    const seller = competitor('MLA2000000001', 95000, { seller_id: sellerId });
    expect(parseCatalogCapture({ ...CAPTURE, competitors: [seller] }).competitors).toEqual([seller]);
  });

  it.each([
    ['no catalog id', { catalog_product_id: undefined }],
    ['a catalog id with a path', { catalog_product_id: 'MLA1/s' }],
    ['no sellers', { competitors: [] }],
    ['sellers that are not a list', { competitors: 'MLA1' }],
    ['over 200 sellers', { competitors: Array.from({ length: 201 }, (_, n) => competitor(`MLA3${String(n).padStart(9, '0')}`, 1)) }],
    ['a bad item id', { competitors: [competitor('ML-1', 1)] }],
    ['a text price', { competitors: [competitor('MLA2000000001', '95000')] }],
    ['a negative price', { competitors: [competitor('MLA2000000001', -1)] }],
    ['an unknown currency', { competitors: [competitor('MLA2000000001', 1, { currency_id: 'EUR' })] }],
    ['a long nickname', { competitors: [competitor('MLA2000000001', 1, { seller_nickname: 'x'.repeat(121) })] }],
    ['a seller that is not an object', { competitors: [null] }],
    ['a fractional seller id', { competitors: [competitor('MLA2000000001', 1, { seller_id: 1.5 })] }],
    ['a zero price', { competitors: [competitor('MLA2000000001', 0)] }],
    ['the catalog id as a seller', { competitors: [competitor('MLA61813247', 1)] }],
    ['one listing twice', { competitors: [competitor('MLA2000000001', 1), competitor('MLA2000000001', 2)] }],
  ])('is null for %s', (_label, change) => {
    expect(parseCatalogCapture({ ...CAPTURE, ...change })).toBeNull();
  });
});
