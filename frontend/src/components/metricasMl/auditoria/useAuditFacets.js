import { useEffect, useState } from 'react';
import { publicacionesMlAPI } from '../../../services/api';

const NONE = { product: null, promo: null, stock: null, loaded: false };

/**
 * What `/stock-audit/facets` answers under the audit's filters (`facetParams`, `auditFacetParams`): the
 * Marca / Subcategoría lists (`product`), the table's rows per Stock chip (`stock`) and the Con / Sin promo aplicada
 * counts (`promo`, null when the promotions database does not answer), each counted without its own filter. `loaded` is false until the first answer; a
 * failed read is an answer without either, so the filters offer the catalog's lists and the chips read "—".
 */
export default function useAuditFacets(facetParams, enabled = true) {
  const [facets, setFacets] = useState(NONE);
  const key = JSON.stringify(facetParams);
  useEffect(() => {
    if (!enabled) return undefined;
    const controller = new AbortController();
    // Through a promise, so an `api` that answers nothing (a screen's test mock) is a failed read, never a crash.
    Promise.resolve()
      .then(() => publicacionesMlAPI.stockAuditFacets(JSON.parse(key), { signal: controller.signal }))
      .then(({ data } = {}) =>
        setFacets({ product: data?.product ?? null, promo: data?.promo ?? null, stock: data?.stock ?? null, loaded: true }),
      )
      .catch(() => {
        if (!controller.signal.aborted) setFacets({ ...NONE, loaded: true });
      });
    return () => controller.abort();
  }, [key, enabled]);
  return facets;
}
