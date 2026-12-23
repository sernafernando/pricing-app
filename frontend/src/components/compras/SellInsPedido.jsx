import { AlertTriangle } from 'lucide-react';
import { formatMoneda } from './_shared/formatMoneda';
import styles from './SellInsPedido.module.css';

const MOTIVO_REVISION = {
  collected: 'ya cobrado',
  other_orders: 'también cubre otro pedido vigente',
};

/** What a sell in gives on this order; an invoice bonus with nothing generated yet reads as it was loaded. */
export function montoDeSellIn({ amount, value, mode, currency }) {
  if (amount != null) return formatMoneda(amount, currency);
  if (value == null) return 'sin monto todavía';
  if (mode === 'porcentaje') return `${Number(value).toLocaleString('es-AR')} %`;
  return mode === 'por_unidad' ? `${formatMoneda(value, currency)} por unidad` : formatMoneda(value, currency);
}

function Lista({ titulo, detalle, sellIns }) {
  return (
    <section className={styles.bloque}>
      <p className={styles.titulo}>
        <AlertTriangle size={14} aria-hidden /> {titulo}
      </p>
      {detalle && <p className={styles.detalle}>{detalle}</p>}
      <ul className={styles.lista}>
        {sellIns.map((s) => (
          <li key={`${s.kind}-${s.id}`} className={styles.item}>
            <span>
              {s.tactical_name ? `${s.tactical_name} · ${s.description}` : s.description}
              {s.review_reason && <em className={styles.motivo}> ({MOTIVO_REVISION[s.review_reason] ?? 'a revisar'})</em>}
            </span>
            <strong className={styles.monto}>{montoDeSellIn(s)}</strong>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The sell ins of a purchase order (`sell_ins` of its detail). Before cancelling or rejecting it, which ones are voided
 * and which are left to review; with `anulado`, the order is already out and only what is left to review shows.
 */
export default function SellInsPedido({ sellIns = [], anulado = false }) {
  const aRevisar = anulado ? sellIns : sellIns.filter((s) => s.review_reason);
  const seAnulan = anulado ? [] : sellIns.filter((s) => !s.review_reason);
  if (!sellIns.length) return null;
  return (
    <div className={styles.contenedor}>
      {seAnulan.length > 0 && (
        <Lista
          titulo={seAnulan.length === 1 ? 'Se va a anular 1 sell in' : `Se van a anular ${seAnulan.length} sell in`}
          detalle="Si el pedido se reabre, hay que cargarlos de nuevo."
          sellIns={seAnulan}
        />
      )}
      {aRevisar.length > 0 && (
        <Lista
          titulo={anulado ? 'Sell in a revisar' : 'No se anulan, quedan a revisar'}
          detalle={anulado ? 'El pedido no está vigente y conserva este sell in.' : null}
          sellIns={aRevisar}
        />
      )}
    </div>
  );
}
