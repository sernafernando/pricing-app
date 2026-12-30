import { SELL_IN_OUT_LABEL, SIN_VALOR, formatSellInOutPct, isSellInOutShown } from './sellInOutMarkup';
import styles from './promociones.module.css';

const TITLE = 'Markup con el sell out de hoy del producto';

/**
 * The backend's `markup_sell_in_out` (the promo's net with the product's sell in / sell out today,
 * the Precios tab rule) as an extra figure next to a promo markup, with the Precios tab's label
 * "c/ SO". When it is null it renders nothing, unless the backend says why (`estado`, only over the Costo TP):
 * "sin sell out" or "Pendiente".
 * No computation here, only rendering.
 */
export default function SellInOutMarkupExtra({ value, format = formatSellInOutPct, className, estado = null }) {
  const classes = [styles.sellInOutExtra, className].filter(Boolean).join(' ');
  if (!isSellInOutShown(value)) {
    const motivo = SIN_VALOR[estado];
    return motivo ? (
      <span className={classes} title={motivo.title}>
        {motivo.label}
      </span>
    ) : null;
  }
  return (
    <span className={classes} title={TITLE}>
      <span className={styles.sellInOutLabel}>{SELL_IN_OUT_LABEL}</span> {format(value)}
    </span>
  );
}
