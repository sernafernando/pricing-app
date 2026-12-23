import { useEffect, useState } from 'react';
import { Pencil, Plus, Save, Trash2 } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { extractPlaceholders } from '../../hooks/usePlaceholders';
import { errorApi } from './errorApi';
import { KNOWN_FIELDS, fieldLabel, isKnownField, wrongFields } from './knownFields';
import styles from './Templates.module.css';

const EMPTY = { name: '', subject: '', body: '', user_ids: [], role_ids: [] };
const toggle = (ids, id) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);

function TemplateForm({ initial, people, busy, onSave, onCancel }) {
  const [form, setForm] = useState(initial);
  const [search, setSearch] = useState('');
  const set = (change) => setForm((f) => ({ ...f, ...change }));
  const text = `${form.subject} ${form.body}`;
  const fields = extractPlaceholders(text);
  const wrong = wrongFields(text);
  const matches = ({ name }) => name.toLowerCase().includes(search.trim().toLowerCase());
  const check = (label, key, id) => (
    <label key={`${key}${id}`} className={styles.check}>
      <input type="checkbox" aria-label={label} checked={form[key].includes(id)} onChange={() => set({ [key]: toggle(form[key], id) })} />
      {label}
    </label>
  );

  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        e.stopPropagation(); // React events cross the modal's portal: this is not the mail's form
        onSave(form);
      }}
    >
      <label className={styles.field}>
        <span className={styles.fieldName}>Nombre</span>
        <input
          type="text"
          aria-label="Nombre"
          className={styles.input}
          required
          maxLength={100}
          value={form.name}
          onChange={(e) => set({ name: e.target.value })}
        />
      </label>
      <label className={styles.field}>
        <span className={styles.fieldName}>Asunto (opcional)</span>
        <input
          type="text"
          aria-label="Asunto (opcional)"
          className={styles.input}
          maxLength={500}
          value={form.subject}
          onChange={(e) => set({ subject: e.target.value })}
        />
      </label>
      <label className={styles.field}>
        <span className={styles.fieldName}>Mensaje</span>
        <textarea
          aria-label="Mensaje"
          className={styles.textarea}
          required
          rows={8}
          maxLength={20000}
          placeholder="Ej: Hola {nombre}, te paso el presupuesto {numero}."
          value={form.body}
          onChange={(e) => set({ body: e.target.value })}
        />
      </label>
      {fields.length > 0 && (
        <ul className={styles.found} aria-label="Campos de la plantilla">
          {fields.map((name) => (
            <li key={name} className={styles.foundField}>
              {fieldLabel(name)}
              {isKnownField(name) && <span className={styles.auto}>auto</span>}
            </li>
          ))}
        </ul>
      )}
      {wrong.length > 0 && (
        <span role="status" className={styles.warning}>
          No es un campo: {wrong.join(', ')}. Usá una sola palabra, sin acentos ni ñ; por ejemplo {'{numero_pedido}'}.
        </span>
      )}
      <details className={styles.help}>
        <summary>Cómo se usan los campos</summary>
        <p>Escribí una palabra entre llaves y al usar la plantilla la completás. Estos se completan solos:</p>
        <ul>
          {Object.entries(KNOWN_FIELDS).map(([name, meaning]) => (
            <li key={name}>
              <code>{`{${name}}`}</code> {meaning}
            </li>
          ))}
        </ul>
      </details>
      {people && (
        <fieldset className={styles.share}>
          <legend className={styles.fieldName}>Compartir con</legend>
          <span className={styles.hint}>Sin nadie marcado, la plantilla es solo tuya.</span>
          <input
            type="text"
            aria-label="Buscar usuario o rol"
            placeholder="Buscar usuario o rol"
            className={styles.input}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && e.preventDefault()} // it would save the template
          />
          <div className={styles.people}>
            {people.roles.filter(matches).map((r) => check(`Rol ${r.name}`, 'role_ids', r.id))}
            {people.users.filter(matches).map((u) => check(u.name, 'user_ids', u.id))}
          </div>
        </fieldset>
      )}
      <div className={styles.actions}>
        <button type="submit" className={styles.primaryButton} disabled={busy}>
          <Save size={14} aria-hidden="true" /> Guardar plantilla
        </button>
        <button type="button" className={styles.quietButton} disabled={busy} onClick={onCancel}>
          Cancelar
        </button>
      </div>
    </form>
  );
}

