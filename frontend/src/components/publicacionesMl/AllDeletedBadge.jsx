import styles from './cells.module.css';

/** The mark of a product that had publications, all deleted; one that was never published has none. Shared
 * by Publicaciones ML, Productos, Tienda and Items sin MLA. */
export default function AllDeletedBadge({ allDeleted }) {
  if (!allDeleted) return null;
  return (
    <span
      className={styles.chip}
      data-tone="danger"
      title="Tuvo publicaciones, pero en Mercado Libre no queda ninguna: todas están borradas. Hay que publicarlo de nuevo."
    >
      Publicaciones borradas
    </span>
  );
}
