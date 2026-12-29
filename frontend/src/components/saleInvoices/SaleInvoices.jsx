import { useState } from 'react';
import { Link } from 'react-router-dom';
import { FileText, Loader2 } from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import { openBlob } from '../../utils/openBlob';
import StatusPill from '../kit/StatusPill';
import Message from '../serials/Message';
import { dinero, fecha } from '../ventasFueraPdf/formato';
import { CloseDialog, CreditDialog, IssueDialog } from './InvoiceDialogs';
import TestMark from './TestMark';
import { CLOSED, INVOICE, ISSUED, REFUSED, SENDING, closeLabel, environmentOf, isCredited, isTest, nameOf, stateOf } from './invoiceState';
import { useSaleInvoices } from './useSaleInvoices';
import styles from './SaleInvoices.module.css';

function Reasons({ reasons, linkCustomers }) {
  if (reasons.length === 0) return null;
  return (
    <div className={styles.reasons}>
      <p>Todavía no se puede facturar:</p>
      <ul>
        {reasons.map(({ texto, cust_id: customer }) => (
          <li key={texto}>
            {texto}
            {customer && linkCustomers && (
              <>
                {' '}
                <Link to={`/clientes?cliente=${customer}`}>Ver el cliente</Link>
              </>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function whoLooks({ necesita_persona: needsPerson, puede_resolver: maySolve, can_ask_again: mayAsk }) {
  if (maySolve) return 'Hace falta que la revises: fijate en ARCA si se emitió.';
  if (mayAsk) return 'Si tocás Preguntar de nuevo, sigue a tu nombre.';
  return needsPerson ? 'Ya le avisamos a un administrador para que lo revise.' : 'Lo seguimos preguntando.';
}

function Sending({ document }) {
  const invoice = document.clase === INVOICE;
  if (!document.sin_respuesta && !document.necesita_persona) {
    return (
      <p className={styles.sending}>
        <Loader2 size={16} aria-hidden="true" className={styles.spin} />
        <span>Pidiendo el CAE a ARCA… Podés salir de esta página: sigue igual.</span>
      </p>
    );
  }
  return (
    <p className={styles.warning}>
      Todavía no sabemos si se emitió.{' '}
      {whoLooks(document)}{' '}
      <strong>{invoice ? 'No la factures en otro lado.' : 'No hagas otra nota de crédito en otro lado.'}</strong>
    </p>
  );
}

function Figures({ document }) {
  const rows = [
    ['Fecha', fecha(document.fecha)],
    ['CAE', document.cae],
    ['Vence el CAE', fecha(document.cae_vence)],
    ['Neto', dinero(document.neto)],
    ['IVA', dinero(document.importe_iva)],
    ['Total', dinero(document.total)],
  ];
  return (
    <dl className={styles.figures}>
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Document({ document, environment, children }) {
  const { text, tone } = stateOf(document);
  return (
    <li className={styles.document}>
      <div className={styles.name}>
        <strong>{nameOf(document)}</strong>
        <StatusPill tone={tone} variant="soft">
          {text}
        </StatusPill>
        {document.numero && <TestMark environment={environment} />}
      </div>
      {document.estado === SENDING && <Sending document={document} />}
      {document.estado === REFUSED && <p className={styles.error}>{document.error || 'No dieron un motivo.'}</p>}
      {document.estado === ISSUED && <Figures document={document} />}
      {document.nota && (
        <p className={styles.found}>
          {document.estado === CLOSED ? 'La cerró' : 'La revisó'} {document.resuelto_por || 'un administrador'}: {document.nota}
        </p>
      )}
      {children}
    </li>
  );
}

/**
 * The Factura box of a sale (odoo-roadmap P6): what will be invoiced, how it is going, and its documents.
 *
 * `version`: the saved sale on the screen (`actualizado_el`). `editable`: it is a draft. `unsaved`: it has changes that
 * are not saved. `missingInOdoo`: text that changes with what of it is not in Odoo or not scanned. `scanned`: how many units were
 * scanned, when it asks for that and none is missing. `onChange`: the sale has to be read again. `onCancel`: asks to annul it.
 */
export default function SaleInvoices({ saleId, version, editable, unsaved, missingInOdoo, scanned = null, onChange, onCancel }) {
  const { tienePermiso } = usePermisos();
  const invoices = useSaleInvoices(saleId, { version, editable, missingInOdoo, onChange });
  // `{ issue: version }`, the sale it was opened for, `{ credit: id }`, the invoice, or `{ close: id }`, the document.
  const [dialog, setDialog] = useState(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  // What came of the last thing asked: `{ asked: id }` or `{ issued: id }`.
  const [outcome, setOutcome] = useState(null);

  const { data, upToDate } = invoices;
  const mayIssue = tienePermiso('ventas_fuera.issue_invoices');
  const mayEdit = tienePermiso('ventas_fuera.enter_orders');

  const run = async (action) => {
    setBusy(true);
    setProblem(null);
    setOutcome(null);
    setProblem(await action());
    setBusy(false);
  };

  const issue = () =>
    run(async () => {
      const wrong = await invoices.issue(data.total);
      setDialog(null);
      return wrong;
    });

  const credit = (reason) =>
    run(async () => {
      const wrong = await invoices.credit(dialog.credit, reason);
      if (!wrong) setDialog(null);
      return wrong;
    });

  const askAgain = (id) =>
    run(async () => {
      const wrong = await invoices.askAgain(id);
      if (!wrong) setOutcome({ asked: id });
      return wrong;
    });

  const close = (note) =>
    run(async () => {
      const id = dialog.close;
      const { wrong, issued } = await invoices.close(id, note);
      if (!wrong) setDialog(null);
      if (issued) setOutcome({ issued: id });
      return wrong;
    });

  const open = (which) => {
    setProblem(null);
    setDialog(which);
  };

  const seePdf = (document) =>
    run(async () => {
      try {
        openBlob(await invoices.readPdf(document.id), { tab: true });
        return null;
      } catch {
        return 'No se pudo abrir el PDF. Probá de nuevo.';
      }
    });

  const lastInvoice = data?.documentos.filter(({ clase }) => clase === INVOICE).at(-1);
  const refused = lastInvoice?.estado === REFUSED;
  const pending =
    data &&
    !data.needs_decision &&
    data.sale_state !== 'anulado' &&
    (!lastInvoice || lastInvoice.estado === CLOSED || refused || isCredited(lastInvoice, data.documentos));
  const mayPress = pending && !unsaved && upToDate && data.puede_facturar;
  // What a window asks may have been done by somebody else while it was open: then it closes.
  const issuing = dialog?.issue === version && mayPress;
  const crediting = data?.documentos.find(({ id, puede_acreditar: may }) => may && id === dialog?.credit);
  const closing = data?.documentos.find(({ id, puede_resolver: may }) => may && id === dialog?.close);
  if (dialog && !issuing && !crediting && !closing && !busy) setDialog(null); // or it would come back by itself
  const issueLabel = `${refused ? 'Facturar de nuevo' : 'Facturar'}${data && isTest(data.ambiente) ? ' (prueba)' : ''}`;

  return (
    <section className={styles.box} aria-label="Factura">
      <h2>Factura</h2>

      {!data && !invoices.error && <p className={styles.note}>Cargando…</p>}
      {invoices.error && (
        <div role="alert" className={styles.error}>
          {invoices.error}{' '}
          <button type="button" className="btn-tesla ghost sm" onClick={invoices.refresh}>
            Reintentar
          </button>
        </div>
      )}

      {data?.documentos.length > 0 && (
        <ul className={styles.documents} aria-live="polite">
          {data.documentos.map((document) => (
            <Document key={document.id} document={document} environment={environmentOf(document, data.ambiente)}>
              {document.can_ask_again && (
                <>
                  {outcome?.asked === document.id && (
                    <p className={styles.note}>Le preguntamos de nuevo a Odoo. Si hay novedades, aparecen solas acá.</p>
                  )}
                  <div className={styles.buttons}>
                    {document.puede_resolver && (
                      <button type="button" className="btn-tesla ghost sm" disabled={busy} onClick={() => open({ close: document.id })}>
                        {closeLabel(document)}
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn-tesla outline-subtle-primary sm"
                      disabled={busy}
                      onClick={() => askAgain(document.id)}
                    >
                      Preguntar de nuevo
                    </button>
                  </div>
                </>
              )}
              {outcome?.issued === document.id && <p className={styles.warning}>No se cerró: Odoo ya la tenía emitida.</p>}
              {document.estado === ISSUED && (
                <div className={styles.buttons}>
                  {document.puede_acreditar && mayIssue && (
                    <button type="button" className="btn-tesla ghost sm" disabled={busy} onClick={() => open({ credit: document.id })}>
                      Nota de crédito
                    </button>
                  )}
                  {document.tiene_pdf ? (
                    <button
                      type="button"
                      className="btn-tesla outline-subtle-primary sm"
                      aria-label={`Ver PDF de ${nameOf(document)}`}
                      disabled={busy}
                      onClick={() => seePdf(document)}
                    >
                      <FileText size={16} aria-hidden="true" /> Ver PDF
                    </button>
                  ) : (
                    <span className={styles.note}>El PDF todavía no está: aparece solo en unos minutos.</span>
                  )}
                </div>
              )}
            </Document>
          ))}
        </ul>
      )}

      {data?.needs_decision && (
        <div className={styles.warning}>
          <p>
            <strong>Esta venta quedó sin factura.</strong> ¿Cómo sigue? La nota de crédito no toca el envío.
          </p>
          {mayEdit && (
            <div className={styles.choices}>
              <button
                type="button"
                className="btn-tesla outline-subtle-primary sm"
                disabled={busy}
                onClick={() => run(invoices.reopen)}
              >
                Corregir los datos y volver a facturar
              </button>
              {data.can_cancel && (
                <button type="button" className="btn-tesla outline-subtle-danger sm" disabled={busy} onClick={onCancel}>
                  Anular la venta
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {pending && unsaved && <p className={styles.note}>Guardá los cambios antes de facturar.</p>}
      {pending && !unsaved && (
        <>
          {data.receptor && (
            <dl className={styles.figures}>
              <div>
                <dt>Cliente</dt>
                <dd>{data.receptor.nombre}</dd>
              </div>
              <div>
                <dt>Documento</dt>
                <dd>{[data.receptor.documento_tipo, data.receptor.documento].filter(Boolean).join(' ') || '—'}</dd>
              </div>
              <div>
                <dt>Condición de IVA</dt>
                <dd>{data.receptor.condicion_iva || '—'}</dd>
              </div>
              <div>
                <dt>Total</dt>
                <dd>{dinero(data.total)}</dd>
              </div>
            </dl>
          )}
          <Reasons reasons={data.motivos} linkCustomers={tienePermiso('clientes.ver')} />
          {scanned !== null && mayPress && (
            <Message
              tone="success"
              title="Lista para facturar"
              text={scanned === 1 ? 'La unidad está pistoleada.' : `Las ${scanned} unidades están pistoleadas.`}
            />
          )}
        </>
      )}

      {problem && !crediting && !closing && (
        <p role="alert" className={styles.error}>
          {problem}
        </p>
      )}

      {pending && (
        <div className={styles.buttons}>
          {refused && !editable && mayEdit && (
            <button type="button" className="btn-tesla ghost" disabled={busy} onClick={() => run(invoices.reopen)}>
              Corregir la venta
            </button>
          )}
          {mayIssue ? (
            <button
              type="button"
              className="btn-tesla outline-subtle-primary"
              disabled={busy || !mayPress}
              onClick={() => open({ issue: version })}
            >
              {issueLabel}
            </button>
          ) : (
            <p className={styles.note}>Para facturar, pedile permiso a un administrador.</p>
          )}
        </div>
      )}

      {issuing && <IssueDialog data={data} sending={busy} onConfirm={issue} onClose={() => setDialog(null)} />}
      {crediting && (
        <CreditDialog
          invoice={crediting}
          environment={environmentOf(crediting, data.ambiente)}
          sending={busy}
          error={problem}
          onConfirm={credit}
          onClose={() => open(null)}
        />
      )}
      {closing && <CloseDialog document={closing} sending={busy} error={problem} onConfirm={close} onClose={() => open(null)} />}
    </section>
  );
}
