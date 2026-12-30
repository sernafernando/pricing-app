import { useState } from 'react';
import api from '../../services/api';
import { ModalAlert } from '../ModalTesla';
import { motivo } from '../whatsappBandeja/formato';
import styles from './ClienteAltaModal.module.css';

/**
 * With each one's own Odoo key: this person has none that works (`clave`, from `sinClaveDe`). It can be got here, unless
 * they lack the permission that gives it. Without `onActivada` it tells them to do again what was refused.
 */
export default function SinClaveOdoo({ clave, onActivada }) {
  const [activando, setActivando] = useState(false);
  const [activada, setActivada] = useState(false);
  const [error, setError] = useState(null);

  const activar = async () => {
    setActivando(true);
    setError(null);
    try {
      await api.post('/clientes/alta/odoo-key');
      setActivada(true);
      onActivada?.();
    } catch (e) {
      setError(motivo(e, 'No se pudo activar tu clave. Probá de nuevo.'));
    } finally {
      setActivando(false);
    }
  };

  if (activada) {
    return (
      <p role="status" className={styles.nota}>
        Tu clave de Odoo ya está activa. No se había guardado nada: volvé a intentarlo.
      </p>
    );
  }
  return (
    <div className={styles.form} role="status">
      <ModalAlert type="warning">{clave.message}</ModalAlert>
      {clave.problem === 'no_key' && (
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={activar} disabled={activando}>
          {activando ? 'Activando...' : 'Activar mi clave'}
        </button>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
