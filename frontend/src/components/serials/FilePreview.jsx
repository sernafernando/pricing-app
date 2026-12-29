import page from '../../pages/VentaFueraPedidos.module.css';
import StatusPill from '../kit/StatusPill';
import { units } from './format';
import { leftOutLines } from './leftOut';
import styles from './Serials.module.css';

function stockText({ enters, waiting }) {
  const left = waiting - enters;
  const had = `Suma ${enters} al stock. Había ${units(waiting, 'unidad', 'unidades')} sin serie`;
  if (left === 0) return `${had}: no queda ninguna.`;
  return `${had}: ${left === 1 ? 'queda 1, que no se vende' : `quedan ${left}, que no se venden`}.`;
}

function Ask({ question, options, onPick }) {
  return (
    <div className={styles.ask}>
      <span>{question}</span>
      {options.map(({ id, label }) => (
        <button key={id} type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => onPick(id)}>{label}</button>
      ))}
    </div>
  );
}

function Column({ column, onAnswer }) {
  const { enters, blocked, products, purchases, numbers, in_gbp: inGbp } = column;
  const waits = products.length > 0 || purchases.length > 0;
  const lines = blocked || waits ? [] : leftOutLines(column.left_out);
  if (numbers > 0) {
    lines.push(`${numbers === 1 ? 'Entra 1 que es número: si empezaba' : `Entran ${numbers} que son números: si empezaban`} con cero, Excel se lo sacó. Fijate antes de cargar`);
  }
  if (inGbp > 0) lines.push(`${inGbp === 1 ? 'Entra 1 que GBP tiene' : `Entran ${inGbp} que GBP tiene`} en otro producto o ya salida. Revisá que sean de estas cajas`);
  let title = column.name || 'EAN sin producto';
  if (products.length > 0) title = 'EAN de dos productos';
  let tone = 'danger';
  if (enters > 0) tone = column.left_out.length > 0 ? 'warning' : 'success';

  return (
    <li className={styles.row}>
      <div className={styles.rowHead}>
        <span>
          <strong>{title}</strong>
          <small>
            {[column.column && `Columna ${column.column}`, column.code && `EAN ${column.code}`, column.purchase && `Compra ${column.purchase}`, `${column.found} en el archivo`]
              .filter(Boolean)
              .join(' · ')}
          </small>
        </span>
        <StatusPill tone={tone} variant="soft">
          {enters > 0 ? `${enters === 1 ? 'Entra' : 'Entran'} ${enters}` : 'No entra ninguna'}
        </StatusPill>
      </div>
      {lines.length > 0 && <ul className={styles.out}>{lines.map((line) => <li key={line}>{line}</li>)}</ul>}
      {enters > 0 && <p className={page.nota}>{stockText(column)}</p>}
      {blocked && <p className={styles.error}>{blocked}</p>}
      {products.length > 0 && (
        <Ask
          question="¿De cuál son?"
          options={products.map((one) => ({ id: one.item_id, label: one.name }))}
          onPick={(id) => onAnswer({ item_id: id })}
        />
      )}
      {purchases.length > 0 && (
        <Ask
          question="¿De qué compra son?"
          options={purchases.map((one) => ({ id: one.pedido_id, label: `Compra ${one.number}, ${one.supplier}: faltan ${one.missing}` }))}
          onPick={(id) => onAnswer({ pedido_id: id })}
        />
      )}
    </li>
  );
}

/** How the file would be loaded, product by product. */
export default function FilePreview({ columns, onAnswer }) {
  return (
    <>
      <h3>Así quedaría. Todavía no se guardó nada</h3>
      <ul className={styles.rows}>
        {columns.map((column, index) => <Column key={column.column ?? index} column={column} onAnswer={(answer) => onAnswer(index, answer)} />)}
      </ul>
    </>
  );
}
