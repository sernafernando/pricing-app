/** Whether the period has coupons to tell: something the brands pay or something on us. */
export const hasCoupons = (cupones) => cupones?.cupon_aportes > 0 || cupones?.a_cargo_nuestro > 0;

/** The period's coupons, as the viewer may see them: `cupones`, or `cupones_tp` for a `tplink.solo` user. */
export const couponsOf = (kpis, canSeeMargin) =>
  [kpis?.cupones, kpis?.cupones_tp].find((cupones) => canSeeMargin && hasCoupons(cupones)) ?? null;

const NO_CONTRIBUTIONS = 'Sin aportes de cupón';

/**
 * Which of its figures a margin card shows big and which go small underneath (owner 30/12: "tendría que estar primero el
 * markup con SO y Cupones"): with coupons in the period, the one that adds the sell out and the coupons' aportes; else
 * the one with sell out; else the plain one, alone. `mark` always says what the big one adds. Without a sell out the
 * coupons' figure goes first only when somebody pays an aporte: else it is the plain one. The plain figure is never
 * "sin cupones": the coupon is already taken off it. `sellOut`: whether the period has any, the same for every card, so
 * a markup that cannot be told c/ SO never changes what the one with coupons says it adds.
 */
export function headlineOf({ plain, sellOut = false, withSellOut = null, withCoupons = null, hasAportes = false }) {
  if (withCoupons != null && (sellOut || hasAportes)) {
    return {
      value: withCoupons,
      mark: sellOut ? 'c/ SO y cupones' : 'c/ cupones',
      coupons: true,
      withSellOut,
      plain: { label: sellOut ? 'Sin SO' : NO_CONTRIBUTIONS, value: plain },
    };
  }
  if (withSellOut != null) return { value: withSellOut, mark: 'c/ SO', plain: { label: 'Sin SO', value: plain } };
  return { value: plain, mark: null, plain: null };
}

/** The headline of Total Gauss, of the markup and of Total TP ("Total" for `tplink.solo`), from the board's `kpis`. */
export function kpiHeadlines(kpis, canSeeMargin) {
  const sell = canSeeMargin ? kpis.sell_in_out : null;
  const cupones = couponsOf(kpis, canSeeMargin);
  const adds = { sellOut: sell?.total_gauss != null, hasAportes: cupones?.cupon_aportes > 0 };
  return {
    cupones,
    total: headlineOf({ plain: kpis.total_gauss?.value, withSellOut: sell?.total_gauss, withCoupons: cupones?.total_gauss, ...adds }),
    markup: headlineOf({ plain: kpis.markup?.value, withSellOut: sell?.markup_pct, withCoupons: cupones?.markup_pct, ...adds }),
    // Its own aportes: only the TP store's sales'. The backend sends the figure when there are any.
    totalTp: headlineOf({ plain: kpis.total_tp?.value, withCoupons: kpis.total_tp?.con_cupones, hasAportes: true }),
  };
}
