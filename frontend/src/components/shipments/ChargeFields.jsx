import { useEffect, useState } from 'react';
import api from '../../services/api';
import { SIZE_NAMES, priceProblem } from '../../utils/shippingCharge';
import { CON_IVA, comoTexto } from '../../utils/ventaFueraPedido';
import styles from '../TabPedidosExport.module.css';
import { dinero } from '../ventasFueraPdf/formato';
import { ShipmentField } from './ShipmentWindow';

const WAIT_MS = 300;
const FAILED = { failed: true, zone: null, size: null, price: null };

/** What the table says for the address that is written, or null while it is coming. */
function useQuote(url, { zip_code: zipCode, transporte_id: transport }, size) {
  const asked = JSON.stringify({ zip_code: zipCode.trim(), transporte_id: transport || undefined, size: size || undefined });
  const [answer, setAnswer] = useState({ asked: null, data: null });
  useEffect(() => {
    let current = true;
    const wait = setTimeout(() => {
      api.get(`${url}/precio`, { params: JSON.parse(asked) }).then(
        ({ data }) => current && setAnswer({ asked, data }),
        () => current && setAnswer({ asked, data: FAILED }),
      );
    }, WAIT_MS);
    return () => {
      current = false;
      clearTimeout(wait);
    };
  }, [url, asked]);
  return answer.asked === asked ? answer.data : null;
}

/**
 * What the customer is charged, in the shipment's window. `charge`: `utils/shippingCharge`. `saved`: what it was charged,
 * whose price stays while its zone and size do. `optional`: this one is only when it is asked for, because `another` is
 * charged already or because it was not until now.
 */
export default function ChargeFields({ url, form, charge, saved, optional, another, onChange }) {
  return (
    <>
      {optional && (
        <label className={styles.checkField}>
          <input type="checkbox" checked={charge.on} onChange={(e) => onChange({ on: e.target.checked })} />
          {another ? 'Cobrarle también este envío al cliente' : 'Cobrarle este envío al cliente'}
        </label>
      )}
      {charge.on && <Fields url={url} form={form} charge={charge} saved={saved} onChange={onChange} />}
    </>
  );
}

function Fields({ url, form, charge, saved, onChange }) {
  const quote = useQuote(url, form, charge.size);
  const size = charge.size || quote?.size || '';
  const kept =
    saved &&
    !saved.price_by_hand &&
    quote &&
    saved.zone === quote.zone &&
    (saved.size === size || (!charge.size && quote.price === null)); // the products have no size any more: it stays
  const price = kept ? saved.price : (quote?.price ?? null);
  return (
    <>
      <ShipmentField id="flex-size" label="Tamaño" hint={quote && sizeHint(charge.size, quote)}>
        <select
          id="flex-size"
          value={size}
          onChange={(e) => onChange({ size: e.target.value })}
          className={styles.formInput}
        >
          <option value="">— Elegí el tamaño —</option>
          {Object.entries(SIZE_NAMES).map(([value, name]) => (
            <option key={value} value={value}>
              {name}
            </option>
          ))}
        </select>
      </ShipmentField>
      <ShipmentField
        id="flex-price"
        label="Se le cobra al cliente, con IVA"
        hint={quote && priceHint(quote, size, price, charge.price, kept)}
        error={priceProblem(charge)}
      >
        <input
          id="flex-price"
          type="text"
          inputMode="decimal"
          value={charge.price ?? comoTexto(CON_IVA, price)}
          onChange={(e) => onChange({ price: e.target.value })}
          disabled={charge.waived}
          className={styles.formInput}
          autoComplete="one-time-code"
        />
      </ShipmentField>
      <label className={styles.checkField}>
        <input type="checkbox" checked={charge.waived} onChange={(e) => onChange({ waived: e.target.checked })} />
        Bonificar el envío: no se le cobra
      </label>
    </>
  );
}

function sizeHint(chosen, { failed, size }) {
  if (chosen) return 'Elegido a mano';
  if (failed) return null;
  return size ? 'Calculado con las medidas de los productos' : 'Un producto no tiene medidas: elegilo';
}

function priceHint({ zone, failed }, size, price, typed, kept) {
  if (typed === '' && price !== null) return `Vacío: se cobra el de la tabla, ${dinero(price)}`;
  if (typed) return price === null ? 'Precio a mano' : `Precio a mano. Borralo para usar el de la tabla: ${dinero(price)}`;
  if (failed) return 'No se pudo leer la tabla de precios. Al guardar se pone su precio.';
  if (kept) return 'El que ya tenía. Lo podés cambiar.';
  if (!zone) return 'Ese código postal no tiene zona: escribí el precio';
  if (!size) return 'Sale de la tabla cuando elijas el tamaño';
  if (price === null) return `No hay un precio para ${zone}, ${SIZE_NAMES[size].toLowerCase()}: escribilo`;
  return `${zone}, ${SIZE_NAMES[size].toLowerCase()}. Lo podés cambiar.`;
}
