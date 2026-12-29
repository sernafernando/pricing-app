import { useState } from 'react';
import { AlertTriangle, History, Info, X } from 'lucide-react';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from '../compras/ModalCorregirPedido.module.css';
import { sameProducts, totals } from './amounts';
import OrderLines from './OrderLines';
import Papers from './Papers';
import ProductSearch from './ProductSearch';
import { linesToSend, papersOf, papersToSend, URL } from './orderFields';
import { postStep } from './postStep';
import own from './OrderLines.module.css';
import useLines from './useLines';

/** Cancels an approved order and makes the one that takes its place. `onClose(newOrder | null)`. */
export default function OrderCorrect({ order, options, onClose }) {
  const [form, setForm] = useState(() => papersOf(order));
  const [reason, setReason] = useState('');
  const { lines, setLines, add } = useLines(order, options.warehouses);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const again = !sameProducts(order.lines, lines);
  const moved = lines.some((l, i) => l.warehouse_id !== order.lines[i]?.warehouse_id);
  const title = `Corregir pedido ${order.number}`;

  const save = async (e) => {
    e.preventDefault();
    if (reason.trim().length < 5) {
      setError('El motivo de la corrección debe tener al menos 5 caracteres.');
      return;
    }
    if (lines.length === 0) {
      setError('Agregá al menos un producto.');
      return;
    }
    setSaving(true);
    setError(null);
    const sent = { ...papersToSend(form), reason: reason.trim() };
    // Sent only if they changed: the server takes today's VAT of each product it is given.
    if (again || moved) sent.lines = linesToSend(lines);
    try {
      const { data } = await postStep(`${URL}/${order.id}/corregir`, sent);
      onClose(data);
    } catch (err) {
      setError(apiErrorMessage(err, 'Error al corregir el pedido.'));
      setSaving(false);
    }
  };

  return (
    <div className={styles.modalOverlay}>
      <div className={`${styles.modalContent} ${own.dialog}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className={styles.modalHeader}>
          <span className={styles.modalTitle}><History size={18} /> {title}</span>
          <button className={styles.modalCloseBtn} onClick={() => onClose(null)} aria-label="Cerrar" type="button">
            <X size={18} />
          </button>
        </div>
        <div className={styles.contextBanner}>
          <Info size={14} />
          <span>
            Se crea un <strong>pedido nuevo</strong> con los cambios y el actual queda <strong>cancelado</strong>. Para
            cambiar la moneda, el proveedor o la empresa, cancelá el pedido y creá uno nuevo.
          </span>
        </div>
        <form onSubmit={save}>
          <div className={styles.formGroup}>
            <span className={styles.formLabel}>Productos</span>
            <ProductSearch onAdd={add} />
            <OrderLines lines={lines} amounts={totals(lines)} currency={order.currency} warehouses={options.warehouses} onChange={setLines} />
          </div>
          <Papers form={form} onChange={(name, value) => setForm((now) => ({ ...now, [name]: value }))} />
          <div className={styles.formGroupRequired}>
            <label className={styles.formLabel} htmlFor="order-reason">Motivo de la corrección *</label>
            <textarea
              id="order-reason"
              className={styles.textarea}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Por qué se corrige este pedido (mínimo 5 caracteres)"
              rows={2}
              maxLength={1000}
              required
            />
            <div className={styles.labelHint}>Queda en el historial de los dos pedidos.</div>
          </div>
          <div className={again ? styles.warningBanner : styles.infoGreenBanner} role="status">
            {again ? <AlertTriangle size={14} /> : <Info size={14} />}
            <span>
              {again ? 'Cambiaron los productos: hay que aprobarlo de nuevo.' : 'Los productos no cambian: el pedido nuevo sigue aprobado.'}
              {!again && moved && ' Si cambió el IVA de alguno, cambia el total y hay que aprobarlo de nuevo.'}
            </span>
          </div>
          {error && <div className={styles.errorBanner} role="alert">{error}</div>}
          <div className={styles.formActions}>
            <button type="button" className={styles.btnSecondary} onClick={() => onClose(null)} disabled={saving}>Cancelar</button>
            <button type="submit" className={styles.btnPrimary} disabled={saving}>
              {saving ? 'Guardando...' : 'Crear versión corregida'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
