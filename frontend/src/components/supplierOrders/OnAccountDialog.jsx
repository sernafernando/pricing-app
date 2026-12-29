import { useState } from 'react';
import { X } from 'lucide-react';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from '../compras/TabPedidosCompra.module.css';

/** Puts an approved order on account. `onConfirm()` answers a promise. */
export default function OnAccountDialog({ number, onConfirm, onClose }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const title = `Marcar cuenta corriente — #${number}`;
  const confirm = async () => {
    setSaving(true);
    setError(null);
    try {
      await onConfirm();
    } catch (err) {
      setError(apiErrorMessage(err, 'Error al marcar cuenta corriente.'));
      setSaving(false);
    }
  };
  return (
    <div className={styles.modalOverlay}>
      <div className={styles.modalContent} role="dialog" aria-modal="true" aria-label={title}>
        <div className={styles.modalHeader}>
          <span className={styles.modalTitle}>{title}</span>
          <button type="button" className={styles.modalCloseBtn} onClick={onClose} aria-label="Cerrar"><X size={18} /></button>
        </div>
        {error && <div className={styles.errorBanner} role="alert">{error}</div>}
        <p className={styles.tdSecondary}>El pago quedará diferido. El pedido pasará a depósito como cuenta corriente.</p>
        <div className={styles.formActions}>
          <button type="button" className={styles.btnSecondary} onClick={onClose} disabled={saving}>Cancelar</button>
          <button type="button" className={styles.btnSuccess} onClick={confirm} disabled={saving}>{saving ? 'Procesando...' : 'Confirmar'}</button>
        </div>
      </div>
    </div>
  );
}
