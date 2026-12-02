/**
 * metricas-fuera-iva: a view's display choices that are not columns (`opciones`, today Métricas' "Con IVA") are kept
 * per user on the server with its layout (`columns.opciones`), never in this browser, and survive every column save.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { SAVE_DELAY_MS, layoutView, useLayoutStore } from './useColumnLayout';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';

vi.mock('../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { getLayout: vi.fn(), saveLayout: vi.fn() },
}));

const COLUMNS = [{ key: 'producto' }, { key: 'gross' }, { key: 'markup' }];

const setup = () => renderHook(() => useLayoutStore('metricas'));

beforeEach(() => {
  mlPublicationsPresetsAPI.getLayout.mockReset();
  mlPublicationsPresetsAPI.saveLayout.mockReset();
  mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: null, preset_activo_id: null });
  mlPublicationsPresetsAPI.saveLayout.mockImplementation((vista, body) => Promise.resolve(body));
  localStorage.clear();
});

afterEach(() => vi.useRealTimers());

describe('opciones', () => {
  it('none saved: no option set', async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));

    expect(result.current.opciones).toEqual({});
  });

  it('reads the saved options apart from the columns', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({
      columns: { visibility: { markup: false }, order: [], opciones: { con_iva: true } },
      preset_activo_id: null,
    });
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));

    expect(result.current.opciones).toEqual({ con_iva: true });
    expect(result.current.columns).toEqual({ visibility: { markup: false }, order: [] });
  });

  it('an option is shown at once and saved on the server with the layout (default columns when none were saved)', async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));

    act(() => result.current.saveOpciones({ con_iva: true }));

    expect(result.current.opciones).toEqual({ con_iva: true });
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledWith('metricas', {
      columns: { visibility: {}, order: [], opciones: { con_iva: true } },
      preset_activo_id: null,
    });
    expect(localStorage.length).toBe(0);
  });

  it('a later column save keeps the option, and Restablecer resets the columns only', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({
      columns: { visibility: {}, order: [], opciones: { con_iva: true } },
      preset_activo_id: null,
    });
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    vi.useFakeTimers();

    act(() => layoutView(result.current, COLUMNS).reorder(['markup', 'gross']));
    await act(async () => vi.advanceTimersByTime(SAVE_DELAY_MS));

    expect(mlPublicationsPresetsAPI.saveLayout.mock.calls.at(-1)[1].columns).toMatchObject({
      order: ['producto', 'markup', 'gross'],
      opciones: { con_iva: true },
    });

    act(() => layoutView(result.current, COLUMNS).reset());

    expect(mlPublicationsPresetsAPI.saveLayout.mock.calls.at(-1)[1]).toEqual({
      columns: { visibility: {}, order: [], opciones: { con_iva: true } },
      preset_activo_id: null,
    });
    expect(result.current.opciones).toEqual({ con_iva: true });
  });

  it('a Con IVA click before the layout loads never overwrites the saved columns', async () => {
    // Verifier probe on #2432: a click before the GET answered PUT the default columns and no preset, wiping both.
    let resolve;
    mlPublicationsPresetsAPI.getLayout.mockReturnValue(new Promise((r) => { resolve = r; }));
    const { result } = setup();

    act(() => result.current.saveOpciones({ con_iva: true }));

    expect(result.current.opciones).toEqual({ con_iva: true });
    for (const [, body] of mlPublicationsPresetsAPI.saveLayout.mock.calls) {
      expect(body.columns?.order ?? ['x']).not.toEqual([]);
    }

    await act(async () => resolve({ columns: { visibility: { gross: true }, order: ['gross'] }, preset_activo_id: 3 }));
    await waitFor(() => expect(result.current.loaded).toBe(true));

    expect(mlPublicationsPresetsAPI.saveLayout.mock.calls).toEqual([
      ['metricas', { columns: { visibility: { gross: true }, order: ['gross'], opciones: { con_iva: true } }, preset_activo_id: 3 }],
    ]);
    expect(result.current.columns).toEqual({ visibility: { gross: true }, order: ['gross'] });
    expect(result.current.presetId).toBe(3);
    expect(result.current.opciones).toEqual({ con_iva: true });
  });

  it('without options the bodies are what they always were', async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));

    act(() => layoutView(result.current, COLUMNS).reset());

    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledWith('metricas', { columns: null, preset_activo_id: null });
  });
});
