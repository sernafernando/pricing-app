import { useRef, useState } from 'react';
import { ScanLine } from 'lucide-react';
import Message from '../serials/Message';
import serials from '../serials/Serials.module.css';
import { units } from '../serials/format';
import styles from './SaleUnits.module.css';
import { Chip } from './LineUnits';

/** How many: the ones that are left, unless it is changed. */
function Quantity({ most, label, button, onCount }) {
  const [text, setText] = useState(String(most));
  const quantity = Number(text);
  const valid = Number.isInteger(quantity) && quantity >= 1 && quantity <= most;
  return (
    <form
      className={styles.count}
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) onCount(quantity);
      }}
    >
      <input
        className={styles.quantity}
        inputMode="numeric"
        aria-label={label}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <button type="submit" className="btn-tesla outline-subtle-primary sm" disabled={!valid}>
        {button(valid ? quantity : null)}
      </button>
      {!valid && <span className={styles.wrong}>Poné un número de 1 a {most}.</span>}
    </form>
  );
}

/** The box without EAN: which one it is and how many there are. Who did it is written down. */
function WithoutEan({ products, onCount }) {
  const [chosen, setChosen] = useState('');
  const product = products.find(({ item_id: id }) => String(id) === chosen);
  return (
    <Message tone="warning" title="La caja no tiene EAN" text="Elegí el producto y contá. Queda anotado quién lo hizo a mano.">
      <select className={styles.product} aria-label="Producto sin EAN" value={chosen} onChange={(event) => setChosen(event.target.value)}>
        <option value="">Elegí el producto</option>
        {products.map(({ item_id: id, name, left }) => (
          <option key={id} value={id}>{name} (faltan {left})</option>
        ))}
      </select>
      {product && (
        <Quantity
          key={product.item_id}
          most={product.left}
          label={`Cuántos hay de ${product.name}`}
          button={(n) => `Sumar${n ? ` ${n}` : ''} a mano`}
          onCount={(n) => onCount(product, n)}
        />
      )}
    </Message>
  );
}

/** The products without serial that are not complete, each one once. */
function countable(lines) {
  const found = new Map();
  for (const part of lines.flatMap((line) => line.parts)) {
    const left = part.needed - part.counted;
    if (part.needs_serial || left <= 0) continue;
    found.set(part.item_id, { item_id: part.item_id, name: part.name, left: left + (found.get(part.item_id)?.left ?? 0) });
  }
  return [...found.values()];
}

function LeftOver({ item, onTakeOut, onStartOver }) {
  const extra = item.serials.length + item.counted;
  return (
    <Message
      tone="warning"
      title={`${extra === 1 ? 'Sobra' : 'Sobran'} ${extra} de lo pistoleado: ${item.name}`}
      text="La venta ya no lleva tantos. Sacá lo que sobra para poder facturar."
    >
      <span className={serials.chips}>
        {item.serials.map((tick) => <Chip key={tick.id} onRemove={() => onTakeOut(tick)} what={tick.serial}>{tick.serial}</Chip>)}
        {item.counted > 0 && (
          <Chip onRemove={() => onStartOver(item)} what={`lo contado de ${item.name}`}>{units(item.counted, 'contado', 'contados')}</Chip>
        )}
      </span>
    </Message>
  );
}

/** The scanning place of a sale: how many units are left and what each reading answers. `unsaved`: the sale on the
 * screen has changes that are not saved. */
export default function ScanPanel({ sale, unsaved = false, autoFocus = false }) {
  const { data, error, messages, refresh } = sale;
  const [code, setCode] = useState('');
  const [byHand, setByHand] = useState(false);
  const input = useRef(null);

  if (error && !data) {
    return (
      <div role="alert" className={serials.error}>
        {error}{' '}
        <button type="button" className="btn-tesla ghost sm" onClick={refresh}>Reintentar</button>
      </div>
    );
  }
  if (!data?.enabled) return null;
  if (data.problem) return <Message tone="warning" title="Todavía no se puede pistolear" text={data.problem} />;
  if (data.needed === 0 && data.left_over.length === 0) return null;

  const left = data.needed - data.done;
  const products = countable(data.lines);
  // The scanner types where the focus is: after a click it goes back to the field.
  const then = (action) => (...values) => {
    action(...values);
    input.current?.focus();
  };
  const submit = (event) => {
    event.preventDefault();
    sale.scan(code);
    setCode('');
    setByHand(false);
  };
  const last = messages.at(-1);
  return (
    <section className={serials.scan} aria-label="Pistoleo">
      <div className={serials.scanHead}>
        <strong>{left > 0 ? `${left === 1 ? 'Falta' : 'Faltan'} ${left} de ${units(data.needed, 'unidad', 'unidades')}` : 'Está todo pistoleado'}</strong>
        <span className={serials.muted}>{left > 0 ? data.missing : `${data.done} de ${data.needed}`}</span>
      </div>
      <div className={serials.bar}><span style={{ width: `${data.needed ? (100 * data.done) / data.needed : 100}%` }} /></div>
      {data.can_change && left > 0 && (
        <form className={styles.scanRow} onSubmit={submit}>
          <span className={serials.scanBox}>
            <ScanLine size={18} aria-hidden="true" />
            <input
              ref={input}
              className={serials.field}
              aria-label="Serie o EAN"
              placeholder="Serie, EAN o código de prearmado"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              maxLength={200}
              autoComplete="off"
              autoFocus={autoFocus}
            />
          </span>
          {products.length > 0 && (
            <button type="button" className="btn-tesla ghost" aria-expanded={byHand} onClick={() => setByHand(!byHand)}>No tiene EAN</button>
          )}
        </form>
      )}
      {unsaved && left > 0 && <p className={styles.note}>Se pistolea la venta como está guardada. Si cambiaste productos o cantidades, guardá primero.</p>}
      <div role="status" className={serials.messages}>
        {messages.map((message, index) => (
          <Message key={index} {...message}>
            {message === last && data.can_change && message.left > 0 && (
              <Quantity
                key={`${message.item_id} ${message.left}`}
                most={message.left}
                label="Cuántas quedan iguales"
                button={(n) => `Sumar${n ? ` ${n}` : ''} ${n === 1 ? 'igual' : 'iguales'}`}
                onCount={then((n) => sale.count({ item_id: message.item_id, name: message.title }, n, false))}
              />
            )}
            {message === last && message.choices?.length > 0 && (
              <span className={styles.count}>
                {message.choices.map((choice) => (
                  <button
                    key={choice.item_id}
                    type="button"
                    className="btn-tesla outline-subtle-primary sm"
                    onClick={then(() => sale.scan(message.code, choice.item_id))}
                  >
                    {choice.name}
                  </button>
                ))}
              </span>
            )}
          </Message>
        ))}
      </div>
      {data.can_change && byHand && products.length > 0 && (
        <WithoutEan
          products={products}
          onCount={then((product, n) => {
            sale.count(product, n, true);
            setByHand(false);
          })}
        />
      )}
      {data.can_change && data.left_over.map((item) => (
        <LeftOver key={item.item_id} item={item} onTakeOut={sale.takeOut} onStartOver={sale.startOver} />
      ))}
    </section>
  );
}
