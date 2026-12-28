import styles from './cells.module.css';

/** The mark of a Sin MLA product that had publications, all deleted; one that was never published has none. */
export default function AllDeletedBadge({ node }) {
  if (!node.allDeleted) return null;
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
