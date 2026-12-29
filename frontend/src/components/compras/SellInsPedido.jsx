import { AlertTriangle, Info } from 'lucide-react';
import { formatMoneda } from './_shared/formatMoneda';
import styles from './SellInsPedido.module.css';

const MOTIVO_REVISION = {
  collected: 'ya cobrado',
  other_orders: 'también cubre otro pedido vigente',
};

/** What approving a corrected order does with each sell in (`check` of the API), in the order it is read. */
const REVISION = [
  { check: 'voided', titulo: 'Ya no aplica: se anula al aprobar' },
  { check: 'partial', titulo: 'Aplica en parte, con los productos que quedan' },
  { check: 'applies', titulo: 'Aplica, con el monto recalculado', tranquilo: true },
  { check: 'waiting', titulo: 'Espera la factura: aplica cuando se vincule', tranquilo: true },
  { check: 'pending_approval', titulo: 'Falta aprobar su carga en Tacticals' },
  { check: 'review', titulo: 'No se toca, queda a revisar' },
];

/** What a sell in gives on this order; an invoice bonus with nothing generated yet reads as it was loaded. */
function montoDeSellIn({ amount, value, mode, currency }) {
  if (amount != null) return formatMoneda(amount, currency);
  if (value == null) return mode === 'por_unidad' ? 'monto por producto' : 'sin monto todavía';
  if (mode === 'porcentaje') return `${Number(value).toLocaleString('es-AR')} %`;
  return mode === 'por_unidad' ? `${formatMoneda(value, currency)} por unidad` : formatMoneda(value, currency);
}

function Lista({ titulo, detalle, sellIns, tranquilo = false }) {
  const Icono = tranquilo ? Info : AlertTriangle;
  return (
    <section className={`${styles.bloque} ${tranquilo ? styles.tranquilo : ''}`}>
      <p className={styles.titulo}>
        <Icono size={14} aria-hidden /> {titulo}
      </p>
      {detalle && <p className={styles.detalle}>{detalle}</p>}
      <ul className={styles.lista}>
        {sellIns.map((s) => (
          <li key={`${s.kind}-${s.id}`} className={styles.item}>
            <span>
              {s.tactical_name ? `${s.tactical_name} · ${s.description}` : s.description}
              {(s.check_reason || s.review_reason) && (
                <em className={styles.motivo}> ({s.check_reason ?? MOTIVO_REVISION[s.review_reason] ?? 'a revisar'})</em>
              )}
            </span>
            <strong className={styles.monto}>{montoDeSellIn(s)}</strong>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The sell ins of a purchase order (`sell_ins` of its detail) and what happens to them, by `momento`:
 * - `anular`: about to be cancelled or deleted, which are voided and which are left to review;
 * - `devolver`: about to be sent back to draft, they are kept without counting;
 * - `aprobar`: being corrected, what approving it does with each one;
 * - `anulado`: already out, only what is left to review; `vigente`: what its last approval left to review.
 */
export default function SellInsPedido({ sellIns = [], momento = 'anular' }) {
  const aRevisar = sellIns.filter((s) => s.review_reason);
  const propios = sellIns.filter((s) => !s.review_reason);
  const listas = {
    anular: [
      {
        titulo: propios.length === 1 ? 'Se va a anular 1 sell in' : `Se van a anular ${propios.length} sell in`,
        sellIns: propios,
      },
      { titulo: 'No se anulan, quedan a revisar', sellIns: aRevisar },
    ],
    devolver: [
      {
        titulo: propios.length === 1 ? 'Conserva su sell in, en pausa' : `Conserva sus ${propios.length} sell in, en pausa`,
        detalle: 'No cuentan hasta que el pedido se apruebe de nuevo. En ese momento se actualizan y se revisa si aplican.',
        sellIns: propios,
        tranquilo: true,
      },
      { titulo: 'No se tocan', sellIns: aRevisar, tranquilo: true },
    ],
    aprobar: [
      ...REVISION.map(({ check, ...lista }) => ({
        ...lista,
        sellIns: sellIns.filter((s) => s.check === check && (check === 'review' || !s.review_reason)),
      })),
      { titulo: 'Ya cobrado: queda como está', sellIns: aRevisar.filter((s) => s.check && s.check !== 'review'), tranquilo: true },
    ],
    anulado: [
      { titulo: 'Sell in a revisar', detalle: 'El pedido no está vigente y conserva este sell in.', sellIns },
    ],
    vigente: [
      {
        titulo: 'Sell in a revisar',
        detalle: 'El pedido se corrigió y este sell in no se actualizó.',
        sellIns: sellIns.filter((s) => s.check === 'review'),
      },
    ],
  }[momento].filter((lista) => lista.sellIns.length > 0);
  if (!listas.length) return null;
  return (
    <div className={styles.contenedor}>
      {listas.map((lista) => (
        <Lista key={lista.titulo} {...lista} />
      ))}
    </div>
  );
}
