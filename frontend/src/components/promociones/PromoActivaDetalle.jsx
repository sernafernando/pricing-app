import { resolvePromoName } from './resolvePromoName';
import { promoDisplayPrice } from './promoDisplayPrice';
import SellInOutMarkupExtra from './SellInOutMarkupExtra';
import { sellInOutText } from './sellInOutMarkup';
import { COFUNDED_PROMOTION_TYPES } from './applicablePromoTypes';
import {
  TYPE_BADGE_CLASS,
  formatCoFundedCost,
  formatDateRange,
  formatMarkup,
  formatPrice,
  markupToneClass,
} from './promoRowFormat';
import styles from './promociones.module.css';

/**
 * A promotion active now, read only, with the detail the Publicaciones ML panel's "Activa ahora" row shows: its type
 * and "Aplicada" badges, name, dates, the co-funded cost split, the price (the struck price before it) and "Tu markup"
 * with its c/ SO. The same formatters as the panel row (`promoRowFormat`), stacked for a narrow cell. Tienda's Precio
 * Clásica shows the promotions of the Clásica publication with it (owner 21/12).
 */
export default function PromoActivaDetalle({ promo }) {
  const price = promoDisplayPrice(promo);
  const dateRange = formatDateRange(promo.start_date, promo.finish_date);
  const coFundedCost = formatCoFundedCost(promo, COFUNDED_PROMOTION_TYPES);
  return (
    <div className={styles.promoActiva} data-rol="promo-clasica">
      <span className={styles.promoTypeCell}>
        <span className={`${styles.badge} ${TYPE_BADGE_CLASS[promo.promotion_type] || styles.badgeTypeNeutral}`}>
          {promo.promotion_type || 'N/A'}
        </span>
        <span className={`${styles.badge} ${styles.badgeApplied}`}>Aplicada</span>
      </span>
      <span className={styles.promoMain}>
        <span className={styles.promoName}>{resolvePromoName(promo) || promo.promotion_type || promo.promotion_id}</span>
        {dateRange && <span className={styles.promoDates}>{dateRange}</span>}
        {coFundedCost && <span className={styles.promoSmartCost}>{coFundedCost}</span>}
      </span>
      <span className={styles.promoPrice}>
        <span>{formatPrice(price)}</span>
        {promo.original_price != null && promo.original_price !== price && (
          <s className={styles.promoOriginalPrice}>{formatPrice(promo.original_price)}</s>
        )}
      </span>
      <span className={`${styles.promoMarkup} ${markupToneClass(promo.nuestro_markup)}`}>
        <span className={styles.markupLabel}>Tu markup: </span>
        {formatMarkup(promo.nuestro_markup)}
        <SellInOutMarkupExtra value={promo.markup_sell_in_out} />
      </span>
    </div>
  );
}

/** The same detail as text lines, for a tooltip ("Filas finas") or a one-line card. */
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
