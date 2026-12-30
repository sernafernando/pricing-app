import { useEffect, useRef, useState } from 'react';
import { Pencil, Plus, Save, Trash2 } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { errorApi } from './errorApi';
import { extractFields } from './knownFields';
import DataHelp from '../textVariables/DataHelp';
import { OwnVariableAnswers, OwnVariableQuestions } from '../textVariables/OwnVariables';
import SharePicker from '../textVariables/SharePicker';
import VariableManager from '../textVariables/VariableManager';
import { allData, findDatum } from '../textVariables/variables';
import variables from '../textVariables/TextVariables.module.css';
import styles from './Templates.module.css';

const EMPTY = { name: '', subject: '', body: '', user_ids: [], role_ids: [] };
const TABS = [['templates', 'Plantillas'], ['variables', 'Variables']];
const nameOf = (template) => `«${template.name}»`;

function TemplateForm({ initial, people, vars, busy, onSave, onCreated, onCancel }) {
  const [form, setForm] = useState(initial);
  const set = (change) => setForm((f) => ({ ...f, ...change }));
  const subject = useRef(null);
  const message = useRef(null);
  const box = useRef(null); // where a touched variable goes: the subject or the message, the last one written in
  useEffect(() => { box.current = message.current; }, []);
  // Somebody else's template is filled in with its author's variables, so only those are offered.
  const own = !initial.id || initial.mine;
  const data = own ? vars.data : allData(vars.system, initial.variables ?? []);
  const text = `${form.subject}\n${form.body}`;
  const shared = form.user_ids.length + form.role_ids.length > 0;
  const answered = (initial.own_variables ?? []).filter((v) => v.shared !== null).map((v) => v.id);
  const going = extractFields(text).map((name) => findDatum(data, name)).filter((d, i, all) => d?.mine && !answered.includes(d.id) && all.indexOf(d) === i);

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
          ref={subject}
          type="text"
          aria-label="Asunto (opcional)"
          onFocus={() => { box.current = subject.current; }}
          className={styles.input}
          maxLength={500}
          value={form.subject}
          onChange={(e) => set({ subject: e.target.value })}
        />
      </label>
      <label className={styles.field}>
        <span className={styles.fieldName}>Mensaje</span>
        <textarea
          ref={message}
          aria-label="Mensaje"
          onFocus={() => { box.current = message.current; }}
          className={styles.textarea}
          required
          rows={8}
          maxLength={20000}
          placeholder="Ej: Hola {nombre}, te paso el presupuesto {numero}."
          value={form.body}
          onChange={(e) => set({ body: e.target.value })}
        />
      </label>
      <DataHelp
        box={box}
        text={text}
        onText={(value) => set({ [box.current === subject.current ? 'subject' : 'body']: value })}
        data={data}
        system={vars.system}
        valueOf={vars.valueOf}
        what="la plantilla"
        onCreated={own ? onCreated : null}
      />
      {people && <SharePicker people={people} value={form} onChange={set} />}
      {own && shared && going.length > 0 && (
        <p className={styles.hint} role="status">
          Al guardar te preguntamos si compartís lo que {going.length === 1 ? 'pone' : 'ponen'} {going.map((d) => `{${d.name}}`).join(', ')}. Mientras no digas que sí, a quienes reciban la plantilla se les pide el dato.
        </p>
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
 * @param {object} props.vars The user's variables (`useVariables`).
 * @param {() => void} props.onChange Something was saved or deleted: load them again.
 */
export default function TemplateManager({ templates, failed = false, vars, onChange }) {
  const { tienePermiso } = usePermisos();
  const canShare = tienePermiso('mail.share_templates');
  const [people, setPeople] = useState(null); // {users, roles}: who a template can be shared with
  const canShareVariables = tienePermiso('whatsapp.share_quick_replies');
  const [variablePeople, setVariablePeople] = useState(null); // the same, for the variables
  const [tab, setTab] = useState('templates');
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

  useEffect(() => {
    if (!canShareVariables) return undefined;
    let current = true;
    api
      .get('/text-variables/recipients')
      .then(({ data }) => current && setVariablePeople(data))
      .catch(() => current && setError('No se pudo cargar con quién compartir. Cerrá y volvé a abrir.'));
    return () => {
      current = false;
    };
  }, [canShareVariables]);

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

  const answer = (template, variable, share) =>
    run(async () => {
      const { user_ids, role_ids } = variable;
      try {
        await api.put(`/mail/templates/${template.id}/variables/${variable.id}`, { share, user_ids, role_ids });
      } catch (err) {
        onChange(); // refused because others receive it now: read again, to be asked about them
        throw err;
      }
    }, 'No se pudo guardar');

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
          vars={vars}
          busy={busy}
          onSave={save}
          onCreated={onChange}
          onCancel={() => {
            setEditing(null);
            setError(null);
          }}
        />
        {alert}
      </div>
    );
  }

  const head = (
    <>
      <div className={variables.tabs} role="tablist" aria-label="Plantillas y variables">
        {TABS.map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} className={variables.tab} onClick={() => { setTab(key); setDeleting(null); setError(null); }}>
            {label}
          </button>
        ))}
      </div>
      <OwnVariableQuestions texts={templates} nameOf={nameOf} disabled={busy} onAnswer={answer} />
    </>
  );
  if (tab === 'variables') {
    const usesOf = (v) => templates.filter((t) => (t.variables ?? []).some((x) => x.id === v.id)).map(nameOf);
    return (
      <div className={styles.manager}>
        {head}
        {alert}
        <VariableManager vars={vars} people={variablePeople} usesOf={usesOf} onChange={onChange} />
      </div>
    );
  }

  return (
    <div className={styles.manager}>
      {head}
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
              <OwnVariableAnswers text={t} nameOf={nameOf} disabled={busy} onAnswer={answer} />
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