/**
 * "Mis plantillas": mine and the ones shared with me; with mail.share_templates, every shared one and who has it.
 *
 * @param {object} props
 * @param {object[]} props.templates As GET /mail/templates sends them.
 * @param {boolean} [props.failed] They could not be loaded.
 * @param {() => void} props.onChange Something was saved or deleted: load them again.
 */
export default function TemplateManager({ templates, failed = false, onChange }) {
  const { tienePermiso } = usePermisos();
  const canShare = tienePermiso('mail.share_templates');
  const [people, setPeople] = useState(null); // {users, roles}: who a template can be shared with
  const [editing, setEditing] = useState(null);
  const [deleting, setDeleting] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!canShare) return undefined;
    let current = true;
    api
      .get('/mail/templates/recipients')
      .then(({ data }) => current && setPeople(data))
      .catch(() => current && setError('No se pudo cargar con quién compartir. Cerrá y volvé a abrir.'));
    return () => {
      current = false;
    };
  }, [canShare]);

  const run = async (action, fallback) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      setEditing(null);
      setDeleting(null);
      onChange();
    } catch (err) {
      setError(errorApi(err, fallback));
    } finally {
      setBusy(false);
    }
  };

  const save = ({ name, subject, body, user_ids, role_ids }) =>
    run(() => {
      const data = { name, subject, body, user_ids, role_ids };
      return editing.id ? api.put(`/mail/templates/${editing.id}`, data) : api.post('/mail/templates', data);
    }, 'No se pudo guardar la plantilla');

  const audience = ({ user_ids, role_ids }) => {
    if (!people) return `${user_ids.length + role_ids.length} usuarios o roles`;
    const names = (list, ids, prefix) => ids.map((id) => prefix + (list.find((x) => x.id === id)?.name ?? `#${id}`)).sort();
    return [...names(people.users, user_ids, ''), ...names(people.roles, role_ids, 'rol ')].join(', ');
  };

  const alert = error && (
    <div role="alert" className={styles.error}>
      {error}
    </div>
  );

  if (editing) {
    return (
      <div className={styles.manager}>
        <TemplateForm
          initial={editing}
          people={people}
          busy={busy}
          onSave={save}
          onCancel={() => {
            setEditing(null);
            setError(null);
          }}
        />
        {alert}
      </div>
    );
  }

  return (
    <div className={styles.manager}>
      <button type="button" className={styles.primaryButton} onClick={() => setEditing(EMPTY)}>
        <Plus size={14} aria-hidden="true" /> Nueva plantilla
      </button>
      {alert}
      {failed && <p className={styles.hint}>No se pudieron cargar las plantillas. Cerrá y volvé a abrir.</p>}
      {!failed && templates.length === 0 && <p className={styles.hint}>Todavía no tenés plantillas. Creá la primera.</p>}
      <ul className={styles.list}>
        {templates.map((t) => (
          <li key={t.id} className={styles.row}>
            <div className={styles.rowText}>
              <span className={styles.rowName}>{t.name}</span>
              {!t.mine && <span className={styles.hint}>Compartida por {t.shared_by || 'un usuario que ya no está'}</span>}
              {t.user_ids.length + t.role_ids.length > 0 && <span className={styles.hint}>Para: {audience(t)}</span>}
            </div>
            {t.can_edit && deleting !== t.id && (
              <>
                <button type="button" className={styles.iconButton} aria-label={`Editar ${t.name}`} onClick={() => setEditing(t)}>
                  <Pencil size={14} />
                </button>
                <button type="button" className={styles.iconButton} aria-label={`Borrar ${t.name}`} onClick={() => setDeleting(t.id)}>
                  <Trash2 size={14} />
                </button>
              </>
            )}
            {deleting === t.id && (
              <div className={styles.confirm} role="group" aria-label={`Borrar ${t.name}`}>
                <button
                  type="button"
                  className={styles.button}
                  disabled={busy}
                  onClick={() => run(() => api.delete(`/mail/templates/${t.id}`), 'No se pudo borrar la plantilla')}
                >
                  Sí, borrar
                </button>
                <button type="button" className={styles.quietButton} disabled={busy} onClick={() => setDeleting(null)}>
                  No
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
