import { formatAmount } from '../../utils/ventasMlFormat';
import { COSTO_TP_ESTADOS } from './costosTp';
import styles from './cells.module.css';

const inPesos = (costoTp) => {
  if (costoTp.currency === 'ARS' || costoTp.costo_ars == null) return undefined;
  const rate = costoTp.tipo_cambio == null ? '' : ` (dólar $ ${formatAmount(costoTp.tipo_cambio)})`;
  return `En pesos: $ ${formatAmount(costoTp.costo_ars)}${rate}`;
};

/**
 * The Costo TP of a publication or a variation (`costo_tp`, only with "Costos TP" on and only in the TP store), in its
 * own currency; "lista GBP" under it when GBP's list cost stands in. Another store's is "—"; a TP one without cost
 * says so, never another cost in its place.
 */
export default function CostoTpCell({ costoTp }) {
  if (!costoTp) return <span className={styles.empty}>—</span>;
  if (costoTp.estado !== 'ok') {
    const { label, title } = COSTO_TP_ESTADOS[costoTp.estado] ?? COSTO_TP_ESTADOS.no_leido;
    return (
      <span className={costoTp.estado === 'sin_costo' ? styles.warnNote : styles.empty} title={title}>
        {label}
      </span>
    );
  }
  return (
    <div className={`${styles.stack} ${styles.stackEnd}`}>
      <span className={styles.amount} title={inPesos(costoTp)}>
        {costoTp.currency} {formatAmount(costoTp.amount)}
      </span>
      {costoTp.es_lista_gbp && (
        <span className={styles.warnNote} title="El producto no está en la lista TP-Link: es el costo de la lista de GBP">
          lista GBP
        </span>
      )}
    </div>
  );
}
