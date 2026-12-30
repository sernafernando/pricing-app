import { useState } from 'react';
import { Save } from 'lucide-react';
import api from '../../services/api';
import mail from '../mail/Templates.module.css';
import SharePicker from './SharePicker';
import { findDatum, noSubmit } from './variables';
import styles from './TextVariables.module.css';

const reason = (e) => (typeof e?.response?.data?.detail === 'string' ? e.response.data.detail : 'No se pudo guardar. Probá de nuevo.');

/**
 * A variable of the user's own: a name and a fixed text. The name is chosen once, since the texts call it by it.
 * Not a <form>: it is also used inside a reply's. `people`: null when they can't share. `system`: the reserved names.
 */
export default function VariableForm({ initial = null, people = null, system, onSaved, onCancel }) {
  const [form, setForm] = useState({ name: '', value: '', user_ids: [], role_ids: [], ...initial });
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const set = (change) => { setForm((f) => ({ ...f, ...change })); setError(null); };
  const name = form.name.replace(/[{}]/g, '').trim();
  const reserved = !initial && name !== '' && findDatum(system, name);
  const braces = /[{}]/.test(form.value);
  const save = () => {
    const { value, user_ids, role_ids } = form;
    setSaving(true);
    (initial ? api.put(`/text-variables/${initial.id}`, { value, user_ids, role_ids }) : api.post('/text-variables', { name, value, user_ids, role_ids }))
      .then(({ data }) => onSaved(data))
      .catch((e) => { setError(reason(e)); setSaving(false); });
  };
  return (
    <div className={mail.form} role="group" aria-label={initial ? `Editar {${initial.name}}` : 'Nueva variable'}>
      <label className={mail.field}>
        <span className={mail.fieldName}>Nombre de la variable</span>
        <span className={styles.braces}>
          <span aria-hidden="true">{'{'}</span>
          <input type="text" aria-label="Nombre de la variable" className={mail.input} maxLength={50} placeholder="direccion" disabled={!!initial} value={form.name} onChange={(e) => set({ name: e.target.value })} onKeyDown={noSubmit} />
          <span aria-hidden="true">{'}'}</span>
        </span>
        {reserved && <span className={styles.warn} role="status">{`{${reserved.name}} ya existe y se completa sola. Elegí otro nombre.`}</span>}
      </label>
      <label className={mail.field}>
        <span className={mail.fieldName}>Qué pone</span>
        <textarea aria-label="Qué pone" className={mail.textarea} rows={2} maxLength={500} placeholder="Av. Siempreviva 742" value={form.value} onChange={(e) => set({ value: e.target.value })} />
        {braces && <span className={styles.warn} role="status">Es un texto fijo: no puede llevar llaves ni otra variable adentro.</span>}
      </label>
      {people && <SharePicker people={people} value={form} onChange={set} />}
      {error && <p className={styles.warn} role="alert">{error}</p>}
      <div className={mail.actions}>
        <button type="button" className={mail.primaryButton} disabled={saving || !name || !form.value.trim() || braces || !!reserved} onClick={save}>
          <Save size={14} aria-hidden="true" /> Guardar variable
        </button>
        <button type="button" className={mail.quietButton} onClick={onCancel}>Cancelar</button>
      </div>
    </div>
  );
}
