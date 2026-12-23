import styles from './StockOcChip.module.css';

const formatUnidades = (value) => Number(value).toLocaleString('es-AR', { maximumFractionDigits: 2 });

/**
 * Units still pending on open purchase orders (`oc_pendiente`), shown apart from the stock as a green
 * "+N en OC" chip: what is coming in, never added to the stock figure itself. Nothing when there are none.
 */
export default function StockOcChip({ ocPendiente }) {
  if (!(Number(ocPendiente) > 0)) return null;
  const unidades = formatUnidades(ocPendiente);
  const descripcion = `${unidades} unidades pendientes de ingresar por orden de compra abierta`;
  return (
    <span className={styles.chip} role="img" title={descripcion} aria-label={descripcion}>
      +{unidades} en OC
    </span>
  );
}

/** A stock figure as the screen shows it, with its open purchase orders beside it. */
export function StockConOc({ stock, ocPendiente }) {
  if (!(Number(ocPendiente) > 0)) return stock;
  return (
    <span className={styles.wrap}>
      <span>{stock}</span>
      <StockOcChip ocPendiente={ocPendiente} />
    </span>
  );
}
