import { useState } from 'react';
import { Plus } from 'lucide-react';
import { extractFields } from '../mail/knownFields';
import VariableForm from './VariableForm';
import { meantName } from './variables';
import styles from './TextVariables.module.css';

/**
 * The valid {data}, next to the text they go in: touching one puts it where the cursor is. `short`: without the title.
 * `what`: what the text is.
 * `onCreated`: a new variable can be made here too, and goes into the text.
 */
export default function DataHelp({ box, text, onText, data, system, valueOf, onCreated = null, short = false, what = 'la respuesta' }) {
  const [creating, setCreating] = useState(false);
  const insert = (name) => {
    if (!box.current) return; // the text was left while the variable was being saved
    const { selectionStart: start, selectionEnd: end, value } = box.current; // as it is now: a new variable takes a while to save
    const piece = `{${name}}`;
    onText(`${value.slice(0, start)}${piece}${value.slice(end)}`);
    requestAnimationFrame(() => {
      box.current?.focus();
      box.current?.setSelectionRange(start + piece.length, start + piece.length);
    });
  };
  const wrong = extractFields(text).map((name) => [name, meantName(data, name)]).filter(([, meant]) => meant);
  return (
    <div className={styles.data} role="group" aria-label="Datos que se completan solos">
      {!short && <span className={styles.dataTitle}>Datos que se completan solos. Tocá uno para agregarlo:</span>}
      <ul className={short ? styles.dataShort : styles.dataList}>
        {data.map((d) => {
          const example = valueOf(d) || d.sample;
          return (
            <li key={d.key}>
              <button type="button" className={styles.datum} aria-label={`Agregar {${d.name}}`} title={short ? `${d.help}: ${example}` : undefined} onClick={() => insert(d.name)}>
                <code>{`{${d.name}}`}</code>
                {!short && <span>{d.help}</span>}
                <span className={styles.example}>→ {example}</span>
              </button>
            </li>
          );
        })}
      </ul>
      {wrong.map(([name, meant]) => (
        <p key={name} className={styles.warn} role="status">
          {`{${name}} no se completa solo. ¿Quisiste poner {${meant}}?`}
        </p>
      ))}
      {onCreated && !creating && (
        <button type="button" className={styles.link} onClick={() => setCreating(true)}><Plus size={14} aria-hidden="true" /> Crear una variable</button>
      )}
      {creating && (
        <VariableForm system={system} onSaved={(v) => { setCreating(false); onCreated(); insert(v.name); }} onCancel={() => setCreating(false)} />
      )}
      <span className={styles.dataTitle}>Cualquier otro entre llaves, como <code>{'{número de pedido}'}</code>, te lo pide al usar {what}.</span>
    </div>
  );
}
