import { useEffect, useId, useRef, useState } from 'react';
import { matchingPeople, mentionAt } from './mentions';
import styles from './DocumentMessages.module.css';

/**
 * A text field that offers people after an `@`. `people` is null until `onNeedPeople` brings them.
 * Ctrl+Enter submits; Enter, Tab and the arrows work on the list only while it is open.
 */
export default function MentionTextarea({ value, onChange, people, onNeedPeople, onSubmit, label, disabled, autoFocus }) {
  const listId = useId();
  const field = useRef(null);
  const [mention, setMention] = useState(null);
  const [active, setActive] = useState(0);
  const options = mention && people ? matchingPeople(people, mention.query) : [];

  useEffect(() => {
    if (autoFocus) field.current?.focus();
  }, [autoFocus]);

  const follow = (element) => {
    const next = mentionAt(element.value, element.selectionStart);
    if (next) onNeedPeople();
    if (next?.start !== mention?.start || next?.query !== mention?.query) setActive(0);
    setMention(next);
  };

  const pick = (person) => {
    const end = mention.start + mention.query.length + 1;
    const before = `${value.slice(0, mention.start)}@${person.name} `;
    onChange(before + value.slice(end).replace(/^ /, ''));
    setMention(null);
    requestAnimationFrame(() => {
      field.current?.focus();
      field.current?.setSelectionRange(before.length, before.length);
    });
  };

  const onKeyDown = (event) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      onSubmit();
    } else if (options.length > 0) {
      const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (step) setActive((active + step + options.length) % options.length);
      else if (event.key === 'Enter' || event.key === 'Tab') pick(options[active]);
      else if (event.key === 'Escape') setMention(null);
      else return;
      event.preventDefault();
    }
  };

  return (
    <div className={styles.field}>
      <textarea
        ref={field}
        className={styles.textarea}
        rows={2}
        maxLength={5000}
        value={value}
        disabled={disabled}
        placeholder="Escribí un mensaje. Con @ mencionás a alguien."
        aria-label={label}
        aria-autocomplete="list"
        aria-controls={options.length > 0 ? listId : undefined}
        aria-activedescendant={options.length > 0 ? `${listId}-${options[active].id}` : undefined}
        onChange={(event) => {
          onChange(event.target.value);
          follow(event.target);
        }}
        onClick={(event) => follow(event.target)}
        onKeyDown={onKeyDown}
        onBlur={() => setMention(null)}
      />
      {options.length > 0 && (
        <ul id={listId} role="listbox" aria-label="Personas" className={styles.people}>
          {options.map((person, index) => (
            <li
              key={person.id}
              id={`${listId}-${person.id}`}
              role="option"
              aria-selected={index === active}
              className={index === active ? styles.active : undefined}
              // Before the field loses the focus, which closes the list.
              onMouseDown={(event) => {
                event.preventDefault();
                pick(person);
              }}
            >
              {person.name}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
