import { useState } from 'react';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from '../compras/ModalPedidoDetalle.module.css';

/** One value changed in place: `fields` are `[name, label, input props]`. `onSave(values)` answers a promise. */
export default function InPlace({ fields, initial, submit, onSave, onClose }) {
  const [values, setValues] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const save = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await onSave(values);
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar.'));
      setSaving(false);
    }
  };
  return (
    <form onSubmit={save} className={styles.tcEditorForm}>
      <div className={styles.tcEditorRow}>
        {fields.map(([name, label, props]) => (
          <div className={styles.tcEditorField} key={name}>
            <label className={styles.tcEditorLabel} htmlFor={`in-place-${name}`}>{label}</label>
            <input
              id={`in-place-${name}`}
              className={styles.tcEditorInput}
              value={values[name]}
              onChange={(e) => setValues((now) => ({ ...now, [name]: e.target.value }))}
              disabled={saving}
              required
              {...props}
            />
          </div>
        ))}
      </div>
      {error && <div className={styles.tcEditorError} role="alert">{error}</div>}
      <div className={styles.tcEditorActions}>
        <button type="submit" className={styles.btnPrimaryInline} disabled={saving}>{submit}</button>
        <button type="button" className={styles.btnGhost} onClick={onClose} disabled={saving}>Cancelar</button>
      </div>
    </form>
  );
}
