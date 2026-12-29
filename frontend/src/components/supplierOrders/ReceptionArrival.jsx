import { AlertTriangle } from 'lucide-react';
import PhoneTable from '../kit/PhoneTable';
import styles from '../compras/TabRecepcionDeposito.module.css';
import { unitsToSend, useBatch, wordsOf } from './reception';
import own from './ReceptionCount.module.css';

/** What arrives, in parts or whole. `onStep(path, body)` sends it. */
export default function ReceptionArrival({ reception, busy, onStep }) {
  const words = wordsOf(reception.needs_pickup);
  const { lines, arrival_stopped: stopped } = reception; // why no more can be received: only undone, as its row says
  const pending = (line) => line.ordered - line.arrived;
  // Offered as all that is pending, as today.
  const [batch, setBatch] = useBatch(lines, 'arrived', (line) => String(pending(line)));

  const covered = lines.every((l) => pending(l) === 0);
  const started = lines.some((l) => l.arrived > 0);
  const over = (line) => Number(batch[line.line_id]) > pending(line);
  const units = unitsToSend(batch, lines, 'arrived');
  const canSave = !stopped && units.length > 0 && !lines.some(over) && !covered;
  const canClose = !stopped && (!started || covered);

  return (
    <>
      {!stopped && (
        <div className={styles.noOcBanner} role="status">
          <AlertTriangle size={16} className={styles.noOcBannerIcon} />
          <p className={styles.noOcBannerText}>{words.banner}</p>
        </div>
      )}
      <div className={styles.noOcActions}>
        <button type="button" className={covered ? styles.btnSecondary : styles.btnPrimary} disabled={busy || !canSave} onClick={() => onStep('arribos', { lines: units })}>
          {words.save}
        </button>
        <button type="button" className={canClose ? styles.btnPrimary : styles.btnSecondary} disabled={busy || !canClose} onClick={() => onStep('recibido', {})}>
          {words.whole}
        </button>
      </div>
      <PhoneTable className={styles.tableWrapper}>
        <table className={styles.itemTable}>
          <thead>
            <tr>
              <th>Ítem</th>
              <th>Depósito</th>
              <th>Cant. pedida</th>
              <th>{words.already}</th>
              <th>{words.now}</th>
            </tr>
          </thead>
          <tbody>
            {lines.map((line) => (
              <tr key={line.line_id}>
                <td>
                  <div className={own.name}>{line.name}</div>
                  <div className={styles.itemCodigo}>#{line.code}</div>
                </td>
                <td>{line.warehouse_name || '—'}</td>
                <td className={styles.tdRight}>{line.ordered}</td>
                <td className={styles.tdRight}>
                  {line.arrived}
                  <span className={styles.itemCodigo}> / pendiente {pending(line)}</span>
                </td>
                <td className={styles.tdRight}>
                  <input
                    type="text"
                    inputMode="numeric"
                    className={`${styles.inputCantidad} ${over(line) ? styles.inputError : ''}`}
                    value={batch[line.line_id]}
                    disabled={busy || Boolean(stopped) || pending(line) === 0}
                    aria-invalid={over(line)}
                    aria-label={`${words.now} ${line.name}`}
                    onChange={(e) => /^\d*$/.test(e.target.value) && setBatch({ ...batch, [line.line_id]: e.target.value })}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </PhoneTable>
    </>
  );
}
