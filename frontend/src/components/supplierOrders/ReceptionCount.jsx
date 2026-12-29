import { useEffect, useId, useRef, useState } from 'react';
import { ScanLine, Undo2 } from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import api from '../../services/api';
import PhoneTable from '../kit/PhoneTable';
import AdjuntosPanel from '../compras/AdjuntosPanel';
import PendingSerials from '../serials/PendingSerials';
import { LineSerials } from '../serials/ReceptionLines';
import UndoControl from '../serials/UndoControl';
import { arrival } from '../serials/reception';
import styles from '../compras/TabRecepcionDeposito.module.css';
import { unitsToSend, useBatch } from './reception';
import { URL } from './orderFields';
import own from './ReceptionCount.module.css';

function Arrived({ line, now }) {
  const total = line.counted + now;
  if (total === 0) return <span className={styles.badgeItems}>Sin contar</span>;
  if (total >= line.ordered) return <span className={styles.badgeControlado}>Llegaron {total} de {line.ordered}</span>;
  return <span className={styles.badgeConFaltantes}>Faltan {line.ordered - total} de {line.ordered}</span>;
}

/** A line with the names of today's reception, that the parts of its serials read. */
const asTodays = (line) => ({
  pod_id: line.line_id,
  item_nombre: line.name,
  item_code: line.code,
  pod_qty: line.ordered,
  cantidad_recibida_total: line.counted,
  saldo_pendiente: line.ordered - line.counted,
  serials: line.serials,
});

/** The count of what was received. Controlled, it is only read. `onStep(path, body)` sends it. With "Seriar productos" on
 * it waits for the serials: `onSerials(purchase)` goes to load them. */
