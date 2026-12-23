import { KNOWN_FIELDS, fieldLabel, isKnownField } from './templateFields';
import styles from './Templates.module.css';

/** The fields of the mail's template, next to the message they fill in (useMailTemplate.js). */
export default function TemplateFields({ mail }) {
  if (mail.fields.length === 0) return null;
  return (
    <div className={styles.fields} role="group" aria-label="Campos de la plantilla">
      {mail.fields.map(({ name, value, auto }) => (
        <label key={name} className={styles.field} title={isKnownField(name) ? KNOWN_FIELDS[name] : undefined}>
          <span className={styles.fieldName}>
            <span className={styles.fieldText}>{fieldLabel(name)}</span>
            {auto && isKnownField(name) && <span className={styles.auto}>auto</span>}
          </span>
          <input
            type="text"
            aria-label={fieldLabel(name)}
            className={styles.inputSmall}
            value={value}
            placeholder="Completar"
            onChange={(e) => mail.setField(name, e.target.value)}
          />
        </label>
      ))}
    </div>
  );
}
