import { useEffect, useState } from 'react';
import { Ban, FileText, Loader2, RefreshCw, Send, Wallet } from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import PhoneTable from '../kit/PhoneTable';
import { formatMoneda } from '../compras/_shared/formatMoneda';
import styles from '../compras/ModalPedidoDetalle.module.css';
import InPlace from './InPlace';
import own from './OrderLines.module.css';
import PaymentDialog from './PaymentDialog';
import ReasonDialog from './ReasonDialog';
import { day, today, URL } from './orderFields';
import { postStep } from './postStep';

const NOTHING_THERE = {
  off: 'La conexión con Odoo no está configurada.',
  dollars: 'En dólares todavía no se manda a Odoo.',
  absent: 'Todavía no está en Odoo.',
  // Its cancellation, or its correction, got to Odoo and the answer was lost: here nothing changed.
  cancelled: 'En Odoo ya está cancelado, pero acá sigue aprobado: la cancelación quedó por la mitad. Cancelalo de nuevo para terminarla.',
};
const pesos = (amount) => formatMoneda(amount, 'ARS');

/** The supplier's invoice and the payments of an approved order, read from Odoo: nothing of it is kept in Pricing.
 * `notSent`: why it did not get there when it was approved. `onChanged()` when something was tried here, for the history. */