export default function ReceptionCount({ reception, busy, onStep, onSerials }) {
  const { tienePermiso } = usePermisos();
  const id = useId();
  const { lines } = reception;
  const closed = reception.reception === 'controlado';
  const zero = Object.fromEntries(lines.map((l) => [l.line_id, '0']));
  const [batch, setBatch] = useBatch(lines, 'counted', () => '0');
  const [scanned, setScanned] = useState('');
  const [unknown, setUnknown] = useState(null);
  const [missing, setMissing] = useState('');
  const [notes, setNotes] = useState('');
  const [people, setPeople] = useState([]);
  const [responsible, setResponsible] = useState(String(reception.responsible_id));
  const inputs = useRef({});

  useEffect(() => {
    if (closed) return undefined;
    let live = true;
    api
      .get(`${URL}/responsables`)
      .then(({ data }) => live && setPeople(data))
      .catch(() => {}); // without the list, who follows it stays the same
    return () => {
      live = false;
    };
  }, [closed]);

  const left = (line) => line.ordered - line.counted;
  const quantity = (line) => Number(batch[line.line_id]);
  const over = (line) => quantity(line) > left(line);
  const units = unitsToSend(batch, lines, 'counted');
  const wrong = lines.some(over);
  const whole = lines.every((l) => quantity(l) === left(l));
  const { serials } = reception;
  const todays = lines.map(asTodays);
  const serialsPending = Boolean(serials?.on) && todays.some((l) => arrival(l, batch).pending > 0);
  // That nothing came can be said only of what was just received.
  const canBeMissing = missing.trim() && !whole && !wrong && (units.length > 0 || reception.reception === 'recibido');

  const send = async (more) => {
    if (await onStep('conteos', { lines: units, ...more, ...(notes.trim() && { notes: notes.trim() }) })) setNotes('');
  };
  /** What is being counted is saved first: a serial needs its unit to be here. */
  const load = async () => {
    if (!units.length || (await onStep('conteos', { lines: units, keep_open: true }))) onSerials(`N${reception.order_id}`);
  };
  const undoAll = async (loaded) => {
    // It says by itself why not; here it only closes the question.
    if (!(await onStep('undo-control-with-serials', { serials: loaded }))) throw new Error('not undone');
  };
  const scan = (e) => {
    e.preventDefault();
    const code = scanned.trim();
    if (!code) return;
    const line = lines.find((l) => l.ean === code || l.code.toLowerCase() === code.toLowerCase());
    setUnknown(line ? null : code);
    setScanned('');
    if (line) {
      inputs.current[line.line_id].focus();
      inputs.current[line.line_id].select();
    }
  };

  return (
    <>
      {reception.missing_text && (
        <div className={styles.noOcBanner}>
          <p className={styles.noOcBannerText}>
            <strong>Faltantes:</strong> {reception.missing_text}
            {reception.resolution && <><br /><strong>Resolución:</strong> {reception.resolution}</>}
          </p>
        </div>
      )}
      {!closed && (
        <form className={own.scan} onSubmit={scan}>
          <label htmlFor={`${id}-scan`}>Contá lo que llegó</label>
          <span className={own.hint}>El EAN te lleva a la línea</span>
          <div className={own.box}>
            <ScanLine size={18} aria-hidden="true" />
            <input id={`${id}-scan`} value={scanned} onChange={(e) => setScanned(e.target.value)} placeholder="Pistoleá el EAN de una caja" autoComplete="off" />
          </div>
          {unknown && <span className={own.unknown} role="alert">{unknown} no es de este pedido</span>}
        </form>
      )}
      <PhoneTable className={styles.tableWrapper}>
        <table className={styles.itemTable}>
          <thead>
            <tr>
              <th>Ítem</th>
              <th>Cant. pedida</th>
              {!closed && <th>Recibidas (tanda)</th>}
              <th>Llegada</th>
              {serials?.on && <><th>Serie</th><th>En stock</th></>}
            </tr>
          </thead>
          <tbody>
            {lines.map((line, index) => (
              <tr key={line.line_id}>
                <td>
                  <div className={own.name}>{line.name}</div>
                  <div className={styles.itemCodigo}>#{line.code} · {line.warehouse_name || 'Sin depósito'}</div>
                </td>
                <td className={styles.tdRight}>{line.ordered}</td>
                {!closed && (
                  <td className={styles.tdRight}>
                    <input
                      ref={(node) => {
                        inputs.current[line.line_id] = node;
                      }}
                      type="text"
                      inputMode="numeric"
                      className={`${styles.inputCantidad} ${over(line) ? styles.inputError : ''}`}
                      value={batch[line.line_id]}
                      disabled={busy || left(line) === 0}
                      aria-invalid={over(line)}
                      aria-label={`Recibidas de ${line.name}`}
                      onChange={(e) => /^\d*$/.test(e.target.value) && setBatch({ ...batch, [line.line_id]: e.target.value })}
                    />
                    {line.counted > 0 && <div className={own.hint}>Ya contadas: {line.counted}</div>}
                    {over(line) && <div className={styles.qtyErrorHint} role="alert">Excede saldo ({left(line)})</div>}
                  </td>
                )}
                <td><Arrived line={line} now={quantity(line)} /></td>
                {serials?.on && (
                  <>
                    <td>
                      <LineSerials line={arrival(todays[index], batch)} onSerials={onSerials && tienePermiso('deposito.load_serials') && !busy && !wrong ? load : null} />
                    </td>
                    <td className={styles.tdRight}>{arrival(todays[index], batch).inStock}</td>
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </PhoneTable>

      {serials?.on && !closed && <PendingSerials lines={todays} counts={batch} />}

      {!closed && (
        <>
          <div className={styles.observacionesInline}>
            <label htmlFor={`${id}-missing`} className={styles.observacionesLabel}>Texto de faltantes (requerido al marcar faltantes)</label>
            <textarea id={`${id}-missing`} className={styles.observacionesTextarea} placeholder="Describa los ítems faltantes…" value={missing} onChange={(e) => setMissing(e.target.value)} maxLength={1000} />
            {people.length > 0 && (
              <div className={styles.responsableField}>
                <label htmlFor={`${id}-who`} className={styles.observacionesLabel}>Responsable de faltantes</label>
                <select id={`${id}-who`} className={styles.responsableSelect} value={responsible} onChange={(e) => setResponsible(e.target.value)}>
                  {!people.some((p) => p.id === reception.responsible_id) && <option value={reception.responsible_id}>Quien está a cargo ahora</option>}
                  {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </div>
            )}
          </div>
          <div className={styles.observacionesInline}>
            <label htmlFor={`${id}-notes`} className={styles.observacionesLabel}>Observaciones (opcional)</label>
            <textarea id={`${id}-notes`} className={styles.observacionesTextarea} placeholder="Notas de control (opcional)…" value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={1000} />
            {tienePermiso('administracion.gestionar_ordenes_compra') && (
              <>
                <p className={styles.observacionesLabel}>Foto de control (opcional)</p>
                <AdjuntosPanel entidadTipo="supplier_order" entidadId={reception.order_id} canManage tipo="otro" />
              </>
            )}
          </div>
          <div className={styles.actionBar}>
            <div className={styles.actionBarLeft}>
              <button type="button" className={styles.btnSecondary} disabled={busy} onClick={() => setBatch(whole ? zero : Object.fromEntries(lines.map((l) => [l.line_id, String(left(l))])))}>
                {whole ? 'Desmarcar todo' : 'Marcar todo'}
              </button>
              <button type="button" className={styles.btnSecondary} disabled={busy || !units.length || wrong || (whole && !serialsPending)} onClick={() => send({ keep_open: true })}>
                Guardar y seguir después
              </button>
              {reception.reception === 'recibido' && lines.some((l) => l.counted > 0) && !serials?.loaded && (
                <button type="button" className={styles.btnSecondary} disabled={busy} onClick={() => onStep('revertir-control', {})}>
                  <Undo2 size={12} aria-hidden="true" /> Deshacer el control
                </button>
              )}
            </div>
            <div className={styles.actionBarRight}>
              <button type="button" className={styles.btnSecondary} disabled={busy || !canBeMissing} onClick={() => send({ missing_text: missing.trim(), responsible_id: Number(responsible) })}>
                Marcar con faltantes
              </button>
              <button type="button" className={styles.btnPrimary} disabled={busy || !whole || !units.length || serialsPending} onClick={() => send({})}>
                Marcar como controlado
              </button>
            </div>
          </div>
        </>
      )}
      {serials?.loaded > 0 && (
        <UndoControl state={reception.reception} serials={serials} undoAll={undoAll} onDone={() => {}} onFailed={() => {}} />
      )}
    </>
  );
}
