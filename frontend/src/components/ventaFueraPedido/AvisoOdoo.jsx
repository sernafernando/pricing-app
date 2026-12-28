import styles from './AvisoOdoo.module.css';

/** What a customer or product says while it is not in Odoo; nothing when it is. */
export default function AvisoOdoo({ aviso }) {
  return (
    <span aria-live="polite" className={aviso?.demorado ? styles.demorado : styles.pasando}>
      {aviso?.texto}
    </span>
  );
}
