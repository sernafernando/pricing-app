import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle, Ban, Check, Edit3, FileText, History, Landmark, Loader2, PackageCheck, Pencil, Printer, RotateCcw, Send, Sliders, Undo2, Wallet, X, XCircle,
} from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import AdjuntosPanel from '../compras/AdjuntosPanel';
import { ejeProcesalLabel } from '../compras/_shared/ejeProcesalLabel';
import EstadoBadge from '../compras/_shared/EstadoBadge';
import { equivalenteEnArs, formatMoneda, formatTC } from '../compras/_shared/formatMoneda';
import styles from '../compras/ModalPedidoDetalle.module.css';
import InPlace from './InPlace';
import OrderCorrect from './OrderCorrect';
import OrderLines from './OrderLines';
import OrderMoney from './OrderMoney';
import PrintedOrder from './PrintedOrder';
import { day, whyNotSent, rateOf, URL } from './orderFields';
import own from './OrderLines.module.css';

const EVENTS = {
  creado: ['Creado', FileText],
  editado: ['Editado', Pencil],
  enviado_aprobacion: ['Enviado a aprobación', Send],
  aprobado: ['Aprobado', Check],
  rechazado: ['Rechazado', XCircle],
  reabierto: ['Reabierto', RotateCcw],
  cancelado: ['Cancelado', Ban],
  cancelado_por_correccion: ['Cancelado por corrección', Ban],
  creado_por_correccion_de: ['Creado por corrección', History],
  cuenta_corriente_marcada: ['Marcado en cuenta corriente', Landmark],
  cuenta_corriente_revertida: ['Cuenta corriente revertida', RotateCcw],
  recepcion_arribo_parcial: ['Llegó una parte', PackageCheck],
  recepcion_arribo: ['Recibido completo', PackageCheck],
  recepcion_undo_recibido: ['Recibido deshecho', Undo2],
  recepcion_registrada: ['Unidades contadas', PackageCheck],
  recepcion_con_faltantes: ['Recibido con faltantes', AlertTriangle],
  recepcion_undo_control: ['Control revertido', Undo2],
  serials_complete: ['Controlado, con todas sus series', PackageCheck],
  serials_missing: ['Se sacó una serie: deja de estar controlado', Undo2],
  serials_turned_off: ['Controlado: se apagó la carga de series', PackageCheck],
  faltantes_resuelto: ['Faltantes resueltos', Check],
  tc_manual_actualizado: ['Tipo de cambio cargado', Sliders],
  enviado_a_odoo: ['Enviado a Odoo', Send],
  factura_cargada: ['Factura cargada', FileText],
  factura_anulada: ['Factura anulada', Ban],
  pagado: ['Pago registrado', Wallet],
  pago_anulado: ['Pago anulado', Ban],
  no_enviado_a_odoo: ['No se envió a Odoo', AlertTriangle],
  sin_respuesta_de_odoo: ['Odoo no contestó', AlertTriangle],
};
/** With "Cuenta corriente" it is paid later, but it is billed and paid the same. */
const PAYABLE = ['aprobado', 'en_cuenta_corriente'];
const WHEN = new Intl.DateTimeFormat('es-AR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'America/Argentina/Buenos_Aires' });

function Fact({ label, children }) {
  return (
    <div>
      <span className={styles.infoLabel}>{label}</span>
      <div className={styles.infoValue}>{children || '—'}</div>
    </div>
  );
}

/** What happens with the missing units, for Depósito. `onSave(text)` answers a promise. */
function ResolveMissing({ missing, onSave }) {
  const [text, setText] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const save = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await onSave(text.trim());
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar la resolución.'));
      setSaving(false);
    }
  };
  return (
    <form className={styles.resolveFaltantesBlock} onSubmit={save}>
      {missing && <div><strong>Faltantes:</strong> {missing}</div>}
      <label className={styles.resolveFaltantesLabel} htmlFor="resolve-missing">Resolución de faltantes <span className={styles.tcAsterisk}>*</span></label>
      <textarea id="resolve-missing" className={styles.resolveFaltantesTextarea} value={text} onChange={(e) => setText(e.target.value)} placeholder="Describí la resolución para depósito…" rows={3} maxLength={1000} disabled={saving} />
      {error && <div className={styles.resolveFaltantesError} role="alert">{error}</div>}
      <button type="submit" className={styles.btnPrimaryInline} disabled={saving || !text.trim()}><Check size={12} /> Resolver faltantes</button>
    </form>
  );
}

