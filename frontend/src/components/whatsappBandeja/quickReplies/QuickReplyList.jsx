import { useEffect, useRef } from 'react';
import { ClipboardPaste, Plus, Search, Settings2, Users } from 'lucide-react';
import { activeOption } from '../../textVariables/variables';
import styles from './QuickReplies.module.css';

/** The list over the reply box. The box (or its search, opened from the button) keeps the focus; the arrows move `active`. */
export default function QuickReplyList({ id, replies, query, onQuery, active, onActive, onPick, onNew, onManage, onPaste, onKeyDown, focusSearch, onRetry, pending = 0 }) {
  const list = useRef(null);
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [active]);
  return (
    <div className={styles.popup} role="group" aria-label="Respuestas rápidas">
      {onQuery && (
        <label className={styles.search}>
          <Search size={14} aria-hidden="true" />
          <input
            type="search"
            aria-label="Buscar respuesta rápida"
            placeholder="Buscar respuesta…"
            autoFocus={focusSearch}
            value={query}
            onChange={(e) => onQuery(e.target.value)}
            onKeyDown={onKeyDown}
            {...activeOption(id, replies[active]?.id)}
          />
        </label>
      )}
      {onRetry ? (
        <p className={styles.empty} role="alert">
          No se pudieron leer tus respuestas. <button type="button" className={styles.link} onClick={onRetry}>Reintentar</button>
        </p>
      ) : replies.length === 0 ? (
        <p className={styles.empty}>{query ? `Ninguna respuesta con «${query}»` : 'Todavía no tenés respuestas rápidas.'}</p>
      ) : (
        <ul ref={list} id={id} role="listbox" aria-label="Respuestas rápidas" className={styles.options}>
          {replies.map((r, i) => (
            <li
              key={r.id}
              id={`${id}-${r.id}`}
              role="option"
              aria-selected={i === active}
              className={styles.option}
              onMouseMove={() => onActive(i)}
              onMouseDown={(e) => e.preventDefault()} // the box keeps the focus
              onClick={() => onPick(r)}
            >
              <span className={styles.shortcut}>/{r.shortcut}</span>
              <span className={styles.preview}>{r.body}</span>
              {!r.mine && <Users size={14} className={styles.shared} aria-label={`Compartida por ${r.shared_by}`} />}
            </li>
          ))}
        </ul>
      )}
      {pending > 0 && (
        <p className={styles.pending}>
          <button type="button" className={styles.link} onClick={onManage}>{pending === 1 ? '1 dato tuyo por confirmar' : `${pending} datos tuyos por confirmar`}</button>
        </p>
      )}
      <div className={styles.foot}>
        <button type="button" className={styles.link} onClick={onNew}><Plus size={14} aria-hidden="true" /> Nueva</button>
        <button type="button" className={styles.link} onClick={onManage}><Settings2 size={14} aria-hidden="true" /> Mis respuestas</button>
        {onPaste && <button type="button" className={styles.link} onClick={onPaste}><ClipboardPaste size={14} aria-hidden="true" /> Pegar varias</button>}
        <span className={styles.keys}>{replies.length > 0 ? '↑ ↓ para moverte · Enter para elegir · Esc para cerrar' : 'Esc para cerrar'}</span>
      </div>
    </div>
  );
}
