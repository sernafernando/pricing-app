import AllDeletedBadge from './AllDeletedBadge';
import styles from './cells.module.css';

/** The mark of a product row with no publication: the ones it had are deleted, or it has none. `node` as
 * `useProductRows` reads it; "Sin producto" is not a product. */
export default function UnpublishedBadge({ node }) {
  if (node.withoutProduct || node.count > 0) return null;
  if (node.allDeleted) return <AllDeletedBadge allDeleted />;
  return (
    <span className={styles.chip} data-tone="warning" title="Este producto no tiene ninguna publicación en Mercado Libre.">
      Sin publicaciones
    </span>
  );
}
