import { useEffect, useState } from 'react';
import { AlertCircle, Check, ChevronRight, Copy, Loader2, Paperclip, Truck, Undo2, X } from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import AdjuntosPanel from '../compras/AdjuntosPanel';
import { ejeProcesalLabel } from '../compras/_shared/ejeProcesalLabel';
import styles from '../compras/TabRecepcionDeposito.module.css';
import ReceptionArrival from './ReceptionArrival';
import ReceptionCount from './ReceptionCount';
import { wordsOf } from './reception';
import { URL } from './orderFields';

const LOOKS = { recibido: 'badgeRecibido', con_faltantes: 'badgeConFaltantes', controlado: 'badgeControlado' };

function State({ order }) {
  if (order.receiving || order.reception) {
    const look = order.receiving ? 'badgeRecibiendo' : LOOKS[order.reception];
    return <span className={styles[look]}>{ejeProcesalLabel(order.process, order.needs_pickup, order.receiving)}</span>;
  }
  return <span className={styles.badgePagado}>{order.status === 'en_cuenta_corriente' ? 'En cuenta corriente' : 'Pagado'}</span>;
}

/** One order of Depósito: its row and, open, its step. `onChanged()` when it moved; `onCopied(text)` says it was copied;
 * `onSerials(purchase)` goes to load its serials. */
export default function ReceptionOrder({ order, onChanged, onCopied, onSerials }) {
  const { tienePermiso } = usePermisos();
  const [open, setOpen] = useState(false);
  const [reception, setReception] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [files, setFiles] = useState(false);
  const [copied, setCopied] = useState(null);

  useEffect(() => {
    if (!open) return undefined;
    let live = true;
    api
      .get(`${URL}/${order.id}/recepcion`)
      .then(({ data }) => live && setReception(data))
      .catch((err) => live && setError(apiErrorMessage(err, 'No se pudieron leer los productos.')));
    return () => {
      live = false;
    };
  }, [open, order.id]);

  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(null), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  /** Whether it was saved. */
  const step = async (path, body) => {
    const at = `${URL}/${order.id}/recepcion`;
    setBusy(true);
    setError(null);
    let saved = false;
    try {
      const { data } = await api.post(`${at}/${path}`, body);
      setReception(data);
      saved = true;
      onChanged();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar.'));
      // Somebody else may have saved units meanwhile, or this did and its answer was lost.
      if (open) await api.get(at).then(({ data }) => setReception(data)).catch(() => {});
    }
    setBusy(false);
    return saved;
  };

  const copy = async () => {
    const lines = [`Pedido #${order.number}`, `Proveedor: ${order.supplier_name}`, `Estado: ${ejeProcesalLabel(order.process, order.needs_pickup, order.receiving)}`];
    if (order.needs_pickup) lines.push('Requiere retiro');
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      setCopied('yes');
      onCopied(`Datos del pedido #${order.number} copiados`);
    } catch {
      setCopied('no');
      onCopied(`No se pudo copiar el pedido #${order.number}`);
    }
  };

  const undo = {
    recibido: ['deshacer-recibido', wordsOf(order.needs_pickup).undo],
    con_faltantes: ['revertir-control', 'Revertir control'],
    controlado: ['revertir-control', 'Revertir control'],
  }[order.receiving ? 'recibido' : order.reception];
  // When it is not known, saving stays open: it asks Odoo again.
  const stopped =
    order.arrival_stopped ||
    (order.receiving && order.payment_unknown && `No se sabe si este pedido está pagado, y sin eso no se puede recibir lo que falta. ${order.payment_unknown}`);
  const CopyIcon = { yes: Check, no: X }[copied] ?? Copy;
  const Step = reception?.reception ? ReceptionCount : ReceptionArrival;
  return (
    <div className={styles.accordion}>
      <div className={styles.accordionHeader}>
        <button type="button" className={styles.accordionToggle} aria-expanded={open} onClick={() => setOpen(!open)}>
          <ChevronRight size={16} className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`} aria-hidden="true" />
          <span className={styles.pedidoNumero}>#{order.number}</span>
          <span className={styles.pedidoProveedor}>{order.supplier_name}</span>
        </button>
        <div className={styles.headerBadges}>
          <span className={styles.badgeItems}>{order.line_count} {order.line_count === 1 ? 'línea' : 'líneas'} · {order.units} u</span>
          <State order={order} />
          {order.needs_pickup && <span className={styles.tagRetiro}><Truck size={11} aria-hidden="true" /> Requiere retiro</span>}
          {tienePermiso('administracion.ver_ordenes_compra') && (
            <button type="button" className={styles.docsButton} onClick={() => setFiles(true)} aria-label={`Documentos del pedido #${order.number}`}>
              <Paperclip size={12} aria-hidden="true" /> Docs
            </button>
          )}
          {undo && (
            <button type="button" className={styles.btnSecondary} disabled={busy} onClick={() => step(undo[0], {})} aria-label={`${undo[1]} del pedido #${order.number}`}>
              <Undo2 size={12} aria-hidden="true" /> {undo[1]}
            </button>
          )}
          <button type="button" className={`${styles.copyButton} ${copied === 'no' ? styles.copyButtonError : ''}`} onClick={copy} aria-label={`Copiar datos del pedido #${order.number}`} title="Copiar datos del pedido">
            <CopyIcon size={12} aria-hidden="true" />
          </button>
        </div>
      </div>

      {stopped && <div className={styles.inlineError} role="status"><AlertCircle size={14} /> {stopped}</div>}
      {error && <div className={styles.inlineError} role="alert"><AlertCircle size={14} /> {error}</div>}
      {open && (
        <div className={styles.accordionBody}>
          {!reception && !error && <div className={styles.centered}><Loader2 size={16} className={styles.spin} /> Cargando ítems…</div>}
          {reception && <Step key={`${reception.reception} ${reception.missing_text}`} reception={reception} busy={busy} onStep={step} onSerials={onSerials} />}
        </div>
      )}

      {files && (
        <div className={styles.docsOverlay} role="dialog" aria-modal="true" aria-label={`Adjuntos del pedido #${order.number}`}>
          <div className={styles.docsPanel}>
            <div className={styles.docsHeader}>
              <h2 className={styles.docsTitle}>Adjuntos del pedido #{order.number}</h2>
              <button type="button" className={styles.docsClose} onClick={() => setFiles(false)} aria-label="Cerrar documentos"><X size={16} /></button>
            </div>
            <AdjuntosPanel entidadTipo="supplier_order" entidadId={order.id} canManage={false} />
          </div>
        </div>
      )}
    </div>
  );
}
