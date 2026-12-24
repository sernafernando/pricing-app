import useIsPhone from '../../hooks/useIsPhone';
import PhoneFilters from './PhoneFilters';
import styles from './PageFilters.module.css';

/**
 * The part of a page's filter bar that waits behind a "Filtros" button on a phone. On a computer it adds nothing: the
 * filters stay in the page's own bar.
 *
 * @param {object} props As `PhoneFilters`.
 */
export default function PageFilters({ count, done, children }) {
  if (!useIsPhone()) return children;
  return (
    <PhoneFilters count={count} done={done}>
      <div className={styles.filters}>{children}</div>
    </PhoneFilters>
  );
}
