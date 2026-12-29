import table from '../compras/TabRecepcionDeposito.module.css';
import StatusPill from '../kit/StatusPill';
import { progressText } from './format';
import { arrival } from './reception';
import styles from './Serials.module.css';

function Arrival({ line }) {
  if (line.arrived === 0) return <StatusPill tone="neutral" variant="soft">Sin contar</StatusPill>;
  return line.missing > 0 ? (
    <StatusPill tone="warning" variant="soft">Faltan {line.missing} de {line.ordered}</StatusPill>
  ) : (
    <StatusPill tone="success" variant="soft">Llegaron {line.arrived} de {line.ordered}</StatusPill>
  );
}

/** How many serials a line has, of `arrival`; `onSerials` goes to load the ones it misses. */
export function LineSerials({ line, onSerials }) {
  if (line.serials === null) return <span className={styles.muted}>No lleva</span>;
  if (line.arrived === 0) return <span className={styles.muted}>Lleva serie</span>;
  if (line.pending === 0) return <StatusPill tone="success" variant="soft">{progressText(line)}</StatusPill>;
  return onSerials ? (
    <button type="button" className="btn-tesla outline-subtle-primary sm" aria-label={`${progressText(line)}: ${line.name}`} onClick={onSerials}>
      {progressText(line)}
    </button>
  ) : (
    <StatusPill tone="warning" variant="soft">{progressText(line)}</StatusPill>
  );
}

/** The lines of a purchase whose serials are loaded here: how many arrived, how many have their serial, and so how many
 * are in stock. `counts`: what is being counted now, by line. `onSerials`: to load them, for who can. */
export default function ReceptionLines({ orderId, lines, counts, onCount, onSerials }) {
  return (
    <div className={`${table.tableWrapper} ${styles.arrivals}`}>
      <table className={table.itemTable}>
        <thead>
          <tr>
            <th>Ítem</th>
            <th>Cant. pedida</th>
            <th>Recibidas (tanda)</th>
            <th>Llegada</th>
            <th>Serie</th>
            <th>En stock</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((raw) => {
            const line = arrival(raw, counts);
            const done = line.left <= 0;
            const id = `qty-${orderId}-${line.podId}`;
            return (
              <tr key={line.podId}>
                <td>
                  <div className={table.itemNombre}>{line.name}</div>
                  <div className={table.itemCodigo}>#{line.code}{raw.deposito_nombre && ` · ${raw.deposito_nombre}`}</div>
                </td>
                <td className={table.tdRight} data-label="Pedidas">{line.ordered}</td>
                <td className={table.tdRight} data-label="Recibidas">
                  <input
                    id={id}
                    type="number"
                    min="0"
                    max={line.left}
                    step="1"
                    aria-label={`Recibidas de ${line.name}`}
                    className={`${table.inputCantidad} ${line.over ? table.inputError : ''}`}
                    aria-invalid={line.over}
                    aria-describedby={line.over ? `${id}-error` : undefined}
                    value={done ? line.before : (counts[line.podId] ?? '0')}
                    disabled={done || !onCount}
                    onFocus={(event) => event.target.select()}
                    onChange={(event) => onCount(line.podId, event.target.value)}
                  />
                  {!done && line.before > 0 && <small className={styles.before}>Ya contadas: {line.before}</small>}
                  {line.over && <small id={`${id}-error`} role="alert" className={styles.error}>Son más de las que faltan ({line.left})</small>}
                </td>
                <td><Arrival line={line} /></td>
                <td><LineSerials line={line} onSerials={onSerials} /></td>
                <td className={table.tdRight} data-label="En stock">{line.inStock}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
