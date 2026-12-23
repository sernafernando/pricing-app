import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { useTiendaPricing } from './useTiendaPricing';
import api from '../services/api';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

// Audit (handoffs/tienda-sell-out-auditoria.md §4): the Gremio math reads its % from `pricing_constants`
// (`/pricing-constants/actual`), as the backend does, never a hardcoded 7. Owner 21/12: Tienda prices use the Costo D %,
// not varios ("es solo cambiar el valor del 7,2% al 7% mantener las fórmulas"). Invented data.
const producto = { item_id: 1, iva: 21, costo_si: { costo: 80000, moneda: 'ARS', costo_ars: 80000 } };

const renderPricing = () =>
  renderHook(() =>
    useTiendaPricing({
      setProductos: vi.fn(),
      productos: [producto],
      cargarProductos: vi.fn(),
      cargarStats: vi.fn(),
      showToast: vi.fn(),
    }),
  );

describe('useTiendaPricing — Costo D from pricing_constants', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('builds the Gremio price with the Costo D of the current constants, not varios', async () => {
    api.get.mockResolvedValue({ data: { varios_porcentaje: 7.2, costo_d_porcentaje: 7.0 } });

    const { result } = renderPricing();

    await waitFor(() => expect(result.current.calcularPrecioDesdeMarkup(producto, '10')).not.toBeNull());
    expect(api.get).toHaveBeenCalledWith('/pricing-constants/actual');
    expect(result.current.calcularPrecioDesdeMarkup(producto, '10').sin_iva).toBeCloseTo(80000 * 1.07 * 1.1, 6);
    expect(result.current.calcularMarkupDesdePrecios(80000, 80000 * 1.07 * 1.1)).toBeCloseTo(10, 6);
  });

  it('gives no price while the constants are unknown', async () => {
    api.get.mockRejectedValue(new Error('offline'));

    const { result } = renderPricing();

    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/pricing-constants/actual'));
    expect(result.current.calcularPrecioDesdeMarkup(producto, '10')).toBeNull();
    expect(result.current.calcularMarkupDesdePrecios(80000, 100000)).toBeNull();
  });
});

describe('useTiendaPricing — a refused cuota save', () => {
  it('shows the reason the server gives', async () => {
    const detail = 'El producto no tiene IVA cargado';
    api.get.mockResolvedValue({ data: {} });
    api.post.mockRejectedValue({ response: { status: 400, data: { detail } } });
    const showToast = vi.fn();
    const { result } = renderHook(() =>
      useTiendaPricing({
        setProductos: vi.fn(),
        productos: [producto],
        cargarProductos: vi.fn(),
        cargarStats: vi.fn(),
        showToast,
      }),
    );

    act(() => result.current.setCuotaTemp('200'));
    await act(() => result.current.guardarCuota(1, '6'));

    expect(showToast).toHaveBeenCalledExactlyOnceWith(detail, 'error');
  });
});
