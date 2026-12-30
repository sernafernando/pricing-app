import { formatSignedMoney } from '../../utils/ventasMlTone';
import { formatAmount } from '../../utils/ventasMlFormat';
import { tpPeriodNotes } from '../../utils/metricasMlTp';
import styles from './tpCostCells.module.css';

const unitAmount = (value, currency) => `${currency === 'ARS' ? '$' : currency} ${formatAmount(value)}`;

function unitTitle(unit) {
  return [
    unit.gbp_list ? 'No está en la lista TP: es el costo de lista de GBP' : 'Costo de hoy en la lista TP',
    unit.moneda !== 'ARS' && `En pesos: $ ${formatAmount(unit.costo_ars)} (TC ${unit.tipo_cambio})`,
  ]
    .filter(Boolean)
    .join('\n');
}

/** The product's unit TP cost today (`rows[].tp_cost.unit`), in the currency it is loaded in. A dash for a row with no
 * product, or when it could not be read or may not be seen: "sin costo TP" is said only when that is known. */
export function TpCostUnitCell({ figures }) {
  const unit = figures?.unit;
  if (!unit) return <span className={styles.muted}>{figures?.unit_read ? 'sin costo TP' : '—'}</span>;
  if (unit.costo == null) return <span className={styles.muted}>—</span>;
  return (
    <span className={styles.cell} title={unitTitle(unit)}>
      <span className={styles.money} data-money>
        {unitAmount(unit.costo, unit.moneda)}
      </span>
      {unit.gbp_list && <span className={styles.note}>lista GBP</span>}
    </span>
  );
}

/** The TP cost of the row's sales in the TP store (`rows[].tp_cost.period`), what the markup takes for them, saying how
 * many of the row's units those are when they are not all, and how many of its sales have no TP cost. */
export function TpCostPeriodCell({ row }) {
  const { units, period } = row.tp_cost ?? {};
  if (!units) {
    return (
      <span className={styles.muted} title={units === 0 ? 'Sin ventas de la tienda TP-Link en el período' : undefined}>
        —
      </span>
    );
  }
  return (
    <span className={styles.cell}>
      {period == null ? (
        <span className={styles.muted}>sin costo TP</span>
      ) : (
        <span className={styles.money} data-money>
          {formatSignedMoney(period)}
        </span>
      )}
      {tpPeriodNotes(row).map((note) => (
        <span key={note} className={styles.note}>
          {note}
        </span>
      ))}
    </span>
  );
}