function Timeline({ events }) {
  return (
    <details className={styles.timelineSection}>
      <summary className={styles.timelineSectionSummary}>Historial ({events.length})</summary>
      <ul className={styles.timeline}>
        {events.map((event) => {
          const [label, Icon] = EVENTS[event.kind] ?? [event.kind, FileText];
          const { reason, ...rest } = event.data;
          return (
            <li key={event.id} className={styles.timelineItem}>
              <div className={styles.timelineIcon}><Icon size={14} /></div>
              <div className={styles.timelineBody}>
                <div className={styles.timelineHeader}>
                  <span className={styles.timelineType}>{label}</span>
                  <span className={styles.timelineDate}>{WHEN.format(new Date(event.created_at))}</span>
                </div>
                <div className={styles.timelineMeta}>{event.user_name}{reason && `: ${reason}`}</div>
                {Object.keys(rest).length > 0 && (
                  <details className={styles.timelinePayloadDetails}>
                    <summary className={styles.timelinePayloadSummary}>Ver detalle</summary>
                    <pre className={styles.timelinePayload}>{JSON.stringify(rest, null, 2)}</pre>
                  </details>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </details>
  );
}

const processOf = (order) =>
  [order.process && ejeProcesalLabel(order.process, order.needs_pickup, order.receiving), order.arrival_stopped || order.payment_unknown]
    .filter(Boolean)
    .join('. ');

/** One order. `onOpen(id)` goes to the one it corrects, or to the one that corrects it; `onChanged()` when it was
 * changed here. */
export default function OrderDetail({ orderId, options, onOpen, onChanged, onClose }) {
  const { tienePermiso } = usePermisos();
  const canManage = tienePermiso('administracion.gestionar_ordenes_compra');
  const canSetRate = tienePermiso('administracion.ajustar_cc_proveedor_manual');
  const [order, setOrder] = useState(null);
  const [error, setError] = useState(null);
  const [open, setOpen] = useState(null); // 'rate' | 'date' | 'correct' | 'print'
  const closePrint = useCallback(() => setOpen(null), []);

  const [reads, setReads] = useState(0);
  useEffect(() => {
    let live = true;
    api
      .get(`${URL}/${orderId}`)
      .then(({ data }) => live && setOrder(data))
      .catch((err) => live && setError(apiErrorMessage(err, 'No se pudo leer el pedido.')));
    return () => {
      live = false;
    };
  }, [orderId, reads]);

  const changedInOdoo = () => {
    setReads((n) => n + 1);
    onChanged();
  };
  const put = async (path, body) => {
    const { data } = await api.put(`${URL}/${orderId}${path}`, body);
    setOrder(data);
    setOpen(null);
    onChanged();
  };

  const title = order ? `Pedido ${order.number}` : 'Detalle del pedido';
  const untouched = order && !order.reception && !order.receiving;
  const approved = order?.status === 'aprobado';
  const canPrint = approved || order?.status === 'en_cuenta_corriente';
  const inPesos = order && equivalenteEnArs(order.total, order.currency, order.exchange_rate);
  return (
    <div className={styles.modalOverlay}>
      <div className={`${styles.modalContent} ${own.dialog}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className={styles.modalHeader}>
          <span className={styles.modalTitle}>{title}</span>
          <button className={styles.modalCloseBtn} onClick={onClose} aria-label="Cerrar" type="button">
            <X size={18} />
          </button>
        </div>

        <div className={styles.modalBody}>
          {error && <div className={styles.errorBanner} role="alert">{error}</div>}
          {!order && !error && <div className={styles.centered}><Loader2 size={20} className={styles.spin} /> Cargando...</div>}
          {order && (
            <>
              <div className={styles.infoGrid}>
                <Fact label="Estado"><EstadoBadge variant="new_order" estado={order.status} size="md" /></Fact>
                <Fact label="Proceso">{processOf(order)}</Fact>
                <Fact label="Empresa">{order.company_name}</Fact>
                <Fact label="Proveedor">{order.supplier_name}</Fact>
                <Fact label="Moneda">{order.currency}</Fact>
                <Fact label="Total pedido">
                  {formatMoneda(inPesos ?? order.total, inPesos === null ? order.currency : 'ARS')}
                  {inPesos !== null && (
                    <div className={styles.infoSubvalue}>{formatMoneda(order.total, 'USD')} @ {formatTC(order.exchange_rate)}</div>
                  )}
                </Fact>
                {order.currency === 'USD' && (
                  <Fact label="Tipo de cambio">
                    <div className={styles.tcRow}>
                      {order.exchange_rate ? `$${formatTC(order.exchange_rate)} / USD` : 'Sin cargar'}
                      {approved && canSetRate && open !== 'rate' && (
                        <button type="button" className={styles.btnGhost} onClick={() => setOpen('rate')}>
                          <Sliders size={12} /> Editar TC
                        </button>
                      )}
                    </div>
                  </Fact>
                )}
                {open === 'rate' && (
                  <div className={styles.tcEditorBlock}>
                    <InPlace
                      fields={[
                        ['exchange_rate', 'Nuevo TC (ARS/USD)', { type: 'number', step: '0.000001', min: '0.000001', placeholder: 'Ej: 1430.00' }],
                        ['reason', 'Motivo *', { maxLength: 1000, placeholder: 'Motivo del ajuste...' }],
                      ]}
                      initial={{ exchange_rate: rateOf(order), reason: '' }}
                      submit="Fijar TC"
                      onSave={(values) => put('/tipo-cambio', values)}
                      onClose={() => setOpen(null)}
                    />
                  </div>
                )}
                <Fact label="Plazo (PM)">{order.payment_terms}</Fact>
                <Fact label="Fecha pago estimada">
                  {open === 'date' ? (
                    <InPlace
                      fields={[['payment_date', 'Nueva fecha', { type: 'date' }]]}
                      initial={{ payment_date: order.payment_date ?? '' }}
                      submit="Guardar"
                      onSave={(values) => put('', values)}
                      onClose={() => setOpen(null)}
                    />
                  ) : (
                    <div className={styles.fechaPagoReadonly}>
                      {day(order.payment_date)}
                      {canManage && !order.reception && (approved || order.status === 'borrador') && (
                        <button type="button" className={styles.btnGhost} onClick={() => setOpen('date')} aria-label="Editar fecha de pago">
                          <Pencil size={12} /> Editar
                        </button>
                      )}
                    </div>
                  )}
                </Fact>
                <Fact label="Requiere envío">{order.needs_pickup ? 'Sí' : 'No'}</Fact>
                <Fact label="N° Factura">{order.invoice_number}</Fact>
                <Fact label="Factura/s">{order.invoice_documents}</Fact>
                <Fact label="Pedido/s">{order.order_documents}</Fact>
              </div>

              {(order.corrects_id || order.corrected_by_id) && (
                <div className={styles.correctionChips}>
                  {order.corrects_id && (
                    <button type="button" className={styles.chipCorrection} onClick={() => onOpen(order.corrects_id)}>
                      <History size={14} /> Corrige al pedido {order.corrects_number} (ver original)
                    </button>
                  )}
                  {order.corrected_by_id && (
                    <button type="button" className={styles.chipCorrection} onClick={() => onOpen(order.corrected_by_id)}>
                      <History size={14} /> Corregido en el pedido {order.corrected_by_number} (ver versión corregida)
                    </button>
                  )}
                </div>
              )}

              <h3 className={styles.sectionTitle}>Observaciones</h3>
              <div className={styles.emptySection}>{order.notes || 'Sin observaciones.'}</div>
              {canManage && order.process === 'faltantes_sin_res' && (
                <ResolveMissing
                  missing={order.events.find((e) => e.kind === 'recepcion_con_faltantes')?.data.missing}
                  onSave={async (text) => {
                    await api.post(`${URL}/${orderId}/recepcion/resolver-faltantes`, { text });
                    // Saved: if the order can't be read again, only that is left to do.
                    setOrder((now) => ({ ...now, process: 'faltantes_con_res' }));
                    onChanged();
                    await api.get(`${URL}/${orderId}`).then(({ data }) => setOrder(data)).catch(() => {});
                  }}
                />
              )}

              <h3 className={styles.sectionTitle}>Productos ({order.lines.length})</h3>
              <OrderLines
                lines={order.lines}
                amounts={{ nets: order.lines.map((l) => l.net), net: order.net, vat: order.vat_by_rate, total: order.total }}
                currency={order.currency}
              />

              <h3 className={styles.sectionTitle}>Adjuntos</h3>
              <AdjuntosPanel key={order.id} entidadTipo="supplier_order" entidadId={order.id} canManage={canManage} />

              <h3 className={styles.sectionTitle}>Factura y pagos</h3>
              {PAYABLE.includes(order.status) ? (
                <OrderMoney orderId={order.id} number={order.number} notSent={whyNotSent(order)} onChanged={changedInOdoo} />
              ) : (
                <div className={styles.emptySection}>La factura y los pagos se cargan con el pedido aprobado.</div>
              )}

              <Timeline events={order.events} />
            </>
          )}
        </div>

        <div className={styles.formActions}>
          {canPrint && (
            <button type="button" className={styles.btnSecondary} onClick={() => setOpen('print')}>
              <Printer size={14} /> Imprimir
            </button>
          )}
          {approved && untouched && canManage && (
            <button type="button" className={styles.btnCorregir} onClick={() => setOpen('correct')}>
              <Edit3 size={14} /> Corregir
            </button>
          )}
          <button type="button" className={styles.btnSecondary} onClick={onClose}>Cerrar</button>
        </div>
      </div>

      {open === 'print' && <PrintedOrder order={order} onDone={closePrint} />}
      {open === 'correct' && (
        <OrderCorrect
          order={order}
          options={options}
          onClose={(made) => {
            setOpen(null);
            if (made) {
              onChanged();
              onOpen(made.id);
            } else {
              changedInOdoo(); // it may have been done without its answer arriving
            }
          }}
        />
      )}
    </div>
  );
}
