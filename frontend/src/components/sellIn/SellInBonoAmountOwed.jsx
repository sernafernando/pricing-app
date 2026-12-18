import { formatEntero, formatMonto } from './sellInFormat';
import styles from './SellInBonoAmountOwed.module.css';

const STOCK_LABEL = 'Stock en depósito al inicio (informativo, no se cobra)';

/** A money cell: `−` prefix when the part subtracts (credit notes), `—` when there is no value. */
function money(value, currency, negative) {
  if (value === null || value === undefined || value === '') return '—';
  const text = formatMonto(value, currency);
  return negative && Number(value) !== 0 ? `−${text}` : text;
}

/** The rows of one part: one per product currency, then the ARS total. Currencies are never added. */
function partRows(part, negative) {
  const rows = (part?.by_currency ?? []).map((row) => ({ key: row.currency, label: row.currency, currency: row.currency, row }));
  if (part?.ars && (rows.length > 0 || part.ars.units > 0)) {
    rows.push({ key: 'total-ars', label: 'En pesos', currency: 'ARS', row: part.ars });
  }
  return rows.map((r) => ({ ...r, negative }));
}

function PartBody({ title, part, negative = false, emphasis = false, informative = false }) {
  const rows = partRows(part, negative);
  const className = [emphasis ? styles.net : '', informative ? styles.informative : ''].filter(Boolean).join(' ');
  if (rows.length === 0) {
    return (
      <tbody className={className}>
        <tr>
          <th scope="row" className={styles.concept}>
            {title}
          </th>
          <td className={styles.currency}>—</td>
          <td className={styles.num}>—</td>
          <td className={styles.num}>—</td>
          <td className={styles.num}>—</td>
        </tr>
      </tbody>
    );
  }
  return (
    <tbody className={className}>
      {rows.map((r, index) => (
        <tr key={r.key}>
            {index === 0 && (
              <th scope="rowgroup" rowSpan={rows.length} className={styles.concept}>
                {title}
              </th>
            )}
            <td className={styles.currency} title={r.currency === 'ARS' ? 'Cada factura a su propio tipo de cambio' : undefined}>{r.label}</td>
            <td className={styles.num}>{formatEntero(r.row.units)}</td>
            <td className={styles.num}>{money(r.row.purchased, r.currency, r.negative)}</td>
            <td className={styles.num}>{money(r.row.owed, r.currency, r.negative)}</td>
        </tr>
      ))}
    </tbody>
  );
}

/**
 * Purchased total and amount owed of a cost bonus (sell in "monto a cobrar", S1-S3): the period's invoices, the
 * supplier credit notes that subtract, the net owed, and apart the stock on hand on day one, which is informative
 * and never added. Each part lists one row per product currency and the ARS total; currencies are never summed.
 */
export default function SellInBonoAmountOwed({ amountOwed }) {
  if (!amountOwed) return null;
  return (
    <div className={styles.scroller}>
      <table className={styles.table} aria-label="Monto a cobrar del bono">
        <thead>
          <tr>
            <th>
              <span className={styles.srOnly}>Concepto</span>
            </th>
            <th>Moneda</th>
            <th>Unidades</th>
            <th>Total comprado</th>
            <th>Monto a cobrar</th>
          </tr>
        </thead>
        <PartBody title="Facturas del período" part={amountOwed.invoices} />
        <PartBody title="Notas de crédito" part={amountOwed.credit_notes} negative />
        <PartBody title="A cobrar" part={amountOwed.net} emphasis />
        <PartBody title={STOCK_LABEL} part={amountOwed.stock_on_hand} informative />
      </table>
    </div>
  );
}
