import { TriangleAlert } from 'lucide-react';
import { formatUnits } from '../../../utils/metricasMlFormat';
import styles from './StockAudit.module.css';

/**
 * The Auditoría's stock value (metricas-auditoria S4, owner: "Valor stock ERP … / Valor stock Full … / Valor stock
 * total … traer esas tabs en un solo tab"): ONE card with the three values over every row of the filtered audit (not
 * the page), each in USD (big) and ARS (under it), the total in the accent; the stock without cost left out and said
 * (L9), and what the values are worth at (costo SI without VAT, today's BNA dollar). The other cards of the old audit
 * are not ported. `audit` is `useMetricasAuditoria`'s.
 */
const MONEY = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const RATE = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const usd = (value) => (value == null ? '—' : `USD ${MONEY.format(value)}`);
const ars = (value) => (value == null ? '—' : `$ ${MONEY.format(value)}`);

function Value({ label, money, accent = false }) {
  return (
    <div className={`${styles.valorCell} ${accent ? styles.valorTotal : ''}`}>
      <span className={styles.label}>{label}</span>
      <span className={styles.bigValue}>{usd(money?.usd)}</span>
      <span className={styles.subValue}>{ars(money?.ars)}</span>
    </div>
  );
}

export default function AuditoriaValorStock({ audit }) {
  const { data, error, reload } = audit;
  if (error) {
    return (
      <div className={styles.error} role="alert">
        <span>No se pudo cargar la auditoría de stock.</span>
        <button type="button" className="btn-tesla outline sm" onClick={reload}>
          Reintentar
        </button>
      </div>
    );
  }
  // Nothing until an answer with its KPIs (an answer without them, as a stubbed API gives, shows nothing either).
  if (!data?.kpis) return null;
  const { kpis, tipo_cambio: rate } = data;
  const sinCosto = kpis.productos_sin_costo ?? 0;
  return (
    <section className={styles.valorCard} aria-label="Valor stock">
      <div className={styles.valorGrid}>
        <Value label="Valor stock ERP" money={kpis.erp} />
        <Value label="Valor stock Full" money={kpis.full} />
        <Value label="Valor stock total" money={kpis.total} accent />
      </div>
      {sinCosto > 0 && (
        <p className={styles.kpiNote}>
          <TriangleAlert size={12} aria-hidden="true" />
          {formatUnits(sinCosto)} {sinCosto === 1 ? 'producto' : 'productos'} sin costo: su stock no suma a estos valores
        </p>
      )}
      <p className={styles.rateLine}>
        <span>Valor a costo SI sin IVA</span>
        <span>·</span>
        <span>
          Dólar BNA de hoy <span className={styles.rate}>{rate ? `$ ${RATE.format(rate)}` : '—'}</span>
        </span>
        <span>·</span>
        <span>Las variantes no suman su stock ERP a la base; sus unidades en Full sí</span>
      </p>
    </section>
  );
}
