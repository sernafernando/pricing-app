import { useId } from 'react';
import { RotateCcw } from 'lucide-react';
import { fieldLabel } from '../mail/knownFields';
import VariableList from './VariableList';
import styles from './TextVariables.module.css';

/** Every variable in the text with its value, to change it: only its places in the text change. `box`: `useFilledText`. */
function Panel({ box, disabled }) {
  if (box.rows.length === 0) return null;
  return (
    <div ref={box.panel} className={styles.panel} role="group" aria-label="Datos del mensaje">
      {box.rows.map(({ datum, value, changed }) => {
        const name = fieldLabel(datum.name);
        const label = name[0].toUpperCase() + name.slice(1);
        const others = (datum.options ?? []).filter((o) => o.value !== value);
        return (
          <div key={datum.key} className={styles.row}>
            <label className={styles.rowField}>
              <span>{label}</span>
              <textarea
                aria-label={label}
                rows={1}
                maxLength={500}
                placeholder="Completar"
                disabled={disabled}
                value={value}
                onChange={(e) => box.set(datum, e.target.value)}
                onBlur={() => box.confirm(datum)}
                onKeyDown={(e) => {
                  if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return;
                  e.preventDefault();
                  box.goToMissing(); // the next one without a value, or the text; leaving this one keeps it
                }}
              />
            </label>
            <span className={styles.rowFrom}>
              {changed ? !datum.asked && 'Cambiado a mano' : datum.from}
              {others.map((o) => (
                <button key={o.from} type="button" className={styles.link} disabled={disabled} onClick={() => { box.set(datum, o.value); box.confirm(datum, o.value); }}>
                  {o.from}: {o.value}
                </button>
              ))}
              {changed && !datum.asked && !others.some((o) => o.value === datum.original) && (
                <button type="button" className={styles.link} disabled={disabled} onClick={() => box.restore(datum)}>
                  <RotateCcw size={12} aria-hidden="true" /> Volver al original
                </button>
              )}
            </span>
          </div>
        );
      })}
      {box.notSaved && <p className={styles.warn} role="alert">No se pudo guardar el cambio. Vale solo para este mensaje.</p>}
    </div>
  );
}

/** A text box (`children`, its row) where variables work: what "{" offers over it, and the panel beside it. */
export default function WithVariables({ box, disabled, children }) {
  const id = useId();
  return (
    <>
      <VariableList id={id} box={box} />
      <div className={styles.area}>
        <div className={styles.fit}>
          {children}
          <Panel box={box} disabled={disabled} />
        </div>
      </div>
    </>
  );
}
