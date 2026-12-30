import { useState } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import api from '../../services/api';
import mail from '../mail/Templates.module.css';
import Audience from './Audience';
import VariableForm from './VariableForm';
import styles from './TextVariables.module.css';

/** The "Variables" tab: mine and the shared ones. `usesOf(variable)`: the names of the saved texts that have it. */
export default function VariableManager({ vars, people, usesOf, onChange }) {
  const [view, setView] = useState(null); // null: the list; 'new'; or the one being edited
  const [deleting, setDeleting] = useState(null);
  const [error, setError] = useState(false);
  const [removing, setRemoving] = useState(false);
  const done = () => { setView(null); setDeleting(null); onChange(); };
  if (view) return <VariableForm initial={view === 'new' ? null : view} people={people} system={vars.system} onSaved={done} onCancel={() => setView(null)} />;
  const groups = [['Mías', vars.variables.filter((v) => v.mine)], ['Compartidas', vars.variables.filter((v) => !v.mine)]];
  const remove = (v) => {
    setRemoving(true);
    api.delete(`/text-variables/${v.id}`).then(done).catch(() => setError(true)).finally(() => setRemoving(false));
  };
  return (
    <div className={mail.manager}>
      <div className={mail.actions}>
        <button type="button" className={mail.primaryButton} onClick={() => setView('new')}><Plus size={14} aria-hidden="true" /> Nueva variable</button>
      </div>
      <p className={mail.hint}>Un nombre y un texto fijo. Escribí {'{'} en un chat o en un mail, o ponela en una respuesta rápida o en una plantilla, y entra su texto. Si lo cambiás acá, cambia en todas.</p>
      {error && <p className={styles.warn} role="alert">No se pudo borrar. Probá de nuevo.</p>}
      {vars.unread && (
        <p className={styles.warn} role="alert">
          No se pudieron leer tus variables. <button type="button" className={styles.link} onClick={vars.reload}>Reintentar</button>
        </p>
      )}
      {vars.variables.length === 0 && !vars.unread && <p className={mail.hint}>Todavía no creaste ninguna.</p>}
      {groups.filter(([, list]) => list.length > 0).map(([label, list]) => (
        <section key={label}>
          <h3 className={styles.group}>{label}</h3>
          <ul className={mail.list}>
            {list.map((v) => {
              const uses = deleting === v.id ? usesOf(v) : [];
              return (
                <li key={v.id} className={mail.row}>
                  <div className={mail.rowText}>
                    <code className={styles.name}>{`{${v.name}}`}</code>
                    <span className={styles.value}>{v.value}</span>
                    {!v.mine && <span className={mail.hint}>Compartida por {v.shared_by}</span>}
                    <Audience text={v} people={people} />
                    {deleting === v.id && (
                      <span className={styles.warn} role="alert">
                        {uses.length > 0 ? `Está en ${uses.join(', ')}. Si la borrás, ahí te va a pedir el dato.` : '¿Borrarla?'}
                        {v.user_ids.length + v.role_ids.length > 0 && ' También la pierden quienes la reciben.'}
                      </span>
                    )}
                  </div>
                  {v.can_edit && deleting !== v.id && (
                    <>
                      <button type="button" className={mail.iconButton} aria-label={`Editar {${v.name}}`} onClick={() => setView(v)}><Pencil size={14} /></button>
                      <button type="button" className={mail.iconButton} aria-label={`Borrar {${v.name}}`} onClick={() => { setDeleting(v.id); setError(false); }}><Trash2 size={14} /></button>
                    </>
                  )}
                  {deleting === v.id && (
                    <span className={mail.confirm}>
                      <button type="button" className={mail.button} disabled={removing} onClick={() => remove(v)}>Sí, borrar</button>
                      <button type="button" className={mail.quietButton} onClick={() => setDeleting(null)}>No</button>
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
