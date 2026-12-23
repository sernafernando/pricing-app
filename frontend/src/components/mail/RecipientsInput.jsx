import { useId, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { addressesOf, closesRecipient, isValidAddress, parseRecipients } from './recipients';
import useRecipientSuggestions from './useRecipientSuggestions';
import mail from './Mail.module.css';
import styles from './RecipientsInput.module.css';

const MAX_SHOWN = 8;
const KINDS = { cliente: 'Cliente', proveedor: 'Proveedor', usuario: 'Usuario' };

// One chip while it is being edited, in its place. Enter or leaving it keeps the change; Escape does not.
function ChipEditor({ address, onDone }) {
  const [text, setText] = useState(address);
  const done = useRef(false); // closing it also blurs it: answer once
  const finish = (value, byKey) => {
    if (done.current) return;
    done.current = true;
    onDone(value, byKey);
  };
  return (
    <input
      aria-label={`Editar ${address}`}
      className={styles.editInput}
      autoFocus
      size={Math.max(12, text.length + 1)}
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => finish(text, false)}
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing || (e.key !== 'Enter' && e.key !== 'Escape')) return;
        e.preventDefault();
        e.stopPropagation();
        finish(e.key === 'Enter' ? text : address, true);
      }}
    />
  );
}

// A recipients line of the composer: each address closes into its own chip on Enter, Tab, space, comma, semicolon or
// on leaving the field. `value` is `{ addresses, draft }` (recipients.js): the parent also sends what is still typed.
// While typing it suggests addresses; none is chosen until the arrows or a click do, so Enter never sends a mail to
// someone the user did not pick. `alreadyAdded`: the mail's other addresses, not suggested again. `onPick` gets the
// suggestion chosen, before `onChange`.
export default function RecipientsInput({ label, value, onChange, alreadyAdded = [], onPick }) {
  const [editing, setEditing] = useState(null);
  const [notice, setNotice] = useState('');
  const input = useRef(null);
  const { addresses, draft } = value;
  const [focused, setFocused] = useState(false);
  const [dismissed, setDismissed] = useState(null); // the text Escape closed the list on
  // The arrows' choice, {list, index}: from the first arrow, or while a row is being pressed (index -1), the list stays
  // as it was, so a later answer never puts another person under the choice, the finger or the mouse.
  const [choice, setChoice] = useState(null);
  const listId = useId();
  const used = new Set([...addresses, ...alreadyAdded].map((a) => a.toLowerCase()));
  const found = useRecipientSuggestions(draft).filter((s) => !used.has(s.direccion));
  const suggestions = focused && dismissed !== draft ? (choice?.list ?? found.slice(0, MAX_SHOWN)) : [];
  const open = suggestions.length > 0;
  const active = choice?.index ?? -1;
  const chosen = suggestions[active];

  const type = (text) => {
    setChoice(null);
    setDismissed(null);
    onChange({ ...value, draft: text });
  };

  const close = (text) => {
    const next = addressesOf({ addresses, draft: text });
    const added = next.slice(addresses.length);
    if (added.length > 0) setNotice(`Agregado: ${added.join(', ')}`);
    onChange({ addresses: next, draft: '' });
  };

  const remove = (index) => {
    setNotice(`Quitado: ${addresses[index]}`);
    onChange({ ...value, addresses: addresses.filter((_, i) => i !== index) });
    input.current.focus();
  };

  const edited = (index, text, byKey) => {
    setEditing(null);
    if (byKey) input.current.focus(); // a blur already took the focus where the user went
    const all = [...addresses.slice(0, index), ...parseRecipients(text), ...addresses.slice(index + 1)];
    onChange({ ...value, addresses: addressesOf({ addresses: all, draft: '' }) });
  };

  const paste = (e) => {
    const pasted = e.clipboardData.getData('text');
    const { value: text, selectionStart, selectionEnd } = e.target;
    const whole = text.slice(0, selectionStart) + pasted + text.slice(selectionEnd);
    if (!/[,;<\r\n\t]/.test(pasted) && parseRecipients(whole).length < 2) return; // one address: still being typed
    e.preventDefault();
    close(whole);
  };

  const pick = (suggestion) => {
    setChoice(null);
    onPick?.(suggestion);
    close(suggestion.direccion);
  };

  const release = () => setChoice((c) => (c && c.index < 0 ? null : c)); // pressed and not chosen: the list goes on

  const keyDown = (e) => {
    if (e.nativeEvent.isComposing) return;
    if (open && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
      e.preventDefault();
      const n = suggestions.length;
      setChoice({ list: suggestions, index: e.key === 'ArrowDown' ? (active + 1) % n : (active <= 0 ? n : active) - 1 });
    } else if (chosen && (e.key === 'Enter' || (e.key === 'Tab' && !e.shiftKey))) {
      e.preventDefault();
      pick(chosen);
    } else if (open && e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      setChoice(null);
      setDismissed(draft);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      close(draft);
    } else if (e.key === 'Backspace' && !draft && addresses.length > 0) {
      e.preventDefault();
      remove(addresses.length - 1);
    }
  };

  return (
    <div className={`${mail.linea} ${styles.line}`}>
      <span className={mail.lineaEtiqueta} aria-hidden="true">
        {label}
      </span>
      {/* A click on the free space of the line writes in it; the keyboard goes to the input itself. */}
      <div className={styles.field} onClick={(e) => e.target === e.currentTarget && input.current.focus()}>
        {addresses.length > 0 && (
          <ul className={styles.chips} aria-label={`Direcciones en ${label}`}>
            {addresses.map((address, i) => {
              const valid = isValidAddress(address);
              return (
                <li key={address} className={editing === address ? undefined : `${styles.chip} ${valid ? '' : styles.invalid}`}>
                  {editing === address ? (
                    <ChipEditor address={address} onDone={(text, byKey) => edited(i, text, byKey)} />
                  ) : (
                    <>
                      <button
                        type="button"
                        className={styles.address}
                        aria-label={valid ? address : `${address}, dirección no válida`}
                        title={valid ? 'Doble clic para editar' : 'Dirección no válida: doble clic para corregirla'}
                        onDoubleClick={() => setEditing(address)}
                        onClick={(e) => e.detail === 0 && setEditing(address)} // Enter, Space or a screen reader
                        onKeyDown={(e) => {
                          if (e.key !== 'Delete' && e.key !== 'Backspace') return;
                          e.preventDefault();
                          remove(i);
                        }}
                      >
                        {address}
                      </button>
                      <button
                        type="button"
                        tabIndex={-1} // the keyboard removes with Delete or Backspace: one stop per address
                        className={styles.remove}
                        aria-label={`Quitar ${address}`}
                        onClick={() => remove(i)}
                      >
                        <X size={12} aria-hidden="true" />
                      </button>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        <input
          ref={input}
          role="combobox"
          aria-label={label}
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
          aria-activedescendant={chosen ? `${listId}-${active}` : undefined}
          autoComplete="off"
          aria-invalid={addresses.some((a) => !isValidAddress(a))}
          className={styles.input}
          value={draft}
          onChange={(e) => (closesRecipient(e.target.value) ? close(e.target.value) : type(e.target.value))}
          onKeyDown={keyDown}
          onPaste={paste}
          onFocus={() => setFocused(true)}
          onBlur={() => {
            setFocused(false);
            setChoice(null);
            if (draft) close(draft);
          }}
        />
        <span className={styles.srOnly} aria-live="polite">
          {open ? `${suggestions.length} ${suggestions.length === 1 ? 'sugerencia' : 'sugerencias'}. Flecha abajo para elegir.` : notice}
        </span>
      </div>
      {open && (
        <ul
          id={listId}
          role="listbox"
          aria-label={`Sugerencias para ${label}`}
          className={styles.suggestions}
          onPointerDown={() => setChoice({ list: suggestions, index: active })}
          onPointerCancel={release} // a touch that became a scroll
          onPointerLeave={(e) => e.pointerType === 'mouse' && release()} // a lifted finger also leaves, before its click
        >
          {suggestions.map((s, i) => (
            <li
              key={s.direccion}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              className={styles.suggestion}
              ref={i === active ? (el) => el?.scrollIntoView?.({ block: 'nearest' }) : undefined}
              onMouseDown={(e) => e.preventDefault()} // the input keeps the focus: leaving it closes what was typed
              onClick={() => pick(s)}
            >
              <span className={styles.who}>
                <span className={styles.name}>{s.nombre || s.empresa || s.direccion}</span>
                {(s.nombre || s.empresa) && (
                  <span className={styles.detail}>{[s.direccion, s.nombre && s.empresa].filter(Boolean).join(' · ')}</span>
                )}
              </span>
              {KINDS[s.tipo] && <span className={styles.kind}>{KINDS[s.tipo]}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
