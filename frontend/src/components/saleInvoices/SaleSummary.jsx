import { dinero } from '../ventasFueraPdf/formato';
import { porcentaje } from '../../utils/ventaFueraPedido';
import styles from './SaleSummary.module.css';

/** A sale that is no longer a draft, as it was saved: nothing in it can be changed. `below`: what goes under each line. */
export default function SaleSummary({ sale, below = [] }) {
  const { cliente, vendedor, lineas, neto, iva, total } = sale;
  const documento = [cliente.documento_tipo, cliente.documento].filter(Boolean).join(' ');
  return (
    <div className={styles.summary}>
      <h3>Cliente</h3>
      <p>
        <strong>{cliente.nombre || 'Sin nombre'}</strong>
        <span>{[`N° ${cliente.cust_id}`, documento].filter(Boolean).join(' · ')}</span>
        <span>{[cliente.condicion_iva, cliente.localidad].filter(Boolean).join(' · ')}</span>
      </p>
      <h3>Vendedor</h3>
      <p>{vendedor?.nombre ?? '—'}</p>
      <h3>Productos</h3>
      <ul>
        {lineas.map((line, index) => (
          <li key={line.id}>
            <span className={styles.product}>
              {line.descripcion}
              <span>
                {line.codigo} · {line.cantidad} × {dinero(line.precio_con_iva)} con IVA {porcentaje(line.iva)}
                {line.shipping?.waived && ' · Bonificado'}
              </span>
            </span>
            <span className={styles.amount}>{dinero(line.subtotal_con_iva)}</span>
            {below[index]}
          </li>
        ))}
      </ul>
      <dl>
        <div>
          <dt>Neto</dt>
          <dd>{dinero(neto)}</dd>
        </div>
        {iva.map(({ tasa, importe }) => (
          <div key={tasa}>
            <dt>IVA {porcentaje(tasa)}</dt>
            <dd>{dinero(importe)}</dd>
          </div>
        ))}
        <div className={styles.total}>
          <dt>Total</dt>
          <dd>{dinero(total)}</dd>
        </div>
      </dl>
    </div>
  );
}
