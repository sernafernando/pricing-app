import { useEffect } from 'react';
import { usePermisos } from '../contexts/PermisosContext';
import { promocionesAPI } from '../services/api';

/**
 * The Pricing page's end of the side panel's catalog capture (owner L54/L55). The browser extension reads the sellers
 * list of ML's `/p/{cpid}/s` page in its side panel, and its content script on this page posts it here:
 *
 *   window.postMessage({ type: 'ml-catalog-capture', catalog_product_id, competitors: [...] }, origin)
 *
 * This page holds the user's session, so it is the one that stores it (`POST
 * /promociones/catalogo-competencia/side-panel`, `promos.escribir`: the list decides C2 / Auto-aplicación); the
 * extension never sees a token. The answer goes back
 * the same way: `{ type: 'ml-catalog-capture-result', catalog_product_id, ok, mlas, c2_eligible | error }`.
 *
 * Any script on the page can post messages, so only a message of this very window, from this origin and with the
 * exact type is taken, and its body must have the expected shape (anything else is turned down without a request).
 * The backend stays the gate: the permission and its own bounds on every field.
 *
 * A list the panel could not read is never sent; its `parse_failed` diagnostic is (#2411):
 *
 *   window.postMessage({ type: 'ml-catalog-parse-failed', diagnostic: { catalog_product_id, reason, counts, ... } })
 *
 * The page hands it to `POST /promociones/catalogo-competencia/side-panel/diagnostico`, which only logs it (the page's
 * shape, never seller data: the backend rejects anything else). No answer goes back, and a failed send stays quiet.
 */
export const CAPTURE_MESSAGE = 'ml-catalog-capture';
export const CAPTURE_RESULT_MESSAGE = 'ml-catalog-capture-result';
export const PARSE_FAILED_MESSAGE = 'ml-catalog-parse-failed';

const PERMISSION = 'promos.escribir';
const MAX_COMPETITORS = 200;
const CATALOG_ID = /^MLA\d{4,15}$/;
const ITEM_ID = /^MLA\d{6,15}$/;
const CURRENCIES = new Set(['ARS', 'USD']);

const MESSAGES = {
  shape: 'La lista de vendedores no tiene el formato esperado.',
  permission: 'No tenés permiso para guardar la competencia de catálogo.',
  failed: 'No se pudo guardar la lista de vendedores.',
  // 409: the cheapest seller is more than 50% away from the base winner; the backend kept the base.
  conflict: 'La lista no coincide con los datos de MercadoLibre (precio del ganador); no se guardó.',
};

const isOptionalText = (value, max) => value == null || (typeof value === 'string' && value.length <= max);
const isOptionalBool = (value) => value == null || typeof value === 'boolean';
// ML gives the seller id as a number; the page may read it as text.
const isOptionalSellerId = (value) =>
  value == null || (Number.isSafeInteger(value) && value >= 0) || isOptionalText(value, 32);

/** One seller with only the known fields, or null when any of them is off (the backend's bounds, mirrored). */
function parseCompetitor(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const { item_id, seller_id, seller_nickname, price, currency_id = 'ARS', listing_type_id, listing_label } = raw;
  const { installments, shipping_free, is_full } = raw;
  const valid =
    typeof item_id === 'string' &&
    ITEM_ID.test(item_id) &&
    typeof price === 'number' &&
    Number.isFinite(price) &&
    price > 0 &&
    price <= 1_000_000_000 &&
    CURRENCIES.has(currency_id) &&
    isOptionalSellerId(seller_id) &&
    isOptionalText(seller_nickname, 120) &&
    isOptionalText(listing_type_id, 40) &&
    isOptionalText(listing_label, 60) &&
    (installments == null || (Number.isInteger(installments) && installments >= 0 && installments <= 72)) &&
    isOptionalBool(shipping_free) &&
    isOptionalBool(is_full);
  if (!valid) return null;
  const fields = {
    item_id,
    seller_id,
    seller_nickname,
    price,
    currency_id,
    listing_type_id,
    listing_label,
    installments,
    shipping_free,
    is_full,
  };
  return Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== undefined));
}

/** The request body of a capture message, or null when it is not one this page sends. */
export function parseCatalogCapture(data) {
  const cpid = data?.catalog_product_id;
  const list = data?.competitors;
  if (typeof cpid !== 'string' || !CATALOG_ID.test(cpid)) return null;
  if (!Array.isArray(list) || list.length === 0 || list.length > MAX_COMPETITORS) return null;
  const competitors = list.map(parseCompetitor);
  if (!competitors.every(Boolean)) return null;
  // One row per listing, and never the catalog itself as a seller (a misread page).
  const ids = competitors.map((competitor) => competitor.item_id);
  if (ids.includes(cpid) || new Set(ids).size !== ids.length) return null;
  return { catalog_product_id: cpid, competitors };
}

const reply = (data) => window.postMessage({ type: CAPTURE_RESULT_MESSAGE, ...data }, window.location.origin);

/** Listen for the side panel's catalog captures while the logged-in layout is mounted. */
export default function useSidePanelCatalogCapture() {
  const { tienePermiso } = usePermisos();
  const puedeGuardar = tienePermiso(PERMISSION);

  useEffect(() => {
    const onMessage = async (event) => {
      if (event.source !== window || event.origin !== window.location.origin) return;
      if (event.data?.type === PARSE_FAILED_MESSAGE) {
        const diagnostic = event.data.diagnostic;
        if (!diagnostic || typeof diagnostic !== 'object' || Array.isArray(diagnostic)) return;
        promocionesAPI.enviarDiagnosticoSidePanel(diagnostic).catch(() => {});
        return;
      }
      if (event.data?.type !== CAPTURE_MESSAGE) return;
      const body = parseCatalogCapture(event.data);
      if (!body) {
        reply({ catalog_product_id: null, ok: false, error: MESSAGES.shape });
        return;
      }
      const cpid = body.catalog_product_id;
      if (!puedeGuardar) {
        reply({ catalog_product_id: cpid, ok: false, error: MESSAGES.permission });
        return;
      }
      try {
        const { data } = await promocionesAPI.guardarCompetenciaSidePanel(body);
        reply({ catalog_product_id: cpid, ok: true, mlas: data?.mlas ?? [], c2_eligible: data?.c2_eligible === true });
      } catch (error) {
        const message = error?.response?.status === 409 ? MESSAGES.conflict : MESSAGES.failed;
        reply({ catalog_product_id: cpid, ok: false, error: message });
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [puedeGuardar]);
}
