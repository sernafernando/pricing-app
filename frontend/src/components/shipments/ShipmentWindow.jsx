import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { Loader2, Truck, X } from 'lucide-react';
import api from '../../services/api';
import { isComplete } from '../../utils/shipmentForm';
import styles from '../TabPedidosExport.module.css';

const NOTES = 'Notas o instrucciones adicionales (opcional)';
const DEPOT_NOTES = 'Nota interna para el depósito (no se imprime en la etiqueta)';

/** The cordón of the postcode that is written, or null. */
function useCordon(zipCode) {
  const [found, setFound] = useState({ zipCode: null, cordon: null });
  const wanted = zipCode?.trim() ?? '';
  useEffect(() => {
    if (wanted.length < 4) return undefined;
    let current = true;
    api.get(`/codigos-postales/${encodeURIComponent(wanted)}/cordon`).then(
      ({ data }) => current && setFound({ zipCode: wanted, cordon: data.cordon || null }),
      () => current && setFound({ zipCode: wanted, cordon: null }),
    );
    return () => {
      current = false;
    };
  }, [wanted]);
  return found.zipCode === wanted ? found.cordon : null;
}

/** One field of the window, with its label on top. */
export function ShipmentField({ id, label, wide = false, hint, error, children }) {
  return (
    <div className={`${styles.formField} ${wide ? styles.formFieldSpan2 : ''}`}>
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <span className={styles.fieldHint}>{hint}</span>}
      {error && (
        <span role="alert" className={styles.fieldError}>
          {error}
        </span>
      )}
    </div>
  );
}

/**
 * The window of a manual shipment, for whoever loads it. `form` and `onChange(changes)`: what is written
 * (`utils/shipmentForm`). `order` and `customer`: fields of the screen that opens it, after the date and the city.
 * `incomplete`: something is wrong in them.
 */
export default function ShipmentWindow({
  title,
  form,
  onChange,
  carriers,
  transports,
  order = null,
  customer = null,
  incomplete = false,
  saving,
  saveText = 'Crear envío',
  savingText = 'Creando...',
  error,
  onSave,
  onClose,
}) {
  const cordon = useCordon(form.zip_code);
  const transport = transports.find(({ id }) => id === parseInt(form.transporte_id, 10));
  const close = () => !saving && onClose();
  const input = (name, more) => ({
    id: `flex-${name}`,
    value: form[name],
    onChange: (e) => onChange({ [name]: e.target.value }),
    className: styles.formInput,
    autoComplete: 'one-time-code',
    ...more,
  });

  return createPortal(
    <div className={styles.modal} onClick={close}>
      <div
        className={`${styles.modalContent} ${styles.modalWide}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
      >
        <div className={styles.modalHeader}>
          <h2>
            <Truck size={18} aria-hidden="true" /> {title}
          </h2>
          <button
            type="button"
            onClick={close}
            className={`btn-tesla outline-subtle-primary sm icon-only ${styles.btnClose}`}
            aria-label="Cerrar modal"
          >
            <X size={18} />
          </button>
        </div>

        <div className={styles.modalBody}>
          <div className={styles.formGrid}>
            <ShipmentField id="flex-fecha_envio" label="Fecha de envío">
              <input {...input('fecha_envio', { type: 'date' })} />
            </ShipmentField>
            {order}
            <ShipmentField id="flex-logistica_id" label="Logística">
              <select {...input('logistica_id')}>
                <option value="">— Sin asignar —</option>
                {carriers.map(({ id, nombre }) => (
                  <option key={id} value={id}>
                    {nombre}
                  </option>
                ))}
              </select>
            </ShipmentField>
            <ShipmentField
              id="flex-transporte_id"
              label="Transporte interprovincial"
              wide
              hint={transport && [transport.direccion, transport.telefono, transport.horario].filter(Boolean).join(' — ')}
            >
              <select {...input('transporte_id')}>
                <option value="">— Sin transporte —</option>
                {transports.map(({ id, nombre, direccion }) => (
                  <option key={id} value={id}>
                    {nombre}
                    {direccion ? ` — ${direccion}` : ''}
                  </option>
                ))}
              </select>
            </ShipmentField>
            <ShipmentField id="flex-receiver_name" label="Destinatario *">
              <input {...input('receiver_name', { type: 'text', placeholder: 'Nombre del destinatario' })} />
            </ShipmentField>
            <ShipmentField id="flex-phone" label="Teléfono">
              <input {...input('phone', { type: 'tel', placeholder: 'Ej: 11 1234-5678' })} />
            </ShipmentField>
            <ShipmentField id="flex-street_name" label="Calle">
              <input {...input('street_name', { type: 'text', placeholder: 'Nombre de la calle' })} />
            </ShipmentField>
            <ShipmentField id="flex-street_number" label="Número">
              <input {...input('street_number', { type: 'text', placeholder: 'N°' })} />
            </ShipmentField>
            <ShipmentField id="flex-zip_code" label="CP *" hint={cordon}>
              <input {...input('zip_code', { type: 'text', placeholder: '1234' })} />
            </ShipmentField>
            <ShipmentField id="flex-city_name" label="Ciudad">
              <input {...input('city_name', { type: 'text', placeholder: 'Localidad' })} />
            </ShipmentField>
            {customer}
            <ShipmentField id="flex-comment" label="Observaciones" wide>
              <textarea
                {...input('comment', { rows: 2, placeholder: NOTES, className: `${styles.formInput} ${styles.textarea}` })}
              />
            </ShipmentField>
            <ShipmentField id="flex-deposito_mensaje" label="Mensaje para depósito" wide>
              <textarea
                {...input('deposito_mensaje', {
                  rows: 2,
                  placeholder: DEPOT_NOTES,
                  className: `${styles.formInput} ${styles.textarea}`,
                })}
              />
            </ShipmentField>
          </div>

          {error && (
            <p role="alert" className={styles.fieldError}>
              {error}
            </p>
          )}
          <div className={styles.modalActions}>
            <button
              type="button"
              onClick={onSave}
              className={`btn-tesla outline-subtle-success ${styles.btnGuardar}`}
              disabled={saving || incomplete || !isComplete(form)}
            >
              {saving ? (
                <>
                  <Loader2 size={14} className={styles.spinning} /> {savingText}
                </>
              ) : (
                <>
                  <Truck size={14} aria-hidden="true" /> {saveText}
                </>
              )}
            </button>
            <button
              type="button"
              onClick={close}
              disabled={saving}
              className={`btn-tesla outline-subtle-primary ${styles.btnCancelar}`}
            >
              Cancelar
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
