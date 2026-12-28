import { useRef } from 'react';
import ModalTesla from './ModalTesla';
import styles from './BulkSkipped.module.css';

// The reasons `calcular-web-masivo` / `calcular-pvp-masivo` answer.
const REASONS = {
  sin_costo: 'Sin costo',
  sin_iva: 'Sin IVA',
  sin_tipo_cambio: 'Sin tipo de cambio',
  sin_comision_clasica: 'Sin comisión de Clásica',
  sin_precio_valido: 'El cálculo no dio un precio válido',
  preservar_porcentaje: 'Conserva su propio % (🔒)',
  calculo_parcial: 'Faltó calcular alguno de sus precios',
  error_calculo: 'No se pudo calcular',
};

// A run over the whole catalog can skip thousands; the list says how many it leaves out.
const MAX_ROWS = 500;

const calculatedText = (n) => (n === 1 ? '1 producto calculado' : `${n} productos calculados`);
const skippedText = (n) => (n === 1 ? '1 producto quedó sin calcular' : `${n} productos quedaron sin calcular`);

/** What a bulk price calculation left without a price: which products, and why each one. */
export default function BulkSkipped({ calculated, skipped, onClose }) {
  const closeRef = useRef(null);

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title="Productos sin calcular"
      initialFocusRef={closeRef}
      footer={
        <button type="button" ref={closeRef} className="btn-tesla outline-subtle-primary" onClick={onClose}>
          Cerrar
        </button>
      }
    >
      <p className={styles.summary} role="status">
        {calculatedText(calculated)}. {skippedText(skipped.length)}:
      </p>
      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th scope="col">Código</th>
              <th scope="col">Producto</th>
              <th scope="col">Motivo</th>
            </tr>
          </thead>
          <tbody>
            {skipped.slice(0, MAX_ROWS).map((row) => (
              <tr key={row.item_id}>
                <td>{row.codigo}</td>
                <td>{row.descripcion}</td>
                <td>{REASONS[row.reason] ?? row.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {skipped.length > MAX_ROWS && (
        <p className={styles.more}>
          Se muestran {MAX_ROWS} de {skipped.length}.
        </p>
      )}
    </ModalTesla>
  );
}
