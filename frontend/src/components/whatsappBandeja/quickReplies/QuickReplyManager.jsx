import { useEffect, useRef, useState } from 'react';
import { ClipboardPaste, Pencil, Plus, Save, Trash2 } from 'lucide-react';
import api from '../../../services/api';
import { usePermisos } from '../../../contexts/PermisosContext';
import mail from '../../mail/Templates.module.css';
import { extractFields } from '../../mail/knownFields';
import Audience from '../../textVariables/Audience';
import DataHelp from '../../textVariables/DataHelp';
import SharePicker from '../../textVariables/SharePicker';
import VariableManager from '../../textVariables/VariableManager';
import { allData, findDatum, toggle } from '../../textVariables/variables';
import { motivo } from '../formato';
import { OwnVariableAnswers, OwnVariableQuestions } from '../../textVariables/OwnVariables';
import { cleanShortcut, readPasted, sameShortcut } from './quickReplies';
import variables from '../../textVariables/TextVariables.module.css';
import styles from './QuickReplies.module.css';

const EMPTY = { shortcut: '', body: '', user_ids: [], role_ids: [] };
const PROBLEMS = { no_text: 'Le falta el texto', no_shortcut: 'Le falta el atajo', repeated: 'Atajo repetido en lo que pegaste' };

function Form({ initial, people, vars, onSave, onCancel, onCreated, error, saving }) {
  const [form, setForm] = useState(initial);
  const text = useRef(null);
  const set = (change) => setForm((f) => ({ ...f, ...change }));
  // Somebody else's reply is filled in with its author's variables, so only those are offered.
  const own = !initial.id || initial.mine;
  const data = own ? vars.data : allData(vars.system, initial.variables);
  const shared = form.user_ids.length + form.role_ids.length > 0;
  const going = extractFields(form.body).map((name) => findDatum(data, name)).filter((d) => d?.mine && !(initial.own_variables ?? []).some((v) => v.id === d.id && v.shared !== null));
  return (
    <form className={mail.form} onSubmit={(e) => { e.preventDefault(); onSave({ ...form, shortcut: cleanShortcut(form.shortcut) }); }}>
      <label className={mail.field}>
        <span className={mail.fieldName}>Atajo</span>
        <span className={styles.slash}>
          <span aria-hidden="true">/</span>
          <input type="text" aria-label="Atajo" className={mail.input} required maxLength={50} placeholder="precio" value={form.shortcut} onChange={(e) => set({ shortcut: e.target.value })} />
        </span>
      </label>
      <label className={mail.field}>
        <span className={mail.fieldName}>Mensaje</span>
        <textarea ref={text} aria-label="Mensaje" className={mail.textarea} required rows={6} maxLength={4096} value={form.body} onChange={(e) => set({ body: e.target.value })} />
      </label>
      <DataHelp box={text} text={form.body} onText={(body) => set({ body })} data={data} system={vars.system} valueOf={vars.valueOf} onCreated={own ? onCreated : null} />
      {people && <SharePicker people={people} value={form} onChange={set} />}
      {own && shared && going.length > 0 && (
        <p className={mail.hint} role="status">
          Al guardar te preguntamos si compartís lo que {going.length === 1 ? 'pone' : 'ponen'} {going.map((d) => `{${d.name}}`).join(', ')}. Mientras no digas que sí, a quienes reciban la respuesta se les pide el dato.
        </p>
      )}
      {error && <p className={styles.problem} role="alert">{error}</p>}
      <div className={mail.actions}>
        <button type="submit" className={mail.primaryButton} disabled={saving}><Save size={14} aria-hidden="true" /> Guardar</button>
        <button type="button" className={mail.quietButton} onClick={onCancel}>Cancelar</button>
      </div>
    </form>
  );
}

