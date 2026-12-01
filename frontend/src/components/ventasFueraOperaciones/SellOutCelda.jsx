/**
 * The sell out of a PDF line, a document or the totals (sell-out-ventas-fuera), read the way Ventas ML shows it
 * (`utils/sellInOutOperacion`): the ARS amount, `≈` while its rate is an estimate, "a definir" while a USD sell out
 * has no rate, the USD campaigns' part under it. A line a percentage campaign skips while it has no cost says
 * "pendiente", never $ 0; a document or the totals count their pending lines.
 */
import { dinero } from '../ventasFueraPdf/formato';
import { textoSellOut, usdSellOut, PENDIENTE_TITULO } from '../../utils/ventasFueraOperaciones';
import styles from './LineasPanel.module.css';

export default function SellOutCelda({ registro }) {
  const texto = textoSellOut(registro, dinero);
  const usd = usdSellOut(registro);
  const pendientes = registro.sell_out_pendientes ?? 0;
  const pendiente = registro.sell_out_pendiente && registro.sell_out_ars == null && !registro.sell_out_estimado;
  return (
    <span className={styles.sellOut}>
      {pendiente ? <span title={PENDIENTE_TITULO}>pendiente</span> : <span>{texto}</span>}
      {usd && <span className={styles.suave}>{usd}</span>}
      {pendientes > 0 && (
        <span className={styles.suave} title={PENDIENTE_TITULO}>
          {`${pendientes} pendiente${pendientes === 1 ? '' : 's'}`}
        </span>
      )}
    </span>
  );
}
