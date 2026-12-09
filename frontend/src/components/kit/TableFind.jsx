/**
 * TableFind (buscar-en-tabla): the in-table find bar of a list that pages or loads in parts. Closed, one button
 * ("Buscar en la tabla", also Ctrl+F); open, the box with "n de N" and previous / next / close. All its state is
 * `useTableFind`'s (pass its result as `find`); the page moves to the match and its table marks the row.
 */
import { useEffect } from 'react';
import { ChevronDown, ChevronUp, Search, TextSearch, X } from 'lucide-react';
import styles from './TableFind.module.css';

function counterOf(find) {
  if (find.status === 'loading') return { label: 'Buscando…' };
  if (find.status === 'error') return { label: 'No se pudo buscar', tone: 'error' };
  if (find.status !== 'done') return null;
  if (find.total === 0) return { label: 'Sin coincidencias', tone: 'empty' };
  const at = (find.position + 1).toLocaleString('es-AR');
  if (find.total <= find.listed) return { label: `${at} de ${find.total.toLocaleString('es-AR')}` };
  // Capped: say it on the counter itself, not only in its tooltip.
  return {
    label: `${at} de ${find.listed.toLocaleString('es-AR')} (de ${find.total.toLocaleString('es-AR')})`,
    title: `Se recorren las primeras ${find.listed.toLocaleString('es-AR')}: escribí algo más preciso para ver el resto`,
  };
}

/**
 * @param {object} props
 * @param {ReturnType<import('./useTableFind').useTableFind>} props.find
 * @param {string} [props.placeholder]
 */
export default function TableFind({ find, placeholder = 'Nombre, EAN, código, MLA…' }) {
  const { open, focusTick, inputRef } = find;
  useEffect(() => {
    if (!open || focusTick === 0 || !inputRef.current) return;
    inputRef.current.focus();
    inputRef.current.select();
  }, [open, focusTick, inputRef]);

  if (!open) {
    return (
      <button
        type="button"
        className={styles.toggle}
        onClick={find.openFind}
        title={find.ctrlF === false ? 'Buscar en toda la tabla' : 'Buscar en toda la tabla (Ctrl+F)'}
      >
        <TextSearch size={14} aria-hidden="true" />
        Buscar en la tabla
      </button>
    );
  }

  const counter = counterOf(find);
  const canMove = find.status === 'done' && find.listed > 1;
  // Enter in the box asks / moves; Esc anywhere in the bar (the box or its buttons) closes it.
  // The keys it handles stop here: pages listen on the window for their own shortcuts (Tienda's Enter turns on the
  // table's navigation mode), and a find's Enter or Esc must not also drive them.
  const onInputKeyDown = (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    event.stopPropagation();
    find.submit(event.shiftKey);
  };
  const onBarKeyDown = (event) => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    find.close();
  };

  return (
    <div className={styles.bar} role="search" aria-label="Buscar en la tabla" onKeyDown={onBarKeyDown}>
      <Search size={14} className={styles.icon} aria-hidden="true" />
      <input
        ref={inputRef}
        type="search"
        className={styles.input}
        value={find.text}
        onChange={(event) => find.setText(event.target.value)}
        onKeyDown={onInputKeyDown}
        placeholder={placeholder}
        aria-label="Buscar en toda la tabla"
        title="Enter: siguiente · Shift+Enter: anterior · Esc: cerrar"
      />
      {counter && (
        <span className={styles.counter} data-tone={counter.tone} title={counter.title} aria-live="polite">
          {counter.label}
        </span>
      )}
      <button type="button" className={styles.iconButton} onClick={find.prev} disabled={!canMove} aria-label="Coincidencia anterior">
        <ChevronUp size={14} aria-hidden="true" />
      </button>
      <button type="button" className={styles.iconButton} onClick={find.next} disabled={!canMove} aria-label="Coincidencia siguiente">
        <ChevronDown size={14} aria-hidden="true" />
      </button>
      <button type="button" className={styles.iconButton} onClick={find.close} aria-label="Cerrar búsqueda">
        <X size={14} aria-hidden="true" />
      </button>
    </div>
  );
}
