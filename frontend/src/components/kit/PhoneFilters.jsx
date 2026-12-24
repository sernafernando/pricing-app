import { useState } from 'react';
import { SlidersHorizontal } from 'lucide-react';
import PhoneSheet from '../publicacionesMl/mobile/PhoneSheet';
import styles from './PhoneFilters.module.css';

/** The "Filtros" button of a phone screen, with how many filters are set. */
export function PhoneFiltersButton({ count, onClick }) {
  return (
    <button type="button" className={styles.open} aria-haspopup="dialog" onClick={onClick}>
      <SlidersHorizontal size={16} aria-hidden="true" />
      Filtros
      {count > 0 && <span className={styles.count}>{count}</span>}
    </button>
  );
}

/**
 * A page's filters on a phone: a "Filtros" button that opens them in a bottom sheet, so the list is not screens below
 * them. The page renders it only on a phone and keeps its own bar on a computer.
 *
 * @param {object} props
 * @param {number} props.count How many of the sheet's filters are set, shown on the button.
 * @param {string} props.done The button that closes the sheet and shows the list ("Ver 12 ventas").
 * @param {import('react').ReactNode} props.children The filters.
 */
export default function PhoneFilters({ count, done, children }) {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  return (
    <>
      <PhoneFiltersButton count={count} onClick={() => setOpen(true)} />
      <PhoneSheet
        open={open}
        title="Filtros"
        onClose={close}
        footer={
          <button type="button" className={styles.done} onClick={close}>
            {done}
          </button>
        }
      >
        {children}
      </PhoneSheet>
    </>
  );
}
