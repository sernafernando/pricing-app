import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { cuando } from '../whatsappBandeja/formato';
import styles from './TopbarNotice.module.css';

const upTo99 = (n) => (n > 99 ? '99+' : n);

/**
 * One inbox in the top bar: its icon with the unread count, and a panel with the newest unread. Nothing unread = no
 * badge. `notice`: `{ total, shared, items, label }`; `shared` is a second count, apart from `total` and in another
 * color; `label` says both to the tooltip and the screen reader; each item: `{ id, who, text, at, to }`. `many` names
 * what is counted. `onItem(id)` opens one here instead of following its link; `onSearch` offers to look for another;
 * `children` go at the end of the panel.
 */
export default function TopbarNotice({ name, many, icon, activeClass = '', notice, arrivals, allTo, onItem = null, onSearch = null, children }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const button = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const outside = (e) => {
      if (!ref.current?.contains(e.target)) setOpen(false);
    };
    const escape = (e) => {
      if (e.key !== 'Escape') return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener('mousedown', outside);
    document.addEventListener('focusin', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('mousedown', outside);
      document.removeEventListener('focusin', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  if (!notice) return null;
  const { total, shared = 0, items } = notice;
  const any = total + shared > 0;
  const label = any ? notice.label : name;
  const close = () => setOpen(false);
  const choose = (e, item) => {
    const elsewhere = e.ctrlKey || e.metaKey || e.shiftKey || e.altKey; // another tab: the link's own
    if (elsewhere) return;
    if (onItem) {
      e.preventDefault();
      onItem(item.id);
    }
    close();
  };

  return (
    <div className={styles.container} ref={ref}>
      <button
        type="button"
        ref={button}
        className={`${styles.button} ${any ? activeClass : ''}`}
        onClick={() => setOpen((prev) => !prev)}
        aria-label={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={label}
      >
        <span key={arrivals} className={`${styles.icon} ${arrivals ? styles.arrived : ''}`}>
          {icon}
        </span>
        {total > 0 && <span className={styles.badge}>{upTo99(total)}</span>}
        {shared > 0 && <span className={`${styles.badge} ${styles.shared}`}>{upTo99(shared)}</span>}
      </button>
      {open && (
        <div className={styles.panel} role="dialog" aria-label={`${name} sin leer`}>
          <h3 className={styles.title}>{name}</h3>
          {!any || items.length === 0 ? (
            // The count can come before the list (Mail asks for them apart).
            <p className={styles.empty}>{any ? 'Cargando los últimos…' : `No tenés ${many} sin leer.`}</p>
          ) : (
            <ul className={styles.list}>
              {items.map((item) => (
                <li key={item.id}>
                  <Link className={styles.item} to={item.to} onClick={(e) => choose(e, item)}>
                    <span className={styles.top}>
                      <span className={styles.who}>{item.who}</span>
                      <time className={styles.time} dateTime={item.at ?? undefined}>
                        {cuando(item.at)}
                      </time>
                    </span>
                    <span className={styles.text}>{item.text}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
          <div className={styles.foot}>
            {onSearch && (
              <button
                type="button"
                className={styles.all}
                onClick={() => {
                  onSearch();
                  close();
                }}
              >
                Buscar un chat
              </button>
            )}
            <Link className={styles.all} to={allTo} onClick={close}>
              {onSearch ? 'Bandeja completa' : 'Ver todo'}
            </Link>
          </div>
          {children}
        </div>
      )}
    </div>
  );
}
