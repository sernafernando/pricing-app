import { useEffect, useRef } from 'react';
import styles from './TextVariables.module.css';

/** What "{" offers, over the text box. The box keeps the focus; the arrows move `active`. */
export default function VariableList({ box }) {
  const list = useRef(null);
  const { listId: id, options, active } = box;
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [active]);
  if (options.length === 0) return null;
  return (
    <div className={styles.popup}>
      <ul ref={list} id={id} role="listbox" aria-label="Variables" className={styles.options}>
        {options.map((d, i) => (
          <li
            key={d.key}
            id={`${id}-${d.key}`}
            role="option"
            aria-selected={i === active}
            className={styles.option}
            onMouseMove={() => box.setActive(i)}
            onMouseDown={(e) => e.preventDefault()} // the box keeps the focus
            onClick={() => box.pick(d)}
          >
            <code>{`{${d.name}}`}</code>
            <span className={styles.optionValue}>{box.valueOf(d) || 'Sin dato: te lo pide'}</span>
            <span className={styles.optionHelp}>{d.help}</span>
          </li>
        ))}
      </ul>
      <span className={styles.keys}>↑ ↓ para moverte · Enter para elegir · Esc para cerrar</span>
    </div>
  );
}
