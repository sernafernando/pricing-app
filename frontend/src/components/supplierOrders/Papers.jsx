import styles from '../compras/ModalPedidoCompra.module.css';

const FIELDS = [
  ['payment_terms', 'Fecha pago (texto libre)', 'Ej: 30 días fecha factura', 200],
  ['payment_date', 'Fecha pago estimada'],
  ['invoice_number', 'Número de factura', 'FA-00012345', 50],
  ['invoice_documents', 'Factura/s', '0001-99', 500],
  ['order_documents', 'Pedido/s', 'PED-184465', 500],
];

/** The fields of an order that are not its products: `form` is `papersOf(order)`. */
export default function Papers({ form, onChange }) {
  return (
    <>
      {FIELDS.map(([name, label, placeholder, maxLength]) => (
        <div className={styles.formGroup} key={name}>
          <label className={styles.formLabel} htmlFor={`order-${name}`}>{label}</label>
          <input
            id={`order-${name}`}
            type={name === 'payment_date' ? 'date' : 'text'}
            className={styles.input}
            value={form[name]}
            onChange={(e) => onChange(name, e.target.value)}
            placeholder={placeholder}
            maxLength={maxLength}
          />
        </div>
      ))}
      <div className={styles.formGroup}>
        <label className={styles.checkboxLabel}>
          <input type="checkbox" checked={form.needs_pickup} onChange={(e) => onChange('needs_pickup', e.target.checked)} />
          <span>Requiere envío (retiro proveedor)</span>
        </label>
      </div>
      <div className={styles.formGroup}>
        <label className={styles.formLabel} htmlFor="order-notes">Observaciones</label>
        <textarea
          id="order-notes"
          className={styles.textarea}
          value={form.notes}
          onChange={(e) => onChange('notes', e.target.value)}
          placeholder="Notas internas, aclaraciones, referencias... No salen en la orden impresa."
          rows={3}
          maxLength={5000}
        />
      </div>
    </>
  );
}
