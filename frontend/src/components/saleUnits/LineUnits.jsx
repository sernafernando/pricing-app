import { Check, X } from 'lucide-react';
import StatusPill from '../kit/StatusPill';
import serials from '../serials/Serials.module.css';
import styles from './SaleUnits.module.css';

// A line can have hundreds: the empty places are only a hint of how many are left.
const MAX_EMPTY = 12;
const KINDS = {
  serial: ['seriados', 'Lleva serie'],
  ean: ['verificados', 'No lleva serie: se pistolea el EAN y salen del stock'],
  parts: ['partes', 'Se arma con estas partes'],
};
const doneOf = (part) => part.serials.length + part.counted;

/** `onRemove`: without it, it can't be taken out. */
export function Chip({ children, what, onRemove }) {
  return (
    <span className={serials.chip}>
      <Check size={13} aria-hidden="true" /> {children}
      {onRemove && (
        <button type="button" aria-label={`Quitar ${what}`} title="Quitar" onClick={onRemove}>
          <X size={12} aria-hidden="true" />
        </button>
      )}
    </span>
  );
}

function Empty({ children }) {
  return <span className={`${serials.chip} ${serials.empty}`}>{children}</span>;
}

function Chips({ part, canChange, onTakeOut, onStartOver }) {
  const left = part.needed - doneOf(part);
  if (part.needs_serial) {
    const places = Math.min(left, MAX_EMPTY);
    return (
      <div className={serials.chips}>
        {part.serials.map((tick) => (
          <Chip key={tick.id} what={tick.serial} onRemove={canChange && (() => onTakeOut(tick))}>
            {tick.serial}{tick.returned && ' (devuelta)'}
          </Chip>
        ))}
        {Array.from({ length: places }, (_, index) => <Empty key={index}>Falta la serie</Empty>)}
        {left > places && <Empty>y {left - places} más</Empty>}
      </div>
    );
  }
  return (
    <div className={serials.chips}>
      {part.counted > 0 && (
        <Chip what={`lo contado de ${part.name}`} onRemove={canChange && (() => onStartOver(part))}>
          {part.needed === 1 ? 'Verificado' : `EAN correcto, ${part.counted} ${part.counted === 1 ? 'sumado' : 'sumados'}`}
        </Chip>
      )}
      {left > 0 && <Empty>{left === 1 ? 'Falta' : 'Faltan'} {left}</Empty>}
    </div>
  );
}

/** What is scanned of a line of the sale: its own units, or the parts it is made of. */
export default function LineUnits({ line, sale }) {
  if (line.kind === 'none') return <p className={styles.units}>No es mercadería: no hay nada que pistolear.</p>;
  const needed = line.parts.reduce((sum, part) => sum + part.needed, 0);
  const done = line.parts.reduce((sum, part) => sum + doneOf(part), 0);
  const [word, explained] = KINDS[line.kind];
  const chips = { canChange: sale.data.can_change, onTakeOut: sale.takeOut, onStartOver: sale.startOver };
  return (
    <div className={styles.units} role="group" aria-label={`Unidades de ${line.name}`}>
      <div className={styles.head}>
        <StatusPill tone={done < needed ? 'warning' : 'success'} variant="soft">{done} de {needed} {word}</StatusPill>
        <span>{explained}</span>
      </div>
      {line.kind === 'parts' ? (
        <ul className={styles.parts}>
          {line.parts.map((part) => (
            <li key={part.item_id}>
              <div className={styles.part}>
                <span>{part.name}</span>
                <span>{doneOf(part)} de {part.needed}</span>
              </div>
              <Chips part={part} {...chips} />
            </li>
          ))}
        </ul>
      ) : (
        <Chips part={line.parts[0]} {...chips} />
      )}
    </div>
  );
}

/** The units of each line on the screen, by product: the same one in two lines is taken in order. */
export function unitsOfLines(data, itemIds) {
  const waiting = [...(data?.enabled && !data.problem ? data.lines : [])];
  return itemIds.map((itemId) => {
    const at = waiting.findIndex(({ item_id: id }) => id === itemId);
    return at < 0 ? null : waiting.splice(at, 1)[0];
  });
}
