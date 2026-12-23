/**
 * usePublishPricing — the publisher's TN price comes from the backend
 * (`GET /tienda-nube-reconcile/precio-tn`), never from a frontend formula,
 * and an answer for an older percentage is never used as the price.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import api from '../../../services/api';
import { usePublishPricing } from './usePublishPricing';

const ROW = { item_id: 555, precio_web_transferencia: '1000.00', participa_web_transferencia: true };

function deferred() {
  let resolve;
  const promise = new Promise((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

let pendientes;

beforeEach(() => {
  pendientes = [];
  api.get.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/markups-tienda/config/porcentaje_tarjeta_tn') {
      return Promise.resolve({ data: { clave: 'porcentaje_tarjeta_tn', valor: 12.3445 } });
    }
    if (url === '/tienda-nube-reconcile/precio-tn') {
      const pedido = deferred();
      pendientes.push({ params: config.params, ...pedido });
      return pedido.promise;
    }
    return Promise.resolve({ data: {} });
  });
});

describe('usePublishPricing', () => {
  it("uses the backend's price for the row's item and the configured percentage", async () => {
    const { result } = renderHook(() => usePublishPricing({ isOpen: true, row: ROW, manualPrice: '' }));

    await waitFor(() => expect(pendientes).toHaveLength(1));
    expect(pendientes[0].params).toEqual({ item_id: 555, porcentaje: 12.3445 });
    expect(result.current.finalPrice).toBeNull();
    expect(result.current.loadingPrice).toBe(true);

    await act(async () => pendientes[0].resolve({ data: { precio_tn: '1120.00' } }));

    expect(result.current.computedPrice).toBe('1120.00');
    expect(result.current.finalPrice).toBe('1120.00');
    expect(result.current.finalPriceIsValid).toBe(true);
    expect(result.current.priceError).toBeNull();
  });

  it('ignores an answer for an older percentage', async () => {
    const { result } = renderHook(() => usePublishPricing({ isOpen: true, row: ROW, manualPrice: '' }));
    await waitFor(() => expect(pendientes).toHaveLength(1));

    act(() => result.current.setOffsetPercent(15));
    await waitFor(() => expect(pendientes).toHaveLength(2));
    expect(pendientes[1].params).toEqual({ item_id: 555, porcentaje: 15 });

    await act(async () => pendientes[1].resolve({ data: { precio_tn: '1150.00' } }));
    await act(async () => pendientes[0].resolve({ data: { precio_tn: '1120.00' } }));

    expect(result.current.finalPrice).toBe('1150.00');
  });

  it('has no price while the new percentage is being asked', async () => {
    const { result } = renderHook(() => usePublishPricing({ isOpen: true, row: ROW, manualPrice: '' }));
    await waitFor(() => expect(pendientes).toHaveLength(1));
    await act(async () => pendientes[0].resolve({ data: { precio_tn: '1120.00' } }));

    act(() => result.current.setOffsetPercent(15));

    expect(result.current.finalPrice).toBeNull();
    expect(result.current.finalPriceIsValid).toBe(false);
  });

  it('keeps the manual price path for a row without a web price', () => {
    const row = { item_id: 555, precio_web_transferencia: null, participa_web_transferencia: false };
    const { result } = renderHook(() => usePublishPricing({ isOpen: true, row, manualPrice: '850' }));

    expect(result.current.finalPrice).toBe('850.00');
    expect(result.current.priceBaseSource).toBe('manual');
    expect(api.get).not.toHaveBeenCalled();
  });
});
