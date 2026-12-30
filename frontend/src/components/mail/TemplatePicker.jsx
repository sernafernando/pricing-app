import { useEffect, useState } from 'react';
import { FileText } from 'lucide-react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import { useAuthStore } from '../../store/authStore';
import { unanswered } from '../textVariables/variables';
import variables from '../textVariables/TextVariables.module.css';
import TemplateManager from './TemplateManager';
import styles from './Templates.module.css';

/**
 * The composer's templates: choose one, and "Mis plantillas" to make them.
 *
 * @param {object} props
 * @param {ReturnType<typeof import('./useMailText').default>} props.mail
 * @param {ReturnType<typeof import('../textVariables/useVariables').default>} props.vars
 */
export default function TemplatePicker({ mail, vars }) {
  const [templates, setTemplates] = useState([]);
  const [failed, setFailed] = useState(false);
  const [version, setVersion] = useState(0); // reloads on opening "Mis plantillas" and after a change there
  const [chosen, setChosen] = useState('');
  const [toConfirm, setToConfirm] = useState(null); // it would replace what the user wrote
  const [managing, setManaging] = useState(false);
  const signedIn = useAuthStore((state) => Boolean(state.user)); // the dialog is not over the login page

  useEffect(() => {
    let current = true;
    api
      .get('/mail/templates')
      .then(({ data }) => {
        if (!current) return;
        setTemplates(Array.isArray(data) ? data : []);
        setFailed(false);
      })
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [version]);

  const applyTemplate = (template) => {
    setToConfirm(null);
    setChosen(String(template.id));
    mail.apply(template);
  };
  const choose = (id) => {
    const template = templates.find((t) => String(t.id) === id);
    if (!template) return;
    if (mail.wouldReplace(template)) setToConfirm(template);
    else applyTemplate(template);
  };

  const reload = () => {
    setVersion((v) => v + 1);
    vars.reload();
  };
  const openManager = () => {
    reload(); // someone else may have changed a shared one
    setManaging(true);
  };

  const groups = [
    ['Mías', templates.filter((t) => t.for_me && t.mine)],
    ['Compartidas conmigo', templates.filter((t) => t.for_me && !t.mine)],
  ].filter(([, list]) => list.length > 0);
  const stillThere = templates.some((t) => String(t.id) === chosen && t.for_me);

  const asked = templates.reduce((n, t) => n + unanswered(t).length, 0);

  return (
    <div className={styles.picker}>
      <div className={styles.pickerLine}>
        <label className={styles.pickerLabel}>
          <span className={styles.pickerName}>Plantilla</span>
          <select
            aria-label="Plantilla"
            className={styles.pickerSelect}
            value={toConfirm ? String(toConfirm.id) : stillThere ? chosen : ''}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="" disabled>
              Elegir plantilla…
            </option>
            {groups.map(([label, list]) => (
              <optgroup key={label} label={label}>
                {list.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <button type="button" className={styles.quietButton} onClick={openManager}>
          <FileText size={14} aria-hidden="true" /> Mis plantillas
        </button>
      </div>
      {asked > 0 && (
        <button type="button" className={variables.link} onClick={openManager}>
          {asked === 1 ? '1 dato tuyo por confirmar' : `${asked} datos tuyos por confirmar`}
        </button>
      )}
      {failed && <span className={styles.hint}>No se pudieron cargar las plantillas</span>}
      {toConfirm && (
        <div className={styles.confirm} role="group" aria-label="Reemplazar lo escrito">
          <span>La plantilla reemplaza lo que ya escribiste.</span>
          <button type="button" className={styles.button} onClick={() => applyTemplate(toConfirm)}>
            Reemplazar
          </button>
          <button type="button" className={styles.quietButton} onClick={() => setToConfirm(null)}>
            Cancelar
          </button>
        </div>
      )}
      <ModalTesla
        isOpen={managing && signedIn}
        onClose={() => setManaging(false)}
        title="Plantillas de mail"
        subtitle="Textos listos para usar, y tus variables. Escribí { en el mail para usarlas"
        size="lg"
        closeOnOverlay={false}
        closeOnEsc={false}
      >
        <TemplateManager templates={templates} vars={vars} failed={failed} onChange={reload} />
      </ModalTesla>
    </div>
  );
}
