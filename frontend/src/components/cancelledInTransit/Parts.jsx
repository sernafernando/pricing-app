import styles from './CancelledInTransit.module.css';
import { names, when } from './format';

const NEUTRAL = 'var(--cf-text-secondary)';

export function Carrier({ carrier }) {
  if (!carrier) return <span className={styles.small}>Sin mensajería cargada</span>;
  const color = carrier.color || NEUTRAL;
  const background = carrier.color ? `${carrier.color}20` : undefined;
  return <span className={styles.carrier} style={{ background, color }}>{carrier.name}</span>;
}

export const Button = ({ primary, ...props }) => (
  <button type="button" className={`btn-tesla sm ${primary ? 'outline-subtle-primary' : 'ghost'}`} {...props} />
);

/** One parcel, to choose it among others. */
export function Summary({ parcel }) {
  const serials = parcel.products.flatMap((p) => p.serials);
  return (
    <>
      <span className={styles.line}><Carrier carrier={parcel.carrier} /><strong>Venta {parcel.sale}</strong></span>
      <span className={styles.small}>{names(parcel)}</span>
      <span className={styles.small}>
        {parcel.left_at && `Salió el ${when(parcel.left_at)} · `}envío {parcel.shipping_id}
        {serials.length > 0 && ` · serie ${serials.join(', ')}`}
      </span>
    </>
  );
}

export function Products({ parcel }) {
  if (parcel.products.length === 0) return <span className={styles.small}>Sin producto cargado</span>;
  return parcel.products.map((p, i) => (
    <span key={`${p.ean}-${i}`}>{p.name}{p.quantity > 1 && ` × ${p.quantity}`}<span className={styles.small}>EAN {p.ean}</span></span>
  ));
}

export function Serials({ parcel }) {
  const list = parcel.products.flatMap((p) => p.serials);
  if (list.length > 0) return list.map((s) => <span key={s} className={styles.serial}>{s}</span>);
  return <span className={styles.small}>{parcel.products.some((p) => p.needs_serial) ? 'No figura cuál salió' : 'No lleva serie'}</span>;
}
