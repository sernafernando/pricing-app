import { Trash2 } from 'lucide-react';
import PhoneTable from '../kit/PhoneTable';
import { formatMoneda } from '../compras/_shared/formatMoneda';
import detail from '../compras/ModalPedidoDetalle.module.css';
import form from '../compras/ModalPedidoCompra.module.css';
import { costText, percent } from './amounts';
import { withCurrent } from './orderFields';
import styles from './OrderLines.module.css';

/** The products of an order. `onChange(lines)` and `warehouses` make them editable. `amounts`: `{nets, net, vat, total}`. */
export default function OrderLines({ lines, amounts, currency, warehouses = [], onChange }) {
  const change = (key, name, value) => onChange(lines.map((l) => (l.key === key ? { ...l, [name]: value } : l)));
  const number = (line, name, label, limits, wide = false) => (
    <input
      type="number"
      className={`${form.input} ${wide ? styles.wide : styles.narrow}`}
      aria-label={`${label} de ${line.name}`}
      value={line[name]}
      onChange={(e) => change(line.key, name, e.target.value)}
      {...limits}
    />
  );
  return (
    <>
      <PhoneTable className={detail.tableWrapper}>
        <table className={detail.table}>
          <thead>
            <tr>
              <th>Producto</th>
              <th>Depósito</th>
              <th>Cantidad</th>
              <th>Costo sin IVA</th>
              <th>Desc. %</th>
              <th>IVA</th>
              <th>Subtotal</th>
              {onChange && <th aria-label="Quitar" />}
            </tr>
          </thead>
          <tbody>
            {lines.map((line, i) => (
              <tr key={line.key ?? line.id}>
                <td>
                  {line.name}
                  <div className={detail.tdSecondary}>#{line.code}</div>
                </td>
                <td>
                  {onChange ? (
                    <select
                      className={form.select}
                      aria-label={`Depósito de ${line.name}`}
                      value={line.warehouse_id}
                      onChange={(e) => change(line.key, 'warehouse_id', Number(e.target.value))}
                    >
                      {withCurrent(warehouses, line.warehouse_id, line.warehouse_name).map((w) => (
                        <option key={w.id} value={w.id}>{w.name}</option>
                      ))}
                    </select>
                  ) : (
                    line.warehouse_name || `#${line.warehouse_id}`
                  )}
                </td>
                <td className={detail.tdRight}>
                  {onChange ? number(line, 'quantity', 'Cantidad', { min: 1, max: 100000, step: 1, required: true }) : line.quantity}
                </td>
                <td className={detail.tdRight}>
                  {onChange
                    ? number(line, 'unit_cost', 'Costo', { min: 0, max: 100000000, step: '0.0001', required: true }, true)
                    : costText(line.unit_cost, currency)}
                </td>
                <td className={detail.tdRight}>
                  {onChange && number(line, 'discount', 'Descuento', { min: 0, max: 100, step: '0.01' })}
                  {!onChange && (Number(line.discount) ? percent(line.discount) : '—')}
                </td>
                <td className={detail.tdRight}>{percent(line.vat_rate)}</td>
                <td className={detail.tdRight}>{amounts.nets[i] === null ? '—' : formatMoneda(amounts.nets[i], currency)}</td>
                {onChange && (
                  <td>
                    <button
                      type="button"
                      className={form.modalCloseBtn}
                      aria-label={`Quitar ${line.name}`}
                      onClick={() => onChange(lines.filter((l) => l.key !== line.key))}
                    >
                      <Trash2 size={14} />
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </PhoneTable>
      <dl className={styles.totals}>
        <div><dt>Neto</dt><dd>{formatMoneda(amounts.net, currency)}</dd></div>
        {amounts.vat.map((v) => (
          <div key={v.rate}><dt>IVA {percent(v.rate)}</dt><dd>{formatMoneda(v.amount, currency)}</dd></div>
        ))}
        <div className={styles.total}><dt>Monto</dt><dd>{formatMoneda(amounts.total, currency)}</dd></div>
      </dl>
    </>
  );
}
