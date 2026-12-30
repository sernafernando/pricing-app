import { markupSobre, useCostosTp } from '../costosTp';
import styles from './panel.module.css';

/** With "Costos TP" on, the cost the markups under it are over (`costoTp`: the publication's `costo_tp`); else nothing. */
export default function MarkupSobreNote({ costoTp }) {
  const sobre = markupSobre(useCostosTp(), costoTp);
  if (!sobre) return null;
  const sinCosto = costoTp?.estado === 'sin_costo' ? ': el producto no tiene costo TP' : '';
  return (
    <p className={`${styles.note} ${styles.sobreNote}`}>
      Markups {sobre}
      {sinCosto}
    </p>
  );
}
