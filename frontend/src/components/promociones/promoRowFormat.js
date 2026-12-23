import styles from './promociones.module.css';
import { resolvePromoName } from './resolvePromoName';
import { promoDisplayPrice } from './promoDisplayPrice';
import { sellInOutText } from './sellInOutMarkup';
import { COFUNDED_PROMOTION_TYPES } from './applicablePromoTypes';

/**
 * How a promotion row reads: the Publicaciones ML panel's rows (`MlaPromocionesPanel`) and Tienda's Precio Clásica
 * (`PromoActivaDetalle`) share these, so the same promotion reads the same in both (owner 21/12: "con todo el detalle
 * de la promo tal como se ve en publicaciones ml"). Rendering only, no pricing math.
 */

// Per-type badge hue so each promotion type is visually distinct (no longer
// all-blue). Types not listed (PRICE_DISCOUNT/DOD/PRICE_MATCHING_MELI_ALL)
// fall back to the neutral grey badge, like SMART_LIGHTNING (all read-only).
export const TYPE_BADGE_CLASS = {
  SELLER_CAMPAIGN: styles.badgeTypeSellerCampaign,
  DEAL: styles.badgeTypeDeal,
  SMART: styles.badgeTypeSmart,
  PRE_NEGOTIATED: styles.badgeTypePreNegotiated,
  PRICE_MATCHING: styles.badgeTypePriceMatching,
  LIGHTNING: styles.badgeTypeLightning,
  SMART_LIGHTNING: styles.badgeTypeSmartLightning,
};

// The row's markup tone, on the same thresholds as `getMarkupColor` (useProductosOffsets): none -> muted,
// negative -> danger, under 1% -> warning, else success.
export function markupToneClass(markup) {
  if (markup === null || markup === undefined) return styles.rowMarkupNone;
  if (markup < 0) return styles.rowMarkupNegative;
  if (markup < 1) return styles.rowMarkupLow;
  return styles.rowMarkupPositive;
}

export function formatPercentage(value) {
  if (value === null || value === undefined) return null;
  return `${value}%`;
}

export function formatPrice(value) {
  if (value === null || value === undefined) return 'N/A';
  return `$${Number(value).toLocaleString('es-AR')}`;
}

// Backend-computed markup on the promo's effective revenue (server-side
// pricing math). No FE computation — only rendering.
export function formatMarkup(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return 'N/A';
  return `${Number(value).toFixed(1)}%`;
}

// Formats an ISO date string as short DD/MM (locale-safe, no new deps).
// Returns null when the input isn't a parseable date.
export function formatShortDate(isoString) {
  if (!isoString) return null;
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return null;
  const day = String(date.getDate()).padStart(2, '0');
  const month = String(date.getMonth() + 1).padStart(2, '0');
  return `${day}/${month}`;
}

// Compact date range for a promo row; null when either date is missing or
// unparseable (never renders "Invalid Date" or a dash-only string).
export function formatDateRange(startDate, finishDate) {
  const start = formatShortDate(startDate);
  const finish = formatShortDate(finishDate);
  if (!start || !finish) return null;
  return `${start} – ${finish}`;
}

/** The seller / ML cost split of a co-funded promotion ("Costo vendedor: 6% · Cofinanciación ML: 4%"), or null. */
export function formatCoFundedCost(promo, coFundedTypes) {
  if (!coFundedTypes.has(promo.promotion_type)) return null;
  const sellerPct = formatPercentage(promo.payload?.seller_percentage);
  const meliPct = formatPercentage(promo.payload?.meli_percentage);
  if (!sellerPct && !meliPct) return null;
  return [sellerPct && `Costo vendedor: ${sellerPct}`, meliPct && `Cofinanciación ML: ${meliPct}`].filter(Boolean).join(' · ');
}

/** An active promotion's detail (`PromoActivaDetalle`) as text lines, for a tooltip ("Filas finas") or a one-line card. */
export function promoActivaLineas(promo) {
  const price = promoDisplayPrice(promo);
  const antes =
    promo.original_price != null && promo.original_price !== price ? ` (antes ${formatPrice(promo.original_price)})` : '';
  return [
    `Promo activa: ${[promo.promotion_type, resolvePromoName(promo)].filter(Boolean).join(' · ') || promo.promotion_id}`,
    formatDateRange(promo.start_date, promo.finish_date),
    formatCoFundedCost(promo, COFUNDED_PROMOTION_TYPES),
    `${formatPrice(price)}${antes}`,
    `Tu markup: ${formatMarkup(promo.nuestro_markup)}${sellInOutText(promo.markup_sell_in_out)}`,
  ].filter(Boolean);
}
