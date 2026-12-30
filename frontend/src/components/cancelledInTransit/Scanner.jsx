import { useRef, useState } from 'react';
import { ScanLine, Undo2 } from 'lucide-react';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import Message from '../serials/Message';
import serials from '../serials/Serials.module.css';
import * as requests from './api';
import styles from './CancelledInTransit.module.css';
import { ByHand, Condition } from './Dialogs';
import { Button, Carrier, Summary } from './Parts';

const TONES = { success: 'success', warning: 'warning', error: 'danger' };
const failed = (err) => ({
  kind: 'failed',
  tone: 'error',
  title: 'No se anotó',
  text: apiErrorMessage(err, 'No se pudo conectar. Pistolealo de nuevo.'),
});
const LOOSE = { kind: 'done', tone: 'success', title: 'Quedó en «Sin identificar»', text: 'Cuando se sepa de qué envío era, se le asigna desde ahí.' };
const UNDONE = { kind: 'done', tone: 'success', title: 'Deshecho', text: 'El envío volvió a donde estaba.' };

/** Which parcel it is. Who brought it is what the depot knows best, so it can be filtered by that. */
function Choices({ parcels, busy, onChoose }) {
  const [carrier, setCarrier] = useState('');
  const counts = new Map();
  parcels.forEach((p) => {
    const name = p.carrier?.name ?? 'Sin mensajería cargada';
    counts.set(name, (counts.get(name) ?? 0) + 1);
  });
  const shown = parcels.filter((p) => !carrier || (p.carrier?.name ?? 'Sin mensajería cargada') === carrier);
  return (
    <>
      {counts.size > 1 && (
        <select className={`${styles.select} ${styles.line}`} aria-label="Quién lo trajo" value={carrier} onChange={(event) => setCarrier(event.target.value)}>
          <option value="">¿Quién lo trajo? Todas</option>
          {[...counts].map(([name, n]) => <option key={name} value={name}>{name} ({n})</option>)}
        </select>
      )}
      {shown.map((parcel) => (
        <button key={parcel.shipping_id} type="button" className={styles.choice} disabled={busy} onClick={() => onChoose(parcel)}>
          <Summary parcel={parcel} />
        </button>
      ))}
    </>
  );
}

