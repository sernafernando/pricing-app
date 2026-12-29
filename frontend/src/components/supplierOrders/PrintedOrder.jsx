import { useEffect } from 'react';
import { createPortal } from 'react-dom';
import { formatMoneda } from '../compras/_shared/formatMoneda';
import { costText, percent } from './amounts';
import styles from './PrintedOrder.module.css';

const DAY = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'America/Argentina/Buenos_Aires' });

/** The sheet for the supplier: opens the browser's print window and calls `onDone` when it closes. Nothing internal is
 * in it: no notes, no users, no exchange rate. It is seen only on paper. */
export default function PrintedOrder({ order, onDone }) {
  useEffect(() => {
    const before = document.title;
    document.title = `Orden de compra ${order.number}`; // the name of the PDF
    window.addEventListener('afterprint', onDone);
    window.print();
    return () => {
      window.removeEventListener('afterprint', onDone);
      document.title = before;
    };
  }, [order.number, onDone]);

  const money = (amount) => formatMoneda(amount, order.currency);
  return createPortal(
    <div className={styles.sheet} data-print-sheet>
      <header>
        <div>
          <strong>{order.company_legal_name || order.company_name}</strong>
          {order.company_tax_id && <p>CUIT {order.company_tax_id}</p>}
          {order.company_address && <p>{order.company_address}</p>}
        </div>
        <div>
          <h1>Orden de compra</h1>
          <p>{order.number} · {DAY.format(new Date(order.created_at))}</p>
        </div>
      </header>
      <p><b>Proveedor:</b> {order.supplier_name}</p>
      <p>
        <b>Moneda:</b> {order.currency === 'USD' ? 'dólares' : 'pesos'}
        {order.payment_terms && <> · <b>Condición de pago:</b> {order.payment_terms}</>}
      </p>
      <table>
        <thead>
          <tr><th>Código</th><th>Producto</th><th>Cantidad</th><th>Costo sin IVA</th><th>Desc.</th><th>IVA</th><th>Subtotal</th></tr>
        </thead>
        <tbody>
          {order.lines.map((l) => (
            <tr key={l.id}>
              <td>{l.code}</td>
              <td>{l.name}</td>
              <td>{l.quantity}</td>
              <td>{costText(l.unit_cost, order.currency)}</td>
              <td>{Number(l.discount) ? percent(l.discount) : '—'}</td>
              <td>{percent(l.vat_rate)}</td>
              <td>{money(l.net)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <dl>
        <div><dt>Neto</dt><dd>{money(order.net)}</dd></div>
        {order.vat_by_rate.map((v) => <div key={v.rate}><dt>IVA {percent(v.rate)}</dt><dd>{money(v.amount)}</dd></div>)}
        <div><dt>Total</dt><dd>{money(order.total)}</dd></div>
      </dl>
    </div>,
    document.body,
  );
}
