import { useEffect, useId, useState } from 'react';
import { X } from 'lucide-react';
import { useDebounce } from '../../hooks/useDebounce';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import modal from '../TabEnviosFlex.module.css';
import Message from '../serials/Message';
import { readBoard } from './api';
import styles from './CancelledInTransit.module.css';
import { CONDITIONS } from './format';
import { Summary } from './Parts';

/** `onSave` throws what the server refused, which is shown here so nothing written is lost. */
function Dialog({ title, save, disabled, onSave, onClose, children }) {
  const id = useId();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await onSave();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar. Probá de nuevo.'));
      setBusy(false);
    }
  };
  return (
    <div className={modal.modalOverlay}>
      <form className={modal.modalContent} role="dialog" aria-modal="true" aria-labelledby={id} onSubmit={submit}>
        <div className={modal.modalHeader}>
          <h3 id={id}>{title}</h3>
          <button type="button" className={modal.modalClose} onClick={onClose} aria-label="Cerrar"><X size={18} /></button>
        </div>
        <div className={`${modal.modalBody} ${styles.dialog}`}>
          {children}
          {error && <div role="alert"><Message tone="danger" title="No se guardó" text={error} /></div>}
        </div>
        <div className={modal.modalFooter}>
          <button type="button" className="btn-tesla ghost" onClick={onClose}>Cancelar</button>
          <button type="submit" className="btn-tesla outline-subtle-primary" disabled={disabled || busy}>{save}</button>
        </div>
      </form>
    </div>
  );
}

const Note = ({ label, hint, value, onChange }) => (
  <label>
    {label}
    <textarea className={styles.input} rows={2} maxLength={1000} placeholder={hint} value={value} onChange={(event) => onChange(event.target.value)} />
  </label>
);

export function Lost({ parcel, onSave, onClose }) {
  const [note, setNote] = useState('');
  return (
    <Dialog title="Marcar como extraviado" save="Extraviado" onSave={() => onSave(note)} onClose={onClose}>
      <span><Summary parcel={parcel} /></span>
      <Note label="Nota (opcional)" hint="Ej: avisaron que no aparece" value={note} onChange={setNote} />
      <span className={styles.small}>
        Pasa a «Extraviados», para reclamárselo a {parcel.carrier?.name ?? 'la mensajería'}. Queda tu nombre y se puede
        deshacer. Si después aparece, se pistolea igual.
      </span>
    </Dialog>
  );
}

const TOLD = ['empty', 'broken', 'incomplete', 'wrong_product'];

export function Condition({ parcel, onSave, onClose }) {
  const [condition, setCondition] = useState(TOLD[0]);
  const [note, setNote] = useState('');
  return (
    <Dialog title="¿Cómo vino?" save="Guardar" onSave={() => onSave({ condition, note })} onClose={onClose}>
      <span><Summary parcel={parcel} /></span>
      <label>
        Estado
        <select className={styles.input} value={condition} onChange={(event) => setCondition(event.target.value)}>
          {TOLD.map((key) => <option key={key} value={key}>{CONDITIONS[key]}</option>)}
        </select>
      </label>
      <Note label="Contalo" hint="Ej: llegó cerrada y sin el equipo" value={note} onChange={setNote} />
      <span className={styles.small}>Queda como que volvió, con esto en rojo.</span>
    </Dialog>
  );
}

const NONE = 'none';

/** Nothing could be read, or something without a parcel is given its own (`assign`: it is already written down). */
export function ByHand({ start = '', assign = false, onReturned, onLoose, onClose }) {
  const [text, setText] = useState(start);
  const [note, setNote] = useState('');
  const [chosen, setChosen] = useState('');
  const [found, setFound] = useState({ text: null, parcels: [], total: 0 });
  const [error, setError] = useState('');
  const search = useDebounce(text.trim(), 300);
  useEffect(() => {
    if (!search) return undefined;
    let alive = true;
    readBoard({ view: 'open', search })
      .then((data) => {
        if (!alive) return;
        setError('');
        setFound({ text: search, parcels: data.parcels, total: data.total });
      })
      .catch((err) => alive && setError(apiErrorMessage(err, 'No se pudo buscar. Probá de nuevo.')));
    return () => {
      alive = false;
    };
  }, [search]);
  const parcels = search && found.text === search ? found.parcels : [];
  const look = (event) => {
    setText(event.target.value);
    // The one chosen may not be in sight any more.
    setChosen((now) => (now === NONE ? now : ''));
  };
  const missing = chosen === NONE && !note.trim();
  const save = () => (chosen === NONE ? onLoose([text.trim(), note.trim()].filter(Boolean).join('. ')) : onReturned(chosen, note));
  return (
    <Dialog
      title={assign ? 'Elegir su envío' : 'Buscarlo a mano'}
      save={chosen === NONE ? 'Anotarlo sin envío' : 'Volvió éste'}
      disabled={!chosen || missing}
      onSave={save}
      onClose={onClose}
    >
      <label>
        Qué sabés del paquete
        <input className={styles.input} value={text} onChange={look} autoFocus />
        <span className={styles.small}>Producto, serie, número de venta o parte del número de envío</span>
      </label>
      {error && <div role="alert"><Message tone="danger" title="No se pudo buscar" text={error} /></div>}
      <div className={styles.results}>
        {parcels.map((parcel) => (
          <label key={parcel.shipping_id} className={styles.found}>
            <input type="radio" name="parcel" checked={chosen === parcel.shipping_id} onChange={() => setChosen(parcel.shipping_id)} />
            <span><Summary parcel={parcel} /></span>
          </label>
        ))}
      </div>
      {search && found.text === search && found.total === 0 && <span className={styles.small}>Ningún envío cancelado coincide con eso.</span>}
      {found.total > parcels.length && parcels.length > 0 && <span className={styles.small}>Hay más: escribí algo más para achicar la lista.</span>}
      {!assign && (
        <label className={styles.found}>
          <input type="radio" name="parcel" checked={chosen === NONE} onChange={() => setChosen(NONE)} />
          <span>No lo encuentro<span className={styles.small}>Queda en «Sin identificar» con lo que escribas</span></span>
        </label>
      )}
      {!assign && (
        <Note label={chosen === NONE ? 'Qué es' : 'Por qué a mano (opcional)'} hint="Ej: sin etiqueta y la caja no tiene EAN" value={note} onChange={setNote} />
      )}
    </Dialog>
  );
}