export default function OrderMoney({ orderId, number, notSent, onChanged }) {
  const { tienePermiso } = usePermisos();
  const canManage = tienePermiso('administracion.gestionar_ordenes_compra');
  const canPay = tienePermiso('administracion.ejecutar_pagos');
  const path = `${URL}/${orderId}`;
  const [money, setMoney] = useState(null);
  const [error, setError] = useState(null);
  const [sending, setSending] = useState(false);
  const [reads, setReads] = useState(0);
  const [open, setOpen] = useState(null); // 'bill' | 'pay' | {title, path, body}: what is being undone

  useEffect(() => {
    let live = true;
    api
      .get(`${URL}/${orderId}/odoo`)
      .then(({ data }) => {
        if (live) setMoney(data);
      })
      .catch((err) => {
        if (live) setError(apiErrorMessage(err, 'No se pudo leer Odoo.'));
      });
    return () => {
      live = false;
    };
  }, [orderId, reads]);

  // What it said before may not be so any more: until the answer comes there is nothing to press, so no change can be
  // made while a reading that began before it is on its way.
  const readAgain = () => {
    setMoney(null);
    setError(null);
    setReads((n) => n + 1);
  };
  const post = async (to, body) => {
    const { data } = await postStep(`${path}${to}`, body);
    setMoney(data);
    setOpen(null);
    onChanged();
  };
  const cancel = async (body) => {
    await postStep(`${path}/cancelar`, body);
    setOpen(null);
    onChanged();
  };
  // After closing a dialog that failed, too: Odoo may have done it without its answer arriving.
  const close = () => {
    setOpen(null);
    readAgain();
    onChanged();
  };
  const send = async () => {
    setSending(true);
    try {
      await post('/odoo');
    } catch (err) {
      setMoney(null);
      setError(apiErrorMessage(err, 'No se pudo enviar a Odoo.'));
      onChanged();
    } finally {
      setSending(false);
    }
  };

  if (error) {
    return (
      <div className={styles.errorBanner} role="alert">
        {error}{' '}
        <button type="button" className={styles.btnGhost} onClick={readAgain}><RefreshCw size={12} /> Leer de nuevo</button>
      </div>
    );
  }
  if (!money) return <div className={styles.centered}><Loader2 size={16} className={styles.spin} /> Leyendo Odoo...</div>;
  if (money.status !== 'present') {
    return (
      <div className={styles.emptySection}>
        {NOTHING_THERE[money.status]}{' '}
        {money.status === 'absent' && notSent && `Qué pasó al aprobarlo: ${notSent} `}
        {money.status === 'absent' && canManage && (
          <button type="button" className={styles.btnGhost} onClick={send} disabled={sending}>
            <Send size={12} /> {sending ? 'Enviando...' : 'Enviar a Odoo'}
          </button>
        )}
        {money.status === 'cancelled' && canManage && (
          <button type="button" className={styles.btnGhost} onClick={() => setOpen('cancel')}><Ban size={12} /> Cancelar pedido</button>
        )}
        {open === 'cancel' && <ReasonDialog title="Cancelar pedido aprobado" onConfirm={cancel} onClose={close} />}
      </div>
    );
  }

  const undo = (label, title, to, body) => (
    <button type="button" className={styles.btnGhost} aria-label={label} onClick={() => setOpen({ title, path: to, body })}>
      <Ban size={12} /> Anular
    </button>
  );
  // Which payment comes next, as this person sees them: sent twice, it is made once.
  const next = Math.max(0, ...money.payments.map((p) => p.position)) + 1;
  return (
    <>
      <div className={styles.infoGrid}>
        <div>
          <span className={styles.infoLabel}>Orden en Odoo</span>
          <div className={styles.infoValue}>{money.name}</div>
        </div>
        <div>
          <span className={styles.infoLabel}>Falta pagar</span>
          <div className={styles.infoValue}>{money.paid ? 'Nada, está pagado' : `${pesos(money.owed)} de ${pesos(money.total)}`}</div>
        </div>
      </div>

      {money.bills.length + money.payments.length > 0 && (
        <PhoneTable className={styles.tableWrapper}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Fecha</th>
                <th>Qué</th>
                <th className={styles.thRight}>Importe</th>
                <th><span className={styles.infoLabel}>Acciones</span></th>
              </tr>
            </thead>
            <tbody>
              {money.bills.map((bill) => (
                <tr key={bill.number}>
                  <td>{day(bill.date)}</td>
                  <td>Factura A {bill.number}</td>
                  <td className={styles.tdRight}>{pesos(bill.total)}</td>
                  <td>{canManage && undo(`Anular factura ${bill.number}`, `Anular factura ${bill.number}`, '/factura/anular', { number: bill.number })}</td>
                </tr>
              ))}
              {money.payments.map((payment) => (
                <tr key={payment.position}>
                  <td>{day(payment.date)}</td>
                  <td>Pago desde {payment.source}{payment.undone && ' (anulado)'}</td>
                  <td className={styles.tdRight}>{pesos(payment.amount)}</td>
                  <td>
                    {canPay && !payment.undone && undo(
                      `Anular pago ${payment.position}`, `Anular pago de ${pesos(payment.amount)}`, `/pagos/${payment.position}/anular`, {},
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </PhoneTable>
      )}

      {open === 'bill' ? (
        <InPlace
          fields={[
            ['number', 'N° de factura A', { placeholder: 'Ej: 0001-00001234', pattern: '\\s*[0-9]{1,5}-[0-9]{1,8}\\s*', title: 'Punto de venta, guion y número' }],
            ['date', 'Fecha de la factura', { type: 'date', max: today() }],
          ]}
          initial={{ number: '', date: today() }}
          submit="Cargar factura"
          onSave={(values) => post('/factura', values)}
          onClose={close}
        />
      ) : (
        <div className={`${styles.tcEditorActions} ${own.actions}`}>
          {canManage && money.bills.length === 0 && (
            <button type="button" className={styles.btnGhost} onClick={() => setOpen('bill')}><FileText size={12} /> Cargar factura</button>
          )}
          {canPay && !money.paid && (
            <button type="button" className={styles.btnPrimaryInline} onClick={() => setOpen('pay')}><Wallet size={12} /> Registrar pago</button>
          )}
        </div>
      )}

      {open === 'pay' && (
        <PaymentDialog number={number} owed={money.owed} position={next} onPay={(body) => post('/pagos', body)} onClose={close} />
      )}
      {open?.path && (
        <ReasonDialog title={open.title} onConfirm={({ reason }) => post(open.path, { ...open.body, reason })} onClose={close} />
      )}
    </>
  );
}
