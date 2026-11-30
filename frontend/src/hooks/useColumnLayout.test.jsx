/**
 * useColumnLayout (pubml-columnas-presets S1, S2): each view's visible columns and their order, kept per user on
 * the server (`GET` / `PUT /ml-publications/layouts/{vista}`), so they survive a reload and another PC.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import useColumnLayout, { SAVE_DELAY_MS } from './useColumnLayout';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';

vi.mock('../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { getLayout: vi.fn(), saveLayout: vi.fn() },
}));

const COLUMNS = [
  { key: 'titulo', header: 'Publicación' },
  { key: 'tipo', header: 'Tipo' },
  { key: 'unidades_7d', group: 'Ventas', header: '7D', label: 'Ventas 7D' },
  { key: 'unidades_30d', group: 'Ventas', header: '30D', label: 'Ventas 30D' },
  { key: 'codigo', header: 'Código' },
];
const DEFAULTS = { codigo: false };
const keys = (columns) => columns.map((column) => column.key);

const setup = (vista = 'publicacion') =>
  renderHook((props) => useColumnLayout({ columns: COLUMNS, defaults: DEFAULTS, ...props }), { initialProps: { vista } });

beforeEach(() => {
  mlPublicationsPresetsAPI.getLayout.mockReset();
  mlPublicationsPresetsAPI.saveLayout.mockReset();
  mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: null, preset_activo_id: null });
  mlPublicationsPresetsAPI.saveLayout.mockImplementation((vista, body) => Promise.resolve(body));
  localStorage.clear();
});

afterEach(() => vi.useRealTimers());

describe('loading', () => {
  it('asks the view its saved layout and shows the defaults until (and when) nothing is saved', async () => {
    const { result } = setup();
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'tipo', 'unidades_7d', 'unidades_30d']);
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(mlPublicationsPresetsAPI.getLayout).toHaveBeenCalledWith('publicacion');
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'tipo', 'unidades_7d', 'unidades_30d']);
    expect(result.current.presetId).toBeNull();
  });

  it('applies the saved visibility and order, ignoring unknown keys; a column the save lacks keeps its default place', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({
      columns: { visibility: { codigo: true, tipo: false, ya_no_existe: true }, order: ['titulo', 'codigo', 'ya_no_existe', 'unidades_30d'] },
      preset_activo_id: 7,
    });
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    // unidades_7d is not in the save: it moves with its group, at its default place inside it (first).
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'codigo', 'unidades_7d', 'unidades_30d']);
    expect(result.current.presetId).toBe(7);
  });

  it('a failed load is no crash: the defaults', async () => {
    mlPublicationsPresetsAPI.getLayout.mockRejectedValue(new Error('500'));
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'tipo', 'unidades_7d', 'unidades_30d']);
  });
});

describe('saving', () => {
  it('a picker toggle saves the whole layout of the view, once, after a pause', async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    vi.useFakeTimers();
    const tienda = () => result.current.pickerTable.getAllLeafColumns().find((column) => column.id === 'codigo');
    act(() => tienda().getToggleVisibilityHandler()());
    act(() => result.current.pickerTable.getAllLeafColumns().find((column) => column.id === 'tipo').getToggleVisibilityHandler()());
    expect(mlPublicationsPresetsAPI.saveLayout).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTime(SAVE_DELAY_MS));
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledTimes(1);
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledWith('publicacion', {
      columns: {
        visibility: { titulo: true, tipo: false, unidades_7d: true, unidades_30d: true, codigo: true },
        order: ['titulo', 'tipo', 'unidades_7d', 'unidades_30d', 'codigo'],
      },
      preset_activo_id: null,
    });
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'unidades_7d', 'unidades_30d', 'codigo']);
  });

  it('reorder keeps the first column first and saves the new order', async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    vi.useFakeTimers();
    act(() => result.current.reorder(['unidades_7d', 'unidades_30d', 'tipo', 'codigo']));
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'unidades_7d', 'unidades_30d', 'tipo']);
    await act(async () => vi.advanceTimersByTime(SAVE_DELAY_MS));
    expect(mlPublicationsPresetsAPI.saveLayout.mock.calls.at(-1)[1].columns.order).toEqual([
      'titulo',
      'unidades_7d',
      'unidades_30d',
      'tipo',
      'codigo',
    ]);
  });

  it('Restablecer saves nulls right away and goes back to the defaults', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: { visibility: { tipo: false }, order: ['codigo'] }, preset_activo_id: 3 });
    const { result } = setup();
    await waitFor(() => expect(result.current.presetId).toBe(3));
    act(() => result.current.reset());
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledWith('publicacion', { columns: null, preset_activo_id: null });
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'tipo', 'unidades_7d', 'unidades_30d']);
    expect(result.current.presetId).toBeNull();
  });

  it('a change still waiting is saved to its own view when the view changes, and the new view loads its own', async () => {
    const { result, rerender } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    act(() => result.current.reorder(['codigo', 'tipo', 'unidades_7d', 'unidades_30d']));
    rerender({ vista: 'producto' });
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledWith('publicacion', expect.objectContaining({ preset_activo_id: null }));
    await waitFor(() => expect(mlPublicationsPresetsAPI.getLayout).toHaveBeenCalledWith('producto'));
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'tipo', 'unidades_7d', 'unidades_30d']);
  });
});

describe('Auditoría', () => {
  it('with nothing on the server, starts from the columns this browser hid before (the old localStorage key)', async () => {
    localStorage.setItem('publicaciones-ml.auditoria.columnas-ocultas', JSON.stringify(['tipo']));
    const { result } = setup('auditoria');
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(keys(result.current.arrange(COLUMNS))).toEqual(['titulo', 'unidades_7d', 'unidades_30d']);
  });
});

describe('widths (L60)', () => {
  it('every visible column is resizable and starts at its default width', async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(result.current.widths).toEqual({});
    expect(result.current.arrange(COLUMNS).every((column) => column.resizable && column.minWidth >= 40)).toBe(true);
  });

  it('a drag is shown at every step and saved once with the layout, in whole px inside the server range', async () => {
    const { result } = setup();
    await waitFor(() => expect(result.current.loaded).toBe(true));
    vi.useFakeTimers();
    act(() => result.current.resize('tipo', 150));
    act(() => result.current.resize('tipo', 180.4));
    expect(result.current.widths).toEqual({ tipo: 180 });
    act(() => result.current.resize('codigo', 5000));
    expect(mlPublicationsPresetsAPI.saveLayout).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTime(SAVE_DELAY_MS));
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledTimes(1);
    expect(mlPublicationsPresetsAPI.saveLayout.mock.calls[0][1].columns.widths).toEqual({ tipo: 180, codigo: 2000 });
  });

  it('a width back to default (double click) leaves the column out; with none left, the layout has no widths', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({
      columns: { visibility: {}, order: [], widths: { tipo: 200, ya_no_existe: 90 } },
      preset_activo_id: null,
    });
    const { result } = setup();
    await waitFor(() => expect(result.current.widths).toEqual({ tipo: 200 }));
    vi.useFakeTimers();
    act(() => result.current.resize('tipo', null));
    expect(result.current.widths).toEqual({});
    await act(async () => vi.advanceTimersByTime(SAVE_DELAY_MS));
    // The width of a column this view does not show now is kept for when it does.
    expect(mlPublicationsPresetsAPI.saveLayout.mock.calls[0][1].columns.widths).toEqual({ ya_no_existe: 90 });
  });

  it('a layout saved before the widths loads with every column at its default width', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: { visibility: { codigo: true }, order: ['titulo', 'codigo'] }, preset_activo_id: null });
    const { result } = setup();
    await waitFor(() => expect(result.current.visibility.codigo).toBe(true));
    expect(result.current.widths).toEqual({});
    expect(result.current.current).not.toHaveProperty('widths');
  });

  it('with no widths on the server, starts from the first-column width this browser kept before', async () => {
    localStorage.setItem('pubml:colsizing:lista', JSON.stringify({ titulo: 520 }));
    localStorage.setItem('pubml:colsizing:producto', JSON.stringify({ titulo: 610 }));
    const { result, rerender } = setup('precios');
    await waitFor(() => expect(result.current.widths).toEqual({ titulo: 520 }));
    rerender({ vista: 'producto' });
    await waitFor(() => expect(result.current.widths).toEqual({ titulo: 610 }));
  });

  it('the width this browser kept moves to the server once: after a reset it does not come back', async () => {
    let stored = { columns: null, preset_activo_id: null };
    mlPublicationsPresetsAPI.getLayout.mockImplementation(() => Promise.resolve(stored));
    mlPublicationsPresetsAPI.saveLayout.mockImplementation((vista, body) => {
      stored = body;
      return Promise.resolve(body);
    });
    localStorage.setItem('pubml:colsizing:lista', JSON.stringify({ titulo: 520 }));
    const first = setup();
    await waitFor(() => expect(first.result.current.widths).toEqual({ titulo: 520 }));
    // Saved right away, as the layout the server keeps from now on.
    await waitFor(() => expect(stored.columns?.widths).toEqual({ titulo: 520 }));
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledTimes(1);
    act(() => first.result.current.reset());
    await waitFor(() => expect(stored.columns).toBeNull());
    first.unmount();

    const again = setup();
    await waitFor(() => expect(again.result.current.loaded).toBe(true));
    expect(again.result.current.widths).toEqual({});
    expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledTimes(2);
  });

  it('a failed move keeps the width this browser kept for the next load', async () => {
    mlPublicationsPresetsAPI.saveLayout.mockRejectedValue(new Error('offline'));
    localStorage.setItem('pubml:colsizing:lista', JSON.stringify({ titulo: 520 }));
    const first = setup();
    await waitFor(() => expect(mlPublicationsPresetsAPI.saveLayout).toHaveBeenCalledTimes(1));
    first.unmount();
    const again = setup();
    await waitFor(() => expect(again.result.current.widths).toEqual({ titulo: 520 }));
  });

  it('widths on the server win over the ones this browser kept', async () => {
    localStorage.setItem('pubml:colsizing:lista', JSON.stringify({ titulo: 520 }));
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: { visibility: {}, order: [], widths: { tipo: 99 } }, preset_activo_id: null });
    const { result } = setup();
    await waitFor(() => expect(result.current.widths).toEqual({ tipo: 99 }));
  });

  it('matches tells a saved layout with other widths (or none) from what is on screen', async () => {
    mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: { visibility: {}, order: [], widths: { tipo: 120 } }, preset_activo_id: null });
    const { result } = setup();
    await waitFor(() => expect(result.current.widths).toEqual({ tipo: 120 }));
    expect(result.current.matches({ visibility: {}, order: [], widths: { tipo: 120 } })).toBe(true);
    expect(result.current.matches({ visibility: {}, order: [], widths: { tipo: 121 } })).toBe(false);
    expect(result.current.matches({ visibility: {}, order: [] })).toBe(false);
  });
});
