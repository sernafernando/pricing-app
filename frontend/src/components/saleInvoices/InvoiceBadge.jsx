import StatusPill from '../kit/StatusPill';
import TestMark from './TestMark';
import { ISSUED, nameOf, stateOf } from './invoiceState';
import styles from './SaleInvoices.module.css';

/** The invoice of a sale, in the list of sales. */
export default function InvoiceBadge({ invoice }) {
  if (!invoice) return null;
  const { text, tone } = stateOf(invoice);
  return (
    <span className={styles.badge}>
      {invoice.estado === ISSUED ? (
        <>
          <span>
            {nameOf(invoice)}
            {invoice.acreditada && ' · con nota de crédito'}
          </span>
          <TestMark environment={invoice.ambiente} />
        </>
      ) : (
        <StatusPill tone={tone} variant="soft">
          Factura: {text.toLowerCase()}
        </StatusPill>
      )}
    </span>
  );
}
