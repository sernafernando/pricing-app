import { useState } from 'react';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { dinero } from '../ventasFueraPdf/formato';
import { isTest, nameOf } from './invoiceState';
import styles from './SaleInvoices.module.css';

const MAX_REASON = 200;

/** Once: who it is for, how much, and that it is a test. */
export function IssueDialog({ data, onConfirm, onClose }) {
  const [sending, setSending] = useState(false);
  const { receptor, total, ambiente } = data;
  const close = () => !sending && onClose();
  return (
    <ModalTesla
      isOpen
      size="sm"
      title="Facturar la venta"
      onClose={close}
      footer={
        <ModalFooterButtons
          onCancel={close}
          onConfirm={() => {
            setSending(true);
            onConfirm();
          }}
          confirmText={isTest(ambiente) ? 'Facturar (prueba)' : 'Facturar'}
          confirmLoading={sending}
        />
      }
    >
      <div className={styles.dialog}>
        <p>
          Factura para <strong>{receptor.nombre}</strong> ({receptor.documento_tipo} {receptor.documento},{' '}
          {receptor.condicion_iva}) por <strong className={styles.amount}>{dinero(total)}</strong>.
        </p>
        {isTest(ambiente) && <p className={styles.warning}>Es una prueba: no tiene validez fiscal.</p>}
      </div>
    </ModalTesla>
  );
}

/** The whole invoice, with its reason. It stays open, with what was typed, when it could not be asked. */
export function CreditDialog({ invoice, environment, onConfirm, onClose }) {
  const [reason, setReason] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const close = () => !sending && onClose();

  const confirm = async () => {
    setSending(true);
    setError(null);
    const problem = await onConfirm(reason.trim());
    if (!problem) return;
    setSending(false);
    setError(problem);
  };

  return (
    <ModalTesla
      isOpen
      size="sm"
      title="Nota de crédito"
      onClose={close}
      footer={
        <ModalFooterButtons
          onCancel={close}
          onConfirm={confirm}
          confirmText={isTest(environment) ? 'Hacer la nota de crédito (prueba)' : 'Hacer la nota de crédito'}
          confirmLoading={sending}
          confirmDisabled={!reason.trim()}
        />
      }
    >
      <div className={styles.dialog}>
        <p>
          Anula la <strong>{nameOf(invoice)}</strong> completa, por <strong className={styles.amount}>{dinero(invoice.total)}</strong>. Para corregir la
          venta hay que cargar una nueva.
        </p>
        <label htmlFor="credit-reason">Motivo</label>
        <textarea
          id="credit-reason"
          className={styles.reason}
          rows={3}
          maxLength={MAX_REASON}
          value={reason}
          disabled={sending}
          onChange={(e) => setReason(e.target.value)}
        />
        {isTest(environment) && <p className={styles.warning}>Es una prueba: no tiene validez fiscal.</p>}
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
      </div>
    </ModalTesla>
  );
}
