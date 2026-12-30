import { Boxes, Coins, Package, PackageX, PieChart, TriangleAlert, Wallet } from 'lucide-react';
import { formatUnits } from '../../../utils/metricasMlFormat';
import { Card, Split } from '../MetricasKpiStrip';
import strip from '../MetricasKpiStrip.module.css';
import styles from './StockAudit.module.css';

/**
 * The Auditoría de stock KPIs (auditoria-stock S7, approved mock v2), over every row of the filtered audit, not the
 * page, drawn with the Métricas strip's own cards: stock value ERP / Full / Total (USD big, ARS under it; Total in
 * the accent), units, products with stock and no active publication (count and value), products with stock with /
 * without an applied promotion ('—' while the promotions database does not answer). Each card can be hidden
 * (`isVisible`, the page's "Indicadores" picker). The stock without cost is left out of the values and said (L9), and
 * what the values are worth at (costo SI without VAT, today's BNA dollar). `audit` is `useMetricasAuditoria`'s.
 */
const MONEY = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const RATE = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const usd = (value) => (value == null ? '—' : `USD ${MONEY.format(value)}`);
const ars = (value) => (value == null ? '—' : `$ ${MONEY.format(value)}`);
const count = (value) => (value == null ? '—' : formatUnits(value));

function ValueCard({ label, icon, money, accent = false }) {
  return (
    <Card label={label} icon={icon}>
      <div className={strip.valueRow}>
        <span className={`${strip.value} ${accent ? strip.accent : ''}`} data-money data-kpi-value>
          {usd(money?.usd)}
        </span>
      </div>
      <span className={strip.subtitle} data-money>
        {ars(money?.ars)}
      </span>
    </Card>
  );
}

export default function AuditoriaValorStock({ audit, isVisible = () => true }) {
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
  const sinActiva = kpis.valor_sin_publicacion_activa ?? {};
  // L9: rows with stock without cost; the backend leaves their stock out of the values, the note says so.
  const sinCosto = kpis.productos_sin_costo ?? 0;
  const values = [
    isVisible('valor_erp') && <ValueCard key="valor_erp" label="Valor stock ERP" icon={Wallet} money={kpis.erp} />,
    isVisible('valor_full') && <ValueCard key="valor_full" label="Valor stock Full" icon={Package} money={kpis.full} />,
    isVisible('valor_total') && <ValueCard key="valor_total" label="Valor stock total" icon={Coins} money={kpis.total} accent />,
  ].filter(Boolean);
  const cards = [
    ...values,
    isVisible('unidades') && (
      <Card key="unidades" label="Unidades" icon={Boxes}>
        <Split
          lines={[
            ['ERP', count(kpis.erp?.unidades)],
            ['Full', count(kpis.full?.unidades)],
            ['Total', count(kpis.total?.unidades)],
          ]}
        />
      </Card>
    ),
    isVisible('sin_publicacion_activa') && (
      <Card key="sin_publicacion_activa" label="Con stock sin publicación activa" icon={PackageX}>
        <div className={strip.valueRow}>
          <span className={strip.value} data-kpi-value>
            {count(kpis.productos_sin_publicacion_activa)}
          </span>
          <span className={strip.subtitle}>productos</span>
        </div>
        <span className={strip.subtitle} data-money>
          {usd(sinActiva.usd)} · {ars(sinActiva.ars)}
        </span>
      </Card>
    ),
    isVisible('promo') && (
      <Card key="promo" label="Productos con stock" icon={PieChart}>
        <Split
          lines={[
            ['Con promo aplicada', count(kpis.productos_con_promo_aplicada)],
            ['Sin promo aplicada', count(kpis.productos_sin_promo_aplicada)],
            ['Total', count(kpis.productos)],
          ]}
        />
      </Card>
    ),
  ].filter(Boolean);
  if (cards.length === 0) return null;
  return (
    <div>
      <section className={strip.cards} aria-label="Indicadores de la auditoría de stock" style={{ '--kpi-count': cards.length, '--kpi-half': Math.ceil(cards.length / 2) }}>
        {cards}
      </section>
      {values.length > 0 && sinCosto > 0 && (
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
    </div>
  );
}
