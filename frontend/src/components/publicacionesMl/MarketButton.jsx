import { TrendingUp } from 'lucide-react';
import styles from './cells.module.css';

/**
 * The list's Mercado button (Nubimetrics, handoffs/nubimetrics-plan.md PR4): opens the market of one product in a
 * modal. `producto` is what the row knows of it (code, name, brand); the modal reads the rest from the master.
 */
export default function MarketButton({ itemId, producto = {}, onOpenMarket }) {
  const label = producto.nombre ? `Ver el mercado de ${producto.nombre}` : `Ver el mercado del producto ${itemId}`;
  return (
    <button
      type="button"
      className={styles.calculate}
      aria-label={label}
      title={label}
      onClick={() => onOpenMarket({ itemId, producto })}
    >
      <TrendingUp size={14} aria-hidden="true" />
    </button>
  );
}
