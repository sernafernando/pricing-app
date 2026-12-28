import { Gift, Undo2 } from 'lucide-react';
import { SIZE_NAMES } from '../../utils/shippingCharge';
import { comoTexto, CON_IVA, porcentaje, problemaDe } from '../../utils/ventaFueraPedido';
import StatusPill from '../kit/StatusPill';
import { dinero, fechaHora } from '../ventasFueraPdf/formato';
import styles from './LineaVenta.module.css';

/**
 * What the sale charges for its shipment. It comes and goes with the shipment (the Envío box): here only its price
 * changes, or it is given for free. `linea.envio`: `{ precio, bonificado, guardado }`, with `precio` as typed, null for
 * the one of the table, and `guardado`, the saved charge. `tabla`: the table's price just chosen, shown until the figures
 * of the server come.
 */
export default function LineaEnvio({ linea, calculada, onCambiar }) {
  const { precio, bonificado, guardado, tabla = null } = linea.envio;
  const cambiar = (cambio) => onCambiar({ envio: { ...linea.envio, ...cambio } });
  const actual = calculada?.shipping ?? guardado;
  const aMano = precio !== null;
  const deTabla = calculada?.shipping?.table_price ?? null;
  // The saved one may be a typed price that is not wanted any more.
  const sugerido = calculada?.shipping ? calculada.shipping.price : (tabla ?? guardado.price);
  const falta = !bonificado && !aMano && calculada?.shipping && calculada.shipping.price === null;
  const problema = problemaDe(linea) ?? (falta ? 'Falta el precio: no hay uno en la tabla para esta zona y tamaño' : null);
  const idProblema = `linea-${linea.clave}-problema`;
  const quien = guardado.waived
    ? `Bonificado${guardado.waived_by ? ` por ${guardado.waived_by}` : ''}, ${fechaHora(guardado.waived_at)}.`
    : 'Se bonifica al guardar.';

  return (
    <li className={styles.linea}>
      <div className={styles.producto}>
        <span className={styles.nombre}>{linea.producto.descripcion}</span>
        <span className={styles.codigo}>
          {[actual.zone ?? 'Sin zona', SIZE_NAMES[actual.size] ?? 'Sin tamaño', `IVA ${porcentaje(linea.producto.iva)}`].join(
            ' · ',
          )}
        </span>
        <span className={styles.estado}>
          {bonificado ? (
            <StatusPill tone="success" variant="soft">
              Bonificado
            </StatusPill>
          ) : (
            <StatusPill tone={aMano ? 'neutral' : 'info'} variant="soft">
              {aMano ? 'Precio a mano' : 'Precio de la tabla'}
            </StatusPill>
          )}
        </span>
      </div>
      <div className={styles.botones}>
        <button
          type="button"
          className={`btn-tesla ${bonificado ? 'ghost' : 'outline-subtle-primary'} sm`}
          onClick={() => cambiar({ bonificado: !bonificado })}
        >
          {bonificado ? <Undo2 size={14} aria-hidden="true" /> : <Gift size={14} aria-hidden="true" />}
          {bonificado ? 'Volver a cobrar' : 'Bonificar'}
        </button>
      </div>
      <div className={`${styles.campo} ${styles.campoEnvio}`}>
        <label htmlFor={`linea-${linea.clave}-precio`}>Precio con IVA</label>
        <div className={styles.precios}>
          <input
            id={`linea-${linea.clave}-precio`}
            className={`${styles.precio} ${bonificado ? styles.tachado : ''}`}
            inputMode="decimal"
            aria-label="Precio con IVA del envío"
            value={precio ?? comoTexto(CON_IVA, sugerido)}
            disabled={bonificado}
            onChange={(e) => cambiar({ precio: e.target.value })}
            aria-invalid={problema ? true : undefined}
            aria-describedby={problema ? idProblema : undefined}
          />
          {aMano && !bonificado && deTabla !== null && (
            <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => cambiar({ precio: null, tabla: deTabla })}>
              Usar el de la tabla {dinero(deTabla)}
            </button>
          )}
        </div>
        <span className={styles.otros}>
          {bonificado
            ? `${quien} No se le cobra al cliente.`
            : calculada && calculada.precio_neto !== null && `Sin IVA ${dinero(calculada.precio_neto)}`}
        </span>
        {calculada?.shipping?.outdated && (
          <span className={styles.aviso}>
            Cambió el tamaño o la zona y no hay un precio en la tabla: quedó el que tenía. Revisalo.
          </span>
        )}
      </div>
      <div className={styles.subtotal}>
        <span>Subtotal con IVA</span>
        <strong>{dinero(calculada?.subtotal_con_iva ?? null)}</strong>
      </div>
      {problema && (
        <p id={idProblema} className={styles.problema}>
          {problema}
        </p>
      )}
    </li>
  );
}
