import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import useIsPhone from '../../hooks/useIsPhone';
import PhoneSheet from '../publicacionesMl/mobile/PhoneSheet';
import styles from './PhoneTable.module.css';

const ACTIONS = 'button, a[href], [role="button"]';
const FIELDS = 'input, select, textarea';
/** What a tap runs by itself, so it does not open the row. */
const CONTROLS = `${ACTIONS}, ${FIELDS}, label`;
/** What a page marks when a tap on plain text starts an edit there. */
const TAP = '[data-tap]';

const clean = (text) => (text || '').replace(/[ \t]+/g, ' ').trim();
/** `innerText` keeps the line breaks between a cell's blocks; jsdom has only `textContent`. */
const textOf = (element) => clean(element.innerText ?? element.textContent);

const actionLabel = (element) => clean(element.getAttribute('aria-label') || textOf(element) || element.title);

function fieldValue(field) {
  if (field.type === 'checkbox' || field.type === 'radio') return field.checked ? 'Sí' : 'No';
  return field.tagName === 'SELECT' ? clean(field.selectedOptions[0]?.textContent) : field.value;
}

/** A checkbox with its name beside it ("Verificado"): the name, or nothing for any other field. */
const checkName = (field) => (/checkbox|radio/.test(field.type) ? clean(field.closest('label')?.textContent) : '');

/** A value drawn as a button ("Persona", named "Editar cliente"): its text is data, not the name of an action. */
function isValue(button) {
  const text = textOf(button);
  const name = clean(button.getAttribute('aria-label'));
  return name !== '' && /[\p{L}\d]/u.test(text) && !name.toLowerCase().includes(text.toLowerCase());
}

/** The cell as text: the values of its fields and then its other text. Its actions are listed apart. A named checkbox
 * reads by its name, last: "Cobrado" and "Verificado: No", never "No Cobrado". */
function cellText(cell) {
  const fields = [...cell.querySelectorAll(FIELDS)];
  if (fields.length > 0) {
    const rest = cell.cloneNode(true);
    rest.querySelectorAll(FIELDS).forEach((element, i) => (checkName(fields[i]) ? element.closest('label') : element).remove());
    rest.querySelectorAll(ACTIONS).forEach((element) => element.remove());
    const values = fields.filter((field) => !checkName(field)).map(fieldValue);
    const checks = fields.filter(checkName).map((field) => `${checkName(field)}: ${fieldValue(field)}`);
    return [`${values.join(' / ')} ${rest.textContent.replace(/\s+/g, ' ')}`.trim(), ...checks].filter(Boolean).join('\n');
  }
  const buttons = [...cell.querySelectorAll(ACTIONS)].filter((button) => !isValue(button)).map(textOf).filter(Boolean);
  const text = textOf(cell);
  // Side by side, two buttons read as one word.
  return buttons.length > 0 && buttons.join('').replace(/\s/g, '') === text.replace(/\s/g, '') ? '' : text;
}

/** `aria-disabled` too: a button that keeps its tooltip but does nothing. */
const isOff = (element) => element.disabled === true || element.getAttribute('aria-disabled') === 'true';
const isSame = (action) => action.element.isConnected && isOff(action.element) === action.disabled;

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
    fields: cells
      .map((cell, i) => ({ label: textOf(headers[i]), text: cellText(cell), cell }))
      // Without a header, a field alone is the checkbox that selects the row: not data.
      .filter(({ label, text, cell }) => text && (label || !cell.querySelector(FIELDS)))
      .map(({ label, text }) => ({ label, text })),
    actions: [...row.querySelectorAll(ACTIONS)].map((element) => ({
      element,
      label: actionLabel(element),
      disabled: isOff(element),
    })),
  };
}

/**
 * A table's scroll box that also works on a phone. On a computer it is only the `<div>` with the page's own class.
 *
 * On a phone (tablas-celular): the table scrolls sideways inside its box with one column pinned, and a tap on a row
 * opens it whole in a bottom sheet, with all its columns and actions. A tap on a control of the row runs that control.
 *
 * The `<table>` must be a direct child: that is how the pinned column is found. A row that opens something of its own
 * on a tap says so with `data-opens`, and gets no sheet; a PhoneTable inside another one opens its own rows.
 * A cell that is edited by tapping its text (no button) carries `data-tap`, on it or inside it: there a tap only edits.
 *
 * @param {object} props
 * @param {string} [props.className] The page's own wrapper class.
 * @param {1 | 2 | 3 | 4 | 5 | 6} [props.fixed] The column that names the row, which stays pinned.
 *   A page whose box is narrow sets its width with `--phone-table-fixed` (42vw by default).
 * @param {boolean} [props.rowSheet] false when the row already does something on a tap.
 * @param {boolean} [props.hint] Say above the table that a row opens. Off by default: one hint per screen is enough.
 * @param {import('react').RefObject<HTMLDivElement>} [props.scrollRef] The page's own ref to the scroll box (a virtualized table).
 * @param {import('react').ReactNode} props.children
 *   Anything else (`onScroll`, `tabIndex`, `aria-label`) goes to the scroll box.
 */
export default function PhoneTable({ className = '', fixed = 1, rowSheet = true, hint = false, scrollRef, children, ...rest }) {
  const isPhone = useIsPhone();
  const ownRef = useRef(null);
  const boxRef = scrollRef ?? ownRef;
  const [row, setRow] = useState(null);
  const active = isPhone && rowSheet;

  // The sheet runs the row's own buttons: once that row or one of them changes under it, they may belong to another one.
  useEffect(() => {
    if (!row || !boxRef.current) return undefined;
    const same = () => row.source.isConnected && row.source.textContent === row.content && row.actions.every(isSame);
    const observer = new MutationObserver(() => {
      if (!same()) setRow(null);
    });
    observer.observe(boxRef.current, { childList: true, subtree: true, characterData: true, attributeFilter: ['disabled', 'aria-disabled'] });
    return () => observer.disconnect();
  }, [row, boxRef]);

  const handleTap = (event) => {
    const tapped = event.target.closest('tbody > tr');
    if (!tapped || event.target.closest(CONTROLS) || tapped.closest('[data-fixed]') !== boxRef.current) return;
    if (tapped.dataset.opens !== undefined) return;
    // The whole cell, not only its text: the sheet would take the focus from the field that is open there.
    const cell = event.target.closest('td, th');
    if (cell?.matches(TAP) || cell?.querySelector(TAP)) return;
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
      <div {...rest} ref={boxRef} className={`${className} ${styles.box}`} data-fixed={fixed} onClick={active ? handleTap : undefined}>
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
