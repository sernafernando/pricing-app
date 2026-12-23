import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import useIsPhone from '../../hooks/useIsPhone';
import PhoneSheet from '../publicacionesMl/mobile/PhoneSheet';
import styles from './PhoneTable.module.css';

const CONTROLS = 'button, a[href], input, select, textarea, label, [role="button"]';
const CELL_ACTIONS = 'button, a[href]';

const clean = (text) => (text || '').replace(/[ \t]+/g, ' ').trim();
/** `innerText` keeps the line breaks between a cell's blocks; jsdom has only `textContent`. */
const textOf = (element) => clean(element.innerText ?? element.textContent);

const actionLabel = (element) => clean(element.getAttribute('aria-label') || textOf(element) || element.title);

/** The cell as text, without its buttons (listed apart) and with the value of its fields. */
function cellText(cell) {
  const fields = [...cell.querySelectorAll('input, select, textarea')];
  if (fields.length > 0) {
    return fields
      .map((field) => {
        if (field.type === 'checkbox' || field.type === 'radio') return field.checked ? 'Sí' : 'No';
        return field.tagName === 'SELECT' ? clean(field.selectedOptions[0]?.textContent) : field.value;
      })
      .join(' / ');
  }
  const buttons = [...cell.querySelectorAll(CELL_ACTIONS)].map(textOf).filter(Boolean);
  const text = textOf(cell);
  return buttons.length > 0 && clean(buttons.join(' ')) === text.replace(/\s+/g, ' ') ? '' : text;
}

/** What the sheet shows of a row, read from the table itself: one source for the computer and the phone. */
function readRow(row, fixed) {
  const table = row.closest('table');
  const headers = [...(table.tHead?.rows[table.tHead.rows.length - 1]?.cells ?? [])];
  const cells = [...row.cells];
  // A message ("No hay datos") or an expanded detail is not a row of data.
  if (headers.length === 0 || cells.length !== headers.length) return null;
  return {
    source: row,
    content: row.textContent,
    title: clean(textOf(cells[fixed - 1]).split('\n')[0]) || 'Fila completa',
    fields: cells.map((cell, i) => ({ label: textOf(headers[i]), text: cellText(cell) })).filter((f) => f.label && f.text),
    actions: [...row.querySelectorAll(CELL_ACTIONS)].map((element) => ({
      element,
      label: actionLabel(element),
      disabled: element.disabled === true,
    })),
  };
}

/**
 * A table's scroll box that also works on a phone. On a computer it is only the `<div>` with the page's own class.
 *
 * On a phone (tablas-celular): the table scrolls sideways inside its box with one column pinned, and a tap on a row
 * opens it whole in a bottom sheet, with all its columns and actions. A tap on a control of the row runs that control.
 *
 * The `<table>` must be a direct child: that is how the pinned column is found.
 *
 * @param {object} props
 * @param {string} [props.className] The page's own wrapper class.
 * @param {1 | 2 | 3} [props.fixed] The column that names the row, which stays pinned.
 * @param {boolean} [props.rowSheet] false when the row already does something on a tap.
 * @param {boolean} [props.hint] Say above the table that a row opens. Off by default: one hint per screen is enough.
 * @param {import('react').ReactNode} props.children
 */
export default function PhoneTable({ className = '', fixed = 1, rowSheet = true, hint = false, children }) {
  const isPhone = useIsPhone();
  const boxRef = useRef(null);
  const [row, setRow] = useState(null);
  const active = isPhone && rowSheet;

  // The sheet runs the row's own buttons: once that row changes under it, they may belong to another one.
  useEffect(() => {
    if (!row || !boxRef.current) return undefined;
    const same = () => row.source.isConnected && row.source.textContent === row.content && row.actions.every((a) => a.element.isConnected);
    const observer = new MutationObserver(() => {
      if (!same()) setRow(null);
    });
    observer.observe(boxRef.current, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [row]);

  const handleTap = (event) => {
    const tapped = event.target.closest('tbody > tr');
    if (!tapped || event.target.closest(CONTROLS) || !boxRef.current.contains(tapped)) return;
    const data = readRow(tapped, fixed);
    if (data) setRow(data);
  };

  const runAction = (element) => {
    setRow(null);
    element.click();
  };

  return (
    <>
      {active && hint && <p className={styles.hint}>Tocá una fila para verla completa.</p>}
      <div ref={boxRef} className={`${className} ${styles.box}`} data-fixed={fixed} onClick={active ? handleTap : undefined}>
        {children}
      </div>
      {active &&
        row &&
        createPortal(
          // React bubbles a portal's clicks to the page's own rows and modals: they are not for them.
          <div className={styles.sheetLayer} onClick={(event) => event.stopPropagation()}>
            <PhoneSheet open title={row.title} onClose={() => setRow(null)}>
              <dl className={styles.fields}>
                {row.fields.map((field, i) => (
                  <div key={`${i}-${field.label}`} className={styles.field}>
                    <dt>{field.label}</dt>
                    <dd>{field.text}</dd>
                  </div>
                ))}
              </dl>
              {row.actions.length > 0 && (
                <div className={styles.actions}>
                  {row.actions.map((action, i) => (
                    <button
                      key={`${i}-${action.label}`}
                      type="button"
                      className={styles.action}
                      disabled={action.disabled}
                      onClick={() => runAction(action.element)}
                    >
                      {action.label || 'Acción'}
                    </button>
                  ))}
                </div>
              )}
            </PhoneSheet>
          </div>,
          document.body,
        )}
    </>
  );
}
