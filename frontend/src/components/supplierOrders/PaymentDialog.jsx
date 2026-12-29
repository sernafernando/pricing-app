import { useEffect, useState } from 'react';
import { AlertTriangle, RefreshCw, Wallet, X } from 'lucide-react';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import { formatMoneda } from '../compras/_shared/formatMoneda';
import styles from '../compras/ModalEjecutarPago.module.css';
import { today } from './orderFields';

const GROUPS = [['cash', 'Cajas'], ['bank', 'Cuentas bancarias']];

/** Pays all or part of what is owed. `position` is fixed while it is open: pressing "Confirmar pago" again after a lost
 * answer asks for the same payment, and Odoo makes it once. `onPay(body)` answers a promise. */
export default function PaymentDialog({ number, owed, position, onPay, onClose }) {
  const [asked] = useState(position);
  const [sources, setSources] = useState(null);
  const [unread, setUnread] = useState(null); // why the sources could not be read
  const [reads, setReads] = useState(0);
  const [form, setForm] = useState({ source_id: '', amount: owed, date: today() });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let live = true;
    api
      .get('/administracion/compras-nuevas/fuentes-de-fondos')
      .then(({ data }) => live && setSources(data))
      .catch((err) => {
        if (live) setUnread(apiErrorMessage(err, 'No se pudieron leer las cajas y los bancos.'));
      });
    return () => {
      live = false;
    };
  }, [reads]);
  const readAgain = () => {
    setUnread(null);
    setReads((n) => n + 1);
  };

  const field = (name) => ({
    id: `payment-${name}`,
    value: form[name],
    onChange: (e) => setForm((now) => ({ ...now, [name]: e.target.value })),
    disabled: saving,
    required: true,
  });
  const pay = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await onPay({ ...form, source_id: Number(form.source_id), position: asked });
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo registrar el pago.'));
      setSaving(false);
    }
  };

  const title = `Registrar pago: ${number}`;
  return (
    <div className={styles.modalOverlay}>
      <div className={styles.modalContent} role="dialog" aria-modal="true" aria-label={title}>
        <div className={styles.modalHeader}>
          <span className={styles.modalTitle}>{title}</span>
          <button type="button" className={styles.modalCloseBtn} onClick={onClose} disabled={saving} aria-label="Cerrar">
            <X size={18} />
          </button>
        </div>
        <div className={styles.infoBox}>
          <div><span className={styles.infoLabel}>Falta pagar:</span> {formatMoneda(owed, 'ARS')}</div>
        </div>
        {error && <div className={styles.errorBanner} role="alert">{error}</div>}
        <form onSubmit={pay}>
          <div className={styles.formGroup}>
            <label className={styles.formLabel} htmlFor="payment-source_id">Fuente de fondos *</label>
            {!sources && !unread && <div className={styles.loading}>Cargando fuentes de fondos...</div>}
            {unread && (
              <div className={styles.warning} role="alert">
                <AlertTriangle size={14} /> {unread}{' '}
                <button type="button" className={styles.btnSecondary} onClick={readAgain}><RefreshCw size={12} /> Leer de nuevo</button>
              </div>
            )}
            {sources?.length === 0 && (
              <div className={styles.warning}><AlertTriangle size={14} /> No hay cajas ni bancos en Odoo para pagar.</div>
            )}
            {sources?.length > 0 && (
              <select className={styles.select} {...field('source_id')}>
                <option value="">Seleccionar...</option>
                {GROUPS.map(([type, label]) => {
                  const these = sources.filter((s) => s.type === type);
                  return these.length > 0 && (
                    <optgroup key={type} label={label}>
                      {these.map((s) => (
                        <option key={s.id} value={s.id} disabled={!s.ready || s.currency !== 'ARS'}>
                          {s.name} — saldo: {formatMoneda(s.balance, s.currency)}{!s.ready && ' — le falta su cuenta en Odoo'}
                        </option>
                      ))}
                    </optgroup>
                  );
                })}
              </select>
            )}
          </div>
          <div className={styles.formGroup}>
            <label className={styles.formLabel} htmlFor="payment-amount">Monto *</label>
            <input type="number" step="0.01" min="0.01" max={owed} className={styles.input} {...field('amount')} />
          </div>
          <div className={styles.formGroup}>
            <label className={styles.formLabel} htmlFor="payment-date">Fecha pago real *</label>
            <input type="date" max={today()} className={styles.input} {...field('date')} />
          </div>
          <div className={styles.formActions}>
            <button type="button" className={styles.btnSecondary} onClick={onClose} disabled={saving}>Cancelar</button>
            <button type="submit" className={styles.btnSuccess} disabled={saving || !sources?.length}>
              <Wallet size={14} /> {saving ? 'Procesando...' : 'Confirmar pago'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
