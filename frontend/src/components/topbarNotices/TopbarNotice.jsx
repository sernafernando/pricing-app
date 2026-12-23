import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { cuando } from '../whatsappBandeja/formato';
import styles from './TopbarNotice.module.css';

/**
 * One inbox in the top bar: its icon with the unread count, and a panel with the newest unread. Nothing unread = no
 * badge. `one` / `many` name what is counted ("3 mails sin leer"); each item: `{ id, who, text, at, to }`.
 */
export default function TopbarNotice({ name, one, many, icon, activeClass = '', notice, arrivals, allTo }) {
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
  const { total, items } = notice;
  const label = total > 0 ? `${total} ${total === 1 ? one : many} sin leer` : name;
  const close = () => setOpen(false);

  return (
    <div className={styles.container} ref={ref}>
      <button
        type="button"
        ref={button}
        className={`${styles.button} ${total > 0 ? activeClass : ''}`}
        onClick={() => setOpen((prev) => !prev)}
        aria-label={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={label}
      >
        <span key={arrivals} className={`${styles.icon} ${arrivals ? styles.arrived : ''}`}>
          {icon}
        </span>
        {total > 0 && <span className={styles.badge}>{total > 99 ? '99+' : total}</span>}
      </button>
      {open && (
        <div className={styles.panel} role="dialog" aria-label={`${name} sin leer`}>
          <h3 className={styles.title}>{name}</h3>
          {items.length === 0 ? (
            <p className={styles.empty}>No tenés {many} sin leer.</p>
          ) : (
            <ul className={styles.list}>
              {items.map((item) => (
                <li key={item.id}>
                  <Link className={styles.item} to={item.to} onClick={close}>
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
          <Link className={styles.all} to={allTo} onClick={close}>
            Ver todo
          </Link>
        </div>
      )}
    </div>
  );
}
