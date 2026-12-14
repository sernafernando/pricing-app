/**
 * The Auditoría de stock's Rotación figures (rotacion S2, auditoria-ventas-erp-full L2), shared with Métricas ML's
 * rotation columns (metricas-rotacion L1): Días de cobertura and Rotación (veces) of a product's `ventas` (the backend's
 * `stock_audit.rotation_out`), with the formula and its numbers in the tooltip. One place, so both screens read alike.
 */
import { formatRatio, formatUnits } from '../../../utils/metricasMlFormat';
import cellStyles from '../../publicacionesMl/cells.module.css';
import styles from './rotationCells.module.css';

const dash = <span className={cellStyles.empty}>—</span>;

const STOCK_UNITS = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 1 });

// The Rotación group is the whole product's whatever the filter (L2): every figure's tooltip says so.
export const WHOLE_PRODUCT = 'del producto completo, sin filtros';
// What each figure is (auditoria-ventas-erp-full L2): its header's tooltip, the formula `stock_audit` computes.
export const COVERAGE_HINT =
  'Días que alcanza el stock al ritmo de venta de los últimos 30 días: stock ÷ (vendidas en 30 días ÷ 30). ∞: hay stock y no hubo ventas.';
export const ROTATION_HINT =
  'Veces que se vendió el stock en 30 días: vendidas en 30 días ÷ stock promedio de los días con foto del stock (sin fotos, el stock actual).';
const COUNT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });

/* `ventana` (optional): another screen's note of the window, added to each tooltip (Métricas ML: not its period). */

/** Días de cobertura (rotacion S2): the stock now at the last 30 days' pace; "∞" with stock and no sale (L1 Q2). */
export function CoverageCell({ ventas, ventana }) {
  const known = ventas?.stock_actual != null && ventas?.vendidas_30d != null;
  if (ventas?.cobertura_infinita) {
    const title = known
      ? `${COUNT.format(ventas.stock_actual)} en stock y ninguna venta en 30 días: no se agota al ritmo actual, ${WHOLE_PRODUCT}`
      : `Con stock y sin ventas en 30 días, ${WHOLE_PRODUCT}`;
    return (
      <span className={`${styles.rotationFigure} ${styles.infinite}`} aria-label="Días de cobertura" title={ventana ? `${title}, ${ventana}` : title}>
        ∞
      </span>
    );
  }
  if (ventas?.dias_cobertura == null) return dash;
  const days = Math.round(ventas.dias_cobertura);
  // A month is 30 days, the formula's own window.
  const title = known
    ? `Días que alcanza el stock al ritmo de venta de 30 días: ${COUNT.format(ventas.stock_actual)} ÷ (${COUNT.format(ventas.vendidas_30d)} ÷ 30) = ${COUNT.format(days)} días (≈ ${COUNT.format(Math.round(days / 30))} ${Math.round(days / 30) === 1 ? 'mes' : 'meses'}), ${WHOLE_PRODUCT}`
    : `Ventas 30D, ${WHOLE_PRODUCT}`;
  return (
    <span className={styles.rotationFigure} aria-label="Días de cobertura" title={ventana ? `${title}, ${ventana}` : title}>
      {`${formatUnits(days)} d`}
    </span>
  );
}

/** Rotación (veces): units sold in 30 days over the average stock of the days photographed; with no photo yet the
 * stock now stands in, marked "≈" (L1). The tooltip says which. */
export function RotationCell({ ventas, ventana }) {
  if (ventas?.rotacion == null) return dash;
  const days = ventas.stock_promedio_dias;
  const stock = `${STOCK_UNITS.format(ventas.stock_promedio)} u.`;
  const approximate = !days;
  const sold = ventas.vendidas_30d;
  let title;
  if (sold == null) {
    title = approximate
      ? `Aproximado: sobre el stock actual (${stock}), todavía no hay fotos diarias del stock, ${WHOLE_PRODUCT}`
      : `Ventas 30D sobre el stock promedio de ${formatUnits(days)} ${days === 1 ? 'día' : 'días'} (${stock}), ${WHOLE_PRODUCT}`;
  } else {
    const base = approximate
      ? `${STOCK_UNITS.format(ventas.stock_promedio)} de stock actual (aproximado: todavía no hay fotos diarias del stock)`
      : `${STOCK_UNITS.format(ventas.stock_promedio)} de stock promedio (${formatUnits(days)} ${days === 1 ? 'día' : 'días'})`;
    title = `Veces que se vendió el stock en 30 días: ${COUNT.format(sold)} vendidas ÷ ${base} = ${formatRatio(ventas.rotacion)}, ${WHOLE_PRODUCT}`;
  }
  return (
    <span className={styles.rotationFigure} aria-label="Rotación (veces)" title={ventana ? `${title}, ${ventana}` : title}>
      {`${approximate ? '≈ ' : ''}${formatRatio(ventas.rotacion)}×/30d`}
    </span>
  );
}
