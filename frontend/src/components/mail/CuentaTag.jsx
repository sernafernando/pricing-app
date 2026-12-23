import { etiquetaVinculo } from './formato';
import styles from './Mail.module.css';

// The account a mail is linked to: a square in the kind's color and the name ("Cliente: …" for screen readers).
export default function CuentaTag({ vinculo }) {
  if (!vinculo) return null;
  const etiqueta = etiquetaVinculo(vinculo);
  return (
    <span className={styles.tag} role="img" aria-label={etiqueta} title={etiqueta}>
      <span className={vinculo.tipo === 'cliente' ? styles.tipoCliente : styles.tipoProveedor} aria-hidden="true" />
      <span aria-hidden="true">{vinculo.nombre || `#${vinculo.id}`}</span>
    </span>
  );
}
