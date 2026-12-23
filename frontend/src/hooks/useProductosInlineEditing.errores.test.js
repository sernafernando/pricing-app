import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useProductosInlineEditing } from './useProductosInlineEditing';
import api from '../services/api';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  preciosAPI: {},
}));

// Owner 23/12: a product with no VAT must say so when its Clásica is saved, not "Error al guardar precio".
const SIN_IVA = 'El producto no tiene IVA cargado y sin IVA no se puede calcular el precio. Cargalo en el ERP';
const rechazo = { response: { status: 400, data: { detail: SIN_IVA } } };

const guardar = async (showToast, setProductos) => {
  const { result } = renderHook(() =>
    useProductosInlineEditing({
      productos: [{ item_id: 1, precio_lista_ml: 100, recalcular_cuotas_auto: null }],
      setProductos,
      cargarProductos: vi.fn(),
      cargarStats: vi.fn(),
      showToast,
      filtros: {},
    }),
  );
  act(() => result.current.setPrecioTemp('200'));
  await act(() => result.current.guardarPrecio(1));
};

describe('useProductosInlineEditing — a refused save', () => {
  beforeEach(() => vi.clearAllMocks());

  it('shows the reason the server gives and leaves the row as it was', async () => {
    api.get.mockRejectedValue(rechazo);
    api.post.mockRejectedValue(rechazo);
    const showToast = vi.fn();
    const setProductos = vi.fn();

    await guardar(showToast, setProductos);

    expect(showToast.mock.calls).toEqual([[SIN_IVA, 'error'], [SIN_IVA, 'error']]);
    expect(setProductos).not.toHaveBeenCalled();
  });

  it('keeps the generic text when there is no reason', async () => {
    api.get.mockResolvedValue({ data: { markup: 5 } });
    api.post.mockRejectedValue(new Error('offline'));
    const showToast = vi.fn();

    await guardar(showToast, vi.fn());

    expect(showToast).toHaveBeenCalledExactlyOnceWith('Error al guardar precio', 'error');
  });
});
