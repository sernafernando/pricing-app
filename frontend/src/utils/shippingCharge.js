import { CON_IVA, aValor, comoTexto } from './ventaFueraPedido';

/** What the customer pays for a shipment (`services/sale_shipping_charge` of the backend). Its price always has IVA. */

export const SIZE_NAMES = { chico: 'Chico', mediano: 'Mediano', grande: 'Grande' };

/** What the window has written. `on`: it is charged; `size` and `price` empty: the ones that Pricing knows. */
export const chargeForm = (charge, on) => ({
  on,
  size: charge?.size_by_hand ? charge.size : '',
  price: charge?.price_by_hand ? comoTexto(CON_IVA, charge.price) : null,
  waived: charge?.waived ?? false,
});

/** As the API takes it; undefined: nothing is said of it. A price that is not one stops the form (`priceProblem`). */
export const chargeBody = ({ on, size, price, waived }) =>
  on ? { size: size || null, price: price === null ? null : aValor(CON_IVA, price), waived } : undefined;

export const priceProblem = ({ on, price, waived }) =>
  on && !waived && price !== null && aValor(CON_IVA, price) === null ? 'Precio: por ejemplo 1.234,50' : null;
