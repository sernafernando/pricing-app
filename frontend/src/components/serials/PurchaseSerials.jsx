import { useRef, useState } from 'react';
import { Check, CircleAlert, CircleCheck, ScanLine, X } from 'lucide-react';
import useSerialLoading from '../../hooks/useSerialLoading';
import page from '../../pages/VentaFueraPedidos.module.css';
import StatusPill from '../kit/StatusPill';
import { dayOf, progressText, purchaseState, units } from './format';
import styles from './Serials.module.css';

// A purchase can bring hundreds: the empty places are only a hint of how many are left.
const MAX_EMPTY = 12;

function Message({ tone, title, text }) {
  const Icon = tone === 'success' ? CircleCheck : CircleAlert;
  return (
    <p className={`${styles.msg} ${styles[tone]}`}>
      <Icon size={18} aria-hidden="true" />
      <span><strong>{title}</strong>{text}</span>
    </p>
  );
}

function ScanBox({ active, messages, onScan, inputRef }) {
  const [code, setCode] = useState('');
  const loaded = active.arrived - active.pending;
  const submit = (event) => {
    event.preventDefault();
    onScan(code);
    setCode('');
  };
  return (
    <section className={styles.scan} aria-label="Pistoleo">
      <div className={styles.scanHead}>
        <strong>{active.name}: {active.pending > 0 ? progressText(active).toLowerCase() : `${progressText(active)}, listo`}</strong>
        <span className={styles.muted}>Pistoleá el EAN para cambiar de producto</span>
      </div>
      <div className={styles.bar}><span style={{ width: `${Math.min(100, (100 * loaded) / active.arrived)}%` }} /></div>
      <form className={styles.scanBox} onSubmit={submit}>
        <ScanLine size={18} aria-hidden="true" />
        <input
          ref={inputRef}
          className={styles.field}
          aria-label="Serie o EAN"
          placeholder="Pistoleá la serie de la caja"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          maxLength={200}
          autoComplete="off"
          autoFocus
        />
      </form>
      <div role="status" className={styles.messages}>
        {messages.map((message, index) => <Message key={index} {...message} />)}
      </div>
    </section>
  );
}

function Line({ line, isActive, onChoose, onTakeOut }) {
  const empty = Math.min(line.pending, MAX_EMPTY);
  return (
    <li className={`${styles.row} ${isActive ? styles.active : ''}`}>
      <div className={styles.rowHead}>
        <span>
          <button type="button" className={styles.name} aria-pressed={isActive} onClick={() => onChoose(line)}>{line.name}</button>
          <small>
            {line.code} · {line.arrived === 1 ? 'Llegó' : 'Llegaron'} {line.arrived} · En stock {line.units.length}
            {line.pending > 0 && ` · ${line.pending} sin serie, todavía no se ${line.pending === 1 ? 'vende' : 'venden'}`}
          </small>
        </span>
        <StatusPill tone={line.pending > 0 ? 'warning' : 'success'} variant="soft">{progressText(line)}</StatusPill>
      </div>
      <div className={styles.chips}>
        {line.units.map((unit) => (
          <span key={unit.id} className={styles.chip}>
            <Check size={13} aria-hidden="true" /> {unit.serial}
            <button type="button" aria-label={`Quitar ${unit.serial}`} title="Quitar" onClick={() => onTakeOut(unit)}>
              <X size={12} aria-hidden="true" />
            </button>
          </span>
        ))}
        {Array.from({ length: empty }, (_, index) => <span key={index} className={`${styles.chip} ${styles.empty}`}>Falta la serie</span>)}
        {line.pending > empty && <span className={`${styles.chip} ${styles.empty}`}>y {line.pending - empty} más</span>}
      </div>
    </li>
  );
}

/** One purchase: the scanning place and its products with the serials they have. */
export default function PurchaseSerials({ purchaseId, operatorId, onBack }) {
  const { purchase, error, active, choose, messages, scan, takeOut, keyOf } = useSerialLoading(purchaseId, operatorId);
  const input = useRef(null);
  // The scanner types where the focus is: after a click it goes back to the field.
  const then = (action) => (value) => {
    action(value);
    input.current?.focus();
  };
  const other = <button type="button" className="btn-tesla ghost sm" onClick={onBack}>Elegir otra compra</button>;

  if (!purchase) {
    return (
      <section className={page.tarjeta}>
        {error ? <p role="alert" className={styles.error}>{error}</p> : <p className={page.nota}>Cargando…</p>}
        {other}
      </section>
    );
  }
  return (
    <section className={page.tarjeta}>
      <h2>Compra N° {purchase.number}, {purchase.supplier}</h2>
      <div className={styles.receipt}>
        <span>
          Llegó el {dayOf(purchase.arrived_on)} · {units(purchase.products, 'producto lleva', 'productos llevan')} serie · {purchaseState(purchase)}
        </span>
        {other}
      </div>
      {active && <ScanBox active={active} messages={messages} onScan={scan} inputRef={input} />}
      <ul className={styles.rows}>
        {purchase.lines.map((line) => (
          <Line key={keyOf(line)} line={line} isActive={line === active} onChoose={then(choose)} onTakeOut={then(takeOut)} />
        ))}
      </ul>
    </section>
  );
}
