import { useState } from 'react';
import api from '../../services/api';
import { printZpl } from '../../services/zebraPrint';
import { mensajeError } from '../ventasFueraPdf/formato';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import styles from '../saleInvoices/SaleInvoices.module.css';

const MAX_PACKAGES = 50;

/** The label of a manual shipment, one for each package: to the Zebra printer, or downloaded without one. */
export default function PrintLabelDialog({ shippingId, onDone, onClose }) {
  const [packages, setPackages] = useState('1');
  const [address, setAddress] = useState('Particular');
  const [printing, setPrinting] = useState(false);
  const [error, setError] = useState(null);
  const count = Number(packages);
  const close = () => !printing && onClose();

  const print = async () => {
    setPrinting(true);
    setError(null);
    try {
      // Without a `responseType`: the ZPL comes as text anyway, and a refusal as the object that says why.
      const { data } = await api.get(`/etiquetas-envio/${shippingId}/etiqueta-manual`, {
        params: { num_bultos: count, tipo_domicilio_manual: address },
      });
      const { method } = await printZpl(data, shippingId);
      onDone(method === 'zebra' ? 'La etiqueta se mandó a la impresora.' : 'No hay impresora Zebra: la etiqueta se descargó.');
    } catch (err) {
      setError(mensajeError(err, 'No se pudo imprimir la etiqueta. Probá de nuevo.'));
      setPrinting(false);
    }
  };

  return (
    <ModalTesla
      isOpen
      size="sm"
      title="Imprimir etiqueta"
      onClose={close}
      footer={
        <ModalFooterButtons
          onCancel={close}
          onConfirm={print}
          confirmText="Imprimir"
          confirmLoading={printing}
          confirmDisabled={!Number.isInteger(count) || count < 1 || count > MAX_PACKAGES}
        />
      }
    >
      <div className={styles.dialog}>
        <label htmlFor="label-packages">Bultos (una etiqueta por cada uno)</label>
        <input
          id="label-packages"
          type="number"
          min={1}
          max={MAX_PACKAGES}
          className={styles.field}
          value={packages}
          onChange={(e) => setPackages(e.target.value)}
        />
        <label htmlFor="label-address">Tipo de domicilio</label>
        <select id="label-address" className={styles.choice} value={address} onChange={(e) => setAddress(e.target.value)}>
          <option value="Particular">Particular</option>
          <option value="Comercial">Comercial</option>
          <option value="Sucursal">Sucursal</option>
        </select>
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
      </div>
    </ModalTesla>
  );
}
