import { useState } from 'react';
import { X } from 'lucide-react';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from '../compras/TabPedidosCompra.module.css';

/** Rejects or cancels an order, with its reason. `onConfirm({reason, action?})` answers a promise. */
export default function ReasonDialog({ title, reject = false, onConfirm, onClose }) {
  const [reason, setReason] = useState('');
  const [action, setAction] = useState('devolver_a_borrador');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const confirm = async () => {
    if (!reason.trim()) {
      setError('El motivo es requerido.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onConfirm({ reason: reason.trim(), ...(reject && { action }) });
    } catch (err) {
      setError(apiErrorMessage(err, 'Error al procesar la acción.'));
      setSaving(false);
    }
  };

  return (
    <div className={styles.modalOverlay}>
      <div className={styles.modalContent} role="dialog" aria-modal="true" aria-label={title}>
        <div className={styles.modalHeader}>
          <span className={styles.modalTitle}>{title}</span>
          <button type="button" className={styles.modalCloseBtn} onClick={onClose} aria-label="Cerrar">
            <X size={18} />
          </button>
        </div>
        {error && <div className={styles.errorBanner} role="alert">{error}</div>}
        {reject && (
          <div className={styles.formGroup}>
            <label className={styles.formLabel} htmlFor="reject-action">Acción</label>
            <select id="reject-action" className={styles.select} value={action} onChange={(e) => setAction(e.target.value)}>
              <option value="devolver_a_borrador">Rechazar, para que lo corrijan</option>
              <option value="cancelar_definitivo">Cancelar definitivamente</option>
            </select>
          </div>
        )}
        <div className={styles.formGroup}>
          <label className={styles.formLabel} htmlFor="step-reason">Motivo</label>
          <textarea
            id="step-reason"
            className={styles.textarea}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="Describí el motivo..."
            rows={3}
            maxLength={1000}
          />
        </div>
        <div className={styles.formActions}>
          <button type="button" className={styles.btnSecondary} onClick={onClose} disabled={saving}>Volver</button>
          <button type="button" className={styles.btnDanger} onClick={confirm} disabled={saving}>
            {saving ? 'Procesando...' : 'Confirmar'}
          </button>
        </div>
      </div>
    </div>
  );
}
