import { COSTO_TP_ESTADOS } from '../publicacionesMl/costosTp';
import styles from './SobreCosto.module.css';

/**
 * "Calcular con": the cost a price is set over, costo SI or Costo TP ("Costos TP" of Publicaciones ML on). A product
 * without a Costo TP keeps the option in sight, off, and says that no other cost takes its place.
 *
 * @param {object} props
 * @param {'si' | 'tp'} props.value
 * @param {(value: 'si' | 'tp') => void} props.onChange
 * @param {string} props.estado The Costo TP's state (`costo_tp.estado`).
 * @param {import('react').ReactNode} props.si The costo SI's figures.
 * @param {import('react').ReactNode} props.tp The Costo TP's.
 */
export default function ElegirCosto({ value, onChange, estado, si, tp, disabled }) {
  const conTp = estado === 'ok';
  const opciones = [
    { id: 'si', label: 'Costo SI', figures: si },
    { id: 'tp', label: 'Costo TP', figures: tp, off: !conTp },
  ];
  return (
    <div className={styles.elegir}>
      <span className={styles.titulo} id="calcular-con">
        Calcular con
      </span>
      <div className={styles.opciones} role="radiogroup" aria-labelledby="calcular-con">
        {opciones.map(({ id, label, figures, off }) => (
          <label key={id} className={styles.opcion} data-checked={value === id ? '' : undefined} data-off={off ? '' : undefined}>
            <input type="radio" name="calcular-con" checked={value === id} disabled={disabled || off} onChange={() => onChange(id)} />
            <span className={styles.nombre}>{label}</span>
            <span className={styles.cifras}>{figures}</span>
          </label>
        ))}
      </div>
      {!conTp && (
        <p className={styles.sinCosto}>
          {(COSTO_TP_ESTADOS[estado] ?? COSTO_TP_ESTADOS.no_leido).title}. No se usa otro costo en su lugar.
        </p>
      )}
    </div>
  );
}
