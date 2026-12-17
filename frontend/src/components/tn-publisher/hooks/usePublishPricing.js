/**
 * usePublishPricing — the publish price of the TN publisher (Slice 2, money
 * path). See `VariantFieldsSection` for the two-base rule.
 *
 * Web-transferencia base: the price is NOT computed here. The backend's
 * `GET /tienda-nube-reconcile/precio-tn` answers it (`precio_tn.precio_tn_item`,
 * rounded to $10 like the web export), the same function the Vinculaciones TN
 * pilot uses, so the publisher and the pilot never diverge (owner, 16/12). It
 * is asked again, debounced, whenever the operator edits "Recargo (%)"; a stale
 * answer is ignored, and while the price is loading or has failed `finalPrice`
 * is null, which blocks publishing.
 *
 * Manual base (no web price): unchanged, the operator types the price.
 */
import { useEffect, useRef, useState } from 'react';
import api from '../../../services/api';
import { useMarkupOffset } from './useMarkupOffset';

export const PRECIO_TN_DEBOUNCE_MS = 300;
export const PRECIO_TN_ERROR = 'No se pudo calcular el precio de Tienda Nube';

function isValidOffset(offsetPercent) {
  // `null` (config not loaded / failed) and `''` (operator cleared the box)
  // are checked BEFORE Number(): both coerce to 0, which would quietly
  // publish at the bare base price instead of blocking.
  if (offsetPercent === null || offsetPercent === '') return false;
  return Number.isFinite(Number(offsetPercent));
}

export function usePublishPricing({ isOpen, row, manualPrice }) {
  const hasWebPrice =
    row?.precio_web_transferencia != null &&
    row?.precio_web_transferencia !== '' &&
    row?.participa_web_transferencia === true;
  const itemId = row?.item_id ?? null;

  const { offsetPercent, setOffsetPercent, loadingOffset, offsetError } = useMarkupOffset({ isOpen, hasWebPrice });

  const basePrice = hasWebPrice ? Number(row.precio_web_transferencia) : null;

  // One request per (item, percentage); the answer is only used while it
  // still matches the current key, so an old answer never shows as the price.
  const canAsk = isOpen && hasWebPrice && itemId != null && isValidOffset(offsetPercent);
  const requestKey = canAsk ? `${itemId}|${Number(offsetPercent)}` : null;
  const [answer, setAnswer] = useState({ key: null, precio: null, failed: false });
  const lastKeyRef = useRef(null);

  useEffect(() => {
    if (requestKey == null) {
      lastKeyRef.current = null;
      return undefined;
    }
    // The first price of an open modal is asked at once; the operator's
    // edits of the percentage wait for typing to settle.
    const delay = lastKeyRef.current == null ? 0 : PRECIO_TN_DEBOUNCE_MS;
    lastKeyRef.current = requestKey;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const response = await api.get('/tienda-nube-reconcile/precio-tn', {
          params: { item_id: itemId, porcentaje: Number(offsetPercent) },
        });
        if (cancelled) return;
        const precio = response.data?.precio_tn;
        if (precio == null || !Number.isFinite(Number(precio))) throw new Error(PRECIO_TN_ERROR);
        setAnswer({ key: requestKey, precio: String(precio), failed: false });
      } catch {
        if (!cancelled) setAnswer({ key: requestKey, precio: null, failed: true });
      }
    }, delay);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [requestKey, itemId, offsetPercent]);

  const answered = requestKey != null && answer.key === requestKey;
  const computedPrice = answered ? answer.precio : null;
  const loadingPrice = requestKey != null && !answered;
  // A web-price row without an item can't be priced by the backend: say so
  // instead of waiting for a request that is never made.
  const priceError =
    (answered && answer.failed) || (isOpen && hasWebPrice && itemId == null) ? PRECIO_TN_ERROR : null;

  const finalPrice = hasWebPrice
    ? computedPrice
    : manualPrice !== '' && !Number.isNaN(Number(manualPrice))
      ? Number(manualPrice).toFixed(2)
      : null;
  const finalPriceIsValid = finalPrice != null && Number(finalPrice) > 0;
  const priceBaseSource = hasWebPrice ? 'web_transferencia' : 'manual';

  return {
    hasWebPrice,
    basePrice,
    offsetPercent,
    setOffsetPercent,
    loadingOffset,
    offsetError,
    computedPrice,
    loadingPrice,
    priceError,
    finalPrice,
    finalPriceIsValid,
    priceBaseSource,
  };
}
