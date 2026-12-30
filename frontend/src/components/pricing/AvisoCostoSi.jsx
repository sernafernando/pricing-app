import { useCostosTp } from '../publicacionesMl/costosTp';
import styles from './SobreCosto.module.css';

/** With "Costos TP" on, said where something is still saved over the costo SI; elsewhere (Productos, Tienda), nothing. */
export default function AvisoCostoSi() {
  if (!useCostosTp()) return null;
  return <p className={styles.sobreSi}>Aunque esté tildado «Costos TP», acá se calcula y se guarda s/ Costo SI.</p>;
}