function Paste({ replies, vars, onSave, onCancel, error, saving }) {
  const [text, setText] = useState('');
  const [replace, setReplace] = useState([]);
  const box = useRef(null);
  const rows = readPasted(text).map((r) => ({ ...r, old: replies.find((x) => x.mine && sameShortcut(x.shortcut, r.shortcut)) }));
  const good = rows.filter((r) => !r.problem && (!r.old || replace.includes(r.shortcut)));
  return (
    <div className={mail.form}>
      <label className={mail.field}>
        <span className={mail.fieldName}>Pegá tus respuestas</span>
        <textarea
          ref={box}
          aria-label="Pegá tus respuestas"
          className={mail.textarea}
          rows={8}
          placeholder={'/precio\nHola {nombre}, el precio es…\n/horario\nAtendemos de lunes a viernes…'}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <span className={mail.hint}>El atajo en un renglón, con la barra, y abajo el texto. También sirven dos columnas copiadas de una planilla.</span>
      </label>
      <DataHelp box={box} text={text} onText={setText} data={vars.data} system={vars.system} valueOf={vars.valueOf} short />
      {rows.length > 0 && (
        <ul className={mail.list} aria-label="Lo que se va a guardar">
          {rows.map((r, i) => (
            <li key={i} className={styles.pasted}>
              <span className={styles.shortcut}>{r.shortcut ? `/${r.shortcut}` : '—'}</span>
              <span className={styles.pastedText}>{r.body || '—'}</span>
              {r.problem && <span className={styles.problem}>{PROBLEMS[r.problem]}: no se guarda</span>}
              {!r.problem && r.old && (
                <label className={styles.replace}>
                  <input type="checkbox" checked={replace.includes(r.shortcut)} onChange={() => setReplace((l) => toggle(l, r.shortcut))} /> Ya la tenés. Reemplazarla
                </label>
              )}
            </li>
          ))}
        </ul>
      )}
      {error && <p className={styles.problem} role="alert">{error}</p>}
      <div className={mail.actions}>
        <button type="button" className={mail.primaryButton} disabled={saving || good.length === 0} onClick={() => onSave(good.map(({ shortcut, body, old }) => ({ shortcut, body, replace: !!old })))}>
          <Save size={14} aria-hidden="true" /> {good.length === 1 ? 'Guardar 1 respuesta' : `Guardar ${good.length} respuestas`}
        </button>
        <button type="button" className={mail.quietButton} onClick={onCancel}>Cancelar</button>
      </div>
    </div>
  );
}

const nameOf = (reply) => `/${reply.shortcut}`;
const TABS = [['replies', 'Respuestas'], ['variables', 'Variables']];

