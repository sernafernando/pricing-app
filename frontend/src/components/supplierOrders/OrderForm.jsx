import { useState } from 'react';
import { X } from 'lucide-react';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from '../compras/ModalPedidoCompra.module.css';
import { totals } from './amounts';
import OrderLines from './OrderLines';
import Papers from './Papers';
import ProductSearch from './ProductSearch';
import { linesToSend, papersOf, papersToSend, rateOf, URL, withCurrent } from './orderFields';
import own from './OrderLines.module.css';
import useLines from './useLines';

/** Makes an order, or edits a draft (`order`). `onClose(saved)`. */
export default function OrderForm({ order = null, options, onClose }) {
  const [form, setForm] = useState(() => ({
    ...papersOf(order),
    company_id: order?.company_id ?? '',
    supplier_id: order?.supplier_id ?? '',
    currency: order?.currency ?? 'ARS',
    exchange_rate: rateOf(order),
  }));
  const { lines, setLines, add } = useLines(order, options.warehouses);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const change = (name, value) => setForm((now) => ({ ...now, [name]: value }));
  const title = order ? `Editar pedido ${order.number}` : 'Nuevo pedido';

  const save = async (e) => {
    e.preventDefault();
    if (lines.length === 0) {
      setError('Agregá al menos un producto.');
      return;
    }
    setSaving(true);
    setError(null);
    const sent = {
      ...papersToSend(form),
      company_id: Number(form.company_id),
      supplier_id: Number(form.supplier_id),
      currency: form.currency,
      exchange_rate: form.currency === 'USD' ? form.exchange_rate || null : null,
      lines: linesToSend(lines),
    };
    try {
      await (order ? api.put(`${URL}/${order.id}`, sent) : api.post(URL, sent));
      onClose(true);
    } catch (err) {
      setError(apiErrorMessage(err, 'Error al guardar el pedido.'));
      setSaving(false);
    }
  };

  const choice = (name, label, list) => (
    <div className={styles.formGroup}>
      <label className={styles.formLabel} htmlFor={`order-${name}`}>{label}</label>
      <select id={`order-${name}`} className={styles.select} value={form[name]} onChange={(e) => change(name, e.target.value)} required>
        {name !== 'currency' && <option value="">Seleccionar...</option>}
        {list.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
      </select>
    </div>
  );

  return (
    <div className={styles.modalOverlay}>
      <div className={`${styles.modalContent} ${own.dialog}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className={styles.modalHeader}>
          <span className={styles.modalTitle}>{title}</span>
          <button className={styles.modalCloseBtn} onClick={() => onClose(false)} aria-label="Cerrar" type="button">
            <X size={18} />
          </button>
        </div>
        <form onSubmit={save}>
          {choice('company_id', 'Empresa *', withCurrent(options.companies, order?.company_id, order?.company_name))}
          {choice('supplier_id', 'Proveedor *', withCurrent(options.suppliers, order?.supplier_id, order?.supplier_name))}
          {choice('currency', 'Moneda *', [{ id: 'ARS', name: 'ARS' }, { id: 'USD', name: 'USD' }])}
          {form.currency === 'USD' && (
            <div className={styles.formGroup}>
              <label className={styles.formLabel} htmlFor="order-rate">Tipo de cambio (ARS por 1 USD)</label>
              <input
                id="order-rate"
                type="number"
                step="0.000001"
                min="0.000001"
                className={styles.input}
                value={form.exchange_rate}
                onChange={(e) => change('exchange_rate', e.target.value)}
                placeholder="Ej: 1150.50"
              />
              <div className={styles.labelHint}>Si se deja vacío, al guardar se toma el TC del día (venta BNA).</div>
            </div>
          )}
          <div className={styles.formGroup}>
            <span className={styles.formLabel}>Productos *</span>
            <ProductSearch onAdd={add} />
            <OrderLines lines={lines} amounts={totals(lines)} currency={form.currency} warehouses={options.warehouses} onChange={setLines} />
          </div>
          <Papers form={form} onChange={change} />
          {error && <div className={styles.errorBanner} role="alert">{error}</div>}
          <div className={styles.formActions}>
            <button type="button" className={styles.btnSecondary} onClick={() => onClose(false)} disabled={saving}>Cancelar</button>
            <button type="submit" className={styles.btnSuccess} disabled={saving}>
              {saving ? 'Guardando...' : order ? 'Guardar cambios' : 'Crear pedido'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