/** Reads the label, the serial or the EAN, says what it was, and offers what can be done about it. */
export default function Scanner({ onChanged }) {
  const [text, setText] = useState('');
  const [answer, setAnswer] = useState(null);
  const [busy, setBusy] = useState(false);
  // Read while the last one was being recorded: the depot has to read it again.
  const [missed, setMissed] = useState('');
  const [dialog, setDialog] = useState(null);
  const field = useRef(null);
  const { kind, parcel, code } = answer ?? {};
  const id = parcel?.shipping_id;

  // `still`: what can be done stays the same if it fails.
  const run = async (request, read, still) => {
    setBusy(true);
    try {
      setAnswer({ ...(await request()), code: read });
      onChanged();
    } catch (err) {
      setAnswer({ ...still, ...failed(err), ...(still && { kind: still.kind }), code: read });
    } finally {
      setBusy(false);
      field.current?.focus();
    }
  };
  const clear = () => {
    setAnswer(null);
    field.current?.focus();
  };
  const read = (event) => {
    event.preventDefault();
    const value = text.trim();
    if (!value) return;
    setText('');
    setMissed(busy ? value : '');
    if (busy) return;
    run(() => requests.scan(value, kind === 'back' ? id : null), value);
  };
  const mark = (shippingId, data) => run(() => requests.markReturned(shippingId, data), code);
  const loose = () => run(() => requests.addLoose(code).then(() => LOOSE), code);
  const takeOff = (label) => (
    <Button disabled={busy} onClick={() => run(() => requests.undo(id, 'returned').then(() => UNDONE), code)}>
      <Undo2 size={14} /> {label}
    </Button>
  );
  const otherSerial = (shippingId) => mark(shippingId, { method: 'serial', code_read: code, serial: code, condition: 'other_serial' });

  const actions = {
    back: () => (
      <>
        {answer.maybe_another_box && <Button primary disabled={busy} onClick={() => run(() => requests.scanAnotherBox(code, answer.unit_id), code, answer)}>Es otra caja</Button>}
        {!parcel?.back?.condition && parcel && <Button disabled={busy} onClick={() => setDialog({ condition: parcel })}>Vino vacía, rota o incompleta</Button>}
        {parcel && takeOff('Deshacer')}
      </>
    ),
    progress: () => (
      <>
        <Button primary disabled={busy} onClick={() => mark(id, { method: 'by_hand', condition: 'incomplete' })}>
          {parcel.units_read === 1 ? 'Volvió 1 sola' : `Volvieron ${parcel.units_read} solas`}
        </Button>
        {takeOff('Deshacer')}
      </>
    ),
    choose: () =>
      answer.choices.length === 1 ? (
        <Button onClick={clear}>No es ése</Button>
      ) : (
        <Button disabled={busy} onClick={loose}>No sé cuál es: anotarlo sin envío</Button>
      ),
    other_serial: () => (
      <>
        {parcel && <Button primary disabled={busy} onClick={() => otherSerial(id)}>Volvió con otra serie</Button>}
        <Button onClick={clear}>Leí mal, pistoleo de nuevo</Button>
        <Button disabled={busy} onClick={loose}>{parcel ? 'No es de ese envío' : 'No es de ninguno'}: anotarlo sin envío</Button>
      </>
    ),
    already: () => parcel && takeOff('Deshacer aquella lectura'),
    not_cancelled: () =>
      answer.can_mark && (
        <>
          <Button primary disabled={busy} onClick={() => mark(answer.shipping_id, { method: 'typed', code_read: code })}>Marcar Retornado igual</Button>
          <Button onClick={clear}>Dejarlo así</Button>
        </>
      ),
    unknown: () => (
      <>
        <Button primary disabled={busy} onClick={loose}>Anotarlo sin envío</Button>
        <Button disabled={busy} onClick={() => setDialog({ byHand: true })}>Buscar el envío a mano</Button>
      </>
    ),
  };
  const close = () => {
    setDialog(null);
    field.current?.focus();
  };
  const saved = (request, result) => async (...args) => {
    const done = await request(...args);
    setAnswer({ ...(result ?? done), code });
    close();
    onChanged();
  };

  return (
    <section className={`${serials.scan} ${styles.scan}`} aria-label="Pistolear lo que vuelve">
      <div className={serials.scanHead}>
        <strong>Pistoleá lo que volvió</strong>
        <span className={serials.muted}>Primero la etiqueta. Si no está o no se lee, la serie; si no, el EAN</span>
      </div>
      <form className={styles.row} onSubmit={read}>
        <span className={serials.scanBox}>
          <ScanLine size={18} aria-hidden="true" />
          <input
            ref={field}
            className={serials.field}
            aria-label="Etiqueta, serie o EAN"
            placeholder="Pistoleá, o escribí el número"
            value={text}
            maxLength={200}
            autoComplete="off"
            autoFocus
            onChange={(event) => setText(event.target.value)}
          />
        </span>
        <button type="button" className="btn-tesla ghost" disabled={busy} onClick={() => { setAnswer(null); setDialog({ byHand: true }); }}>No se lee nada</button>
      </form>
      <div role="status" className={serials.messages}>
        {missed && <Message tone="danger" title={`No se leyó ${missed}`} text="Todavía se estaba anotando el anterior. Pistolealo de nuevo." />}
        {answer && (
          <Message tone={TONES[answer.tone]} title={answer.title} text={answer.text}>
            {answer.settle && <strong className={styles.settle}>{answer.settle}</strong>}
            {parcel && kind !== 'choose' && <span className={styles.line}><Carrier carrier={parcel.carrier} /></span>}
            {kind === 'choose' && (
              <Choices
                key={code}
                parcels={answer.choices}
                busy={busy}
                onChoose={(p) => mark(p.shipping_id, { method: answer.method, code_read: code, chosen_among: answer.choices.length })}
              />
            )}
            {kind === 'other_serial' && !parcel && <Choices key={code} parcels={answer.choices} busy={busy} onChoose={(p) => otherSerial(p.shipping_id)} />}
            <span className={styles.options}>{actions[kind]?.()}</span>
          </Message>
        )}
      </div>
      {dialog?.byHand && (
        <ByHand
          start={kind === 'unknown' ? code : ''}
          onReturned={saved((shippingId, note) => requests.markReturned(shippingId, { method: 'by_hand', note }))}
          onLoose={saved((note) => requests.addLoose(null, note), LOOSE)}
          onClose={close}
        />
      )}
      {dialog?.condition && (
        <Condition parcel={dialog.condition} onSave={saved((data) => requests.markReturned(dialog.condition.shipping_id, data))} onClose={close} />
      )}
    </section>
  );
}
