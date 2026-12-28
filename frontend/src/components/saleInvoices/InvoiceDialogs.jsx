import { useState } from 'react';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { dinero } from '../ventasFueraPdf/formato';
import { INVOICE, closeLabel, isTest, nameOf } from './invoiceState';
import styles from './SaleInvoices.module.css';

// As the service.
const MIN_TEXT = 3;
const MAX_REASON = 200;
const MAX_NOTE = 400;

/** Once: who it is for, how much, and that it is a test. */
export function IssueDialog({ data, sending, onConfirm, onClose }) {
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
          onConfirm={onConfirm}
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

/** A window that asks for a text. It stays open, with what was typed, when it could not be asked. */
function TextDialog({ title, label, max, confirmText, sending, error, onConfirm, onClose, warning, children }) {
  const [text, setText] = useState('');
  const close = () => !sending && onClose();

  return (
    <ModalTesla
      isOpen
      size="sm"
      title={title}
      onClose={close}
      footer={
        <ModalFooterButtons
          onCancel={close}
          onConfirm={() => onConfirm(text.trim())}
          confirmText={confirmText}
          confirmLoading={sending}
          confirmDisabled={text.trim().length < MIN_TEXT}
        />
      }
    >
      <div className={styles.dialog}>
        {children}
        <label htmlFor="invoice-text">{label}</label>
        <textarea
          id="invoice-text"
          className={styles.reason}
          rows={3}
          maxLength={max}
          value={text}
          disabled={sending}
          onChange={(e) => setText(e.target.value)}
        />
        {warning && <p className={styles.warning}>{warning}</p>}
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
      </div>
    </ModalTesla>
  );
}

/** There is no sale any more. Its shipment goes with it, unless it left. */
export function CancelSaleDialog({ saleId, ...props }) {
  return (
    <TextDialog
      title={`Anular la venta N° ${saleId}`}
      label="Motivo"
      max={MAX_REASON}
      confirmText="Anular la venta"
      warning="No se puede deshacer: para vender lo mismo hay que cargar otra venta."
      {...props}
    >
      <p>La venta queda anulada. Si tiene un envío que todavía no se pistoleó ni salió, también se cancela.</p>
    </TextDialog>
  );
}

/** The whole invoice, with its reason. */
export function CreditDialog({ invoice, environment, ...props }) {
  const test = isTest(environment);
  return (
    <TextDialog
      title="Nota de crédito"
      label="Motivo"
      max={MAX_REASON}
      confirmText={`Hacer la nota de crédito${test ? ' (prueba)' : ''}`}
      warning={test && 'Es una prueba: no tiene validez fiscal.'}
      {...props}
    >
      <p>
        Anula la <strong>{nameOf(invoice)}</strong> completa, por <strong className={styles.amount}>{dinero(invoice.total)}</strong>. Después
        podés corregir los datos y volver a facturar, o anular la venta. El envío queda como está.
      </p>
    </TextDialog>
  );
}

/** One that ARCA never answered, with what a person found about it. */
export function CloseDialog({ document, ...props }) {
  const invoice = document.clase === INVOICE;
  return (
    <TextDialog
      title={closeLabel(document)}
      label="Qué encontraste"
      max={MAX_NOTE}
      confirmText={closeLabel(document)}
      warning="Cerrala solo si ya comprobaste en ARCA que no se emitió, o que ya se anuló allá."
      {...props}
    >
      <p>
        Se cierra también en Odoo, para que no se pueda emitir más. Si allá figura emitida, queda emitida. Si puede haberse emitido y todavía
        no se resolvió, no la cierra: avisale a Sistemas.{' '}
        {invoice ? 'Después la venta se puede facturar de nuevo.' : 'Después se puede pedir otra.'}
      </p>
    </TextDialog>
  );
}