/** "Mis respuestas", over the chat: mine, the shared ones, a new one, loading many by pasting them, and the variables. */
export default function QuickReplyManager({ replies, start, vars, onChange }) {
  const { tienePermiso } = usePermisos();
  const canShare = tienePermiso('whatsapp.share_quick_replies');
  const [people, setPeople] = useState(null);
  const [noPeople, setNoPeople] = useState(false); // they could not be read
  const [tab, setTab] = useState('replies');
  const [view, setView] = useState(start === 'new' ? EMPTY : start === 'paste' ? 'paste' : null); // null: the list; 'paste'; or the one being edited
  const [deleting, setDeleting] = useState(null);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (canShare) api.get('/text-variables/recipients').then(({ data }) => setPeople(data)).catch(() => setNoPeople(true));
  }, [canShare]);
  const go = (next) => { setView(next); setDeleting(null); setError(null); };
  const done = () => { go(null); onChange(); };
  const send = (request, failed = 'No se pudo guardar. Probá de nuevo.') => {
    setSaving(true);
    return request.then(done).catch((e) => setError(motivo(e, failed))).finally(() => setSaving(false));
  };
  const save = ({ shortcut, body, user_ids, role_ids }) => {
    const data = { shortcut, body, user_ids, role_ids };
    return send(view.id ? api.put(`/whatsapp/quick-replies/${view.id}`, data) : api.post('/whatsapp/quick-replies', data));
  };

  const answer = (reply, variable, share) => {
    const { user_ids, role_ids } = variable;
    // Refused because others receive it now: read again, to be asked about them.
    return send(api.put(`/whatsapp/quick-replies/${reply.id}/variables/${variable.id}`, { share, user_ids, role_ids }).catch((e) => { onChange(); throw e; }));
  };
  const questions = <OwnVariableQuestions texts={replies} nameOf={nameOf} disabled={saving} onAnswer={answer} />;

  if (view === 'paste') return <Paste replies={replies} vars={vars} error={error} saving={saving} onSave={(rows) => send(api.post('/whatsapp/quick-replies/many', rows))} onCancel={() => go(null)} />;
  const notice = noPeople && <p className={styles.problem} role="status">No se pudo leer con quién se puede compartir. Lo ya compartido queda igual: cerrá y abrí de nuevo para cambiarlo.</p>;
  if (view) return <>{notice}<Form initial={view} people={people} vars={vars} error={error} saving={saving} onSave={save} onCreated={onChange} onCancel={() => go(null)} /></>;
  const tabs = (
    <div className={variables.tabs} role="tablist" aria-label="Respuestas rápidas y variables">
      {TABS.map(([key, label]) => (
        <button key={key} type="button" role="tab" aria-selected={tab === key} className={variables.tab} onClick={() => { setTab(key); go(null); }}>{label}</button>
      ))}
    </div>
  );
  if (tab === 'variables') {
    const usesOf = (v) => replies.filter((r) => r.variables.some((x) => x.id === v.id)).map(nameOf);
    return <div className={mail.manager}>{tabs}{notice}{questions}{error && <p className={styles.problem} role="alert">{error}</p>}<VariableManager vars={vars} people={people} usesOf={usesOf} onChange={onChange} /></div>;
  }
  const groups = [['Mías', replies.filter((r) => r.mine)], ['Compartidas', replies.filter((r) => !r.mine)]];
  return (
    <div className={mail.manager}>
      {tabs}
      {notice}
      {questions}
      <div className={mail.actions}>
        <button type="button" className={mail.primaryButton} onClick={() => go(EMPTY)}><Plus size={14} aria-hidden="true" /> Nueva</button>
        <button type="button" className={mail.button} onClick={() => go('paste')}><ClipboardPaste size={14} aria-hidden="true" /> Pegar varias</button>
      </div>
      {error && <p className={styles.problem} role="alert">{error}</p>}
      {groups.filter(([, list]) => list.length > 0).map(([label, list]) => (
        <section key={label}>
          <h3 className={variables.group}>{label}</h3>
          <ul className={mail.list}>
            {list.map((r) => (
              <li key={r.id} className={mail.row}>
                <div className={mail.rowText}>
                  <span className={styles.shortcut}>/{r.shortcut}</span>
                  <span className={styles.preview}>{r.body}</span>
                  {!r.mine && <span className={mail.hint}>Compartida por {r.shared_by}</span>}
                  <Audience text={r} people={people} />
                  <OwnVariableAnswers text={r} nameOf={nameOf} disabled={saving} onAnswer={answer} />
                </div>
                {r.can_edit && deleting !== r.id && (
                  <>
                    <button type="button" className={mail.iconButton} aria-label={`Editar ${r.shortcut}`} onClick={() => go(r)}><Pencil size={14} /></button>
                    <button type="button" className={mail.iconButton} aria-label={`Borrar ${r.shortcut}`} onClick={() => setDeleting(r.id)}><Trash2 size={14} /></button>
                  </>
                )}
                {deleting === r.id && (
                  <span className={mail.confirm}>
                    <button type="button" className={mail.button} disabled={saving} onClick={() => send(api.delete(`/whatsapp/quick-replies/${r.id}`), 'No se pudo borrar. Probá de nuevo.')}>Sí, borrar</button>
                    <button type="button" className={mail.quietButton} onClick={() => setDeleting(null)}>No</button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
