import { useState } from 'react';
import api from '../../services/api';
import { errorApi } from '../mail/errorApi';
import SinClaveOdoo from './SinClaveOdoo';
import { sinClaveDe } from './claveOdoo';
import styles from './ClienteAltaModal.module.css';

const DATOS = {
  creation: 'el cliente nuevo',
  name: 'nombre',
  email: 'email',
  phone: 'teléfono',
  street: 'dirección',
  city: 'ciudad',
  zip: 'código postal',
};

function porQueEspera(cambio) {
  if (cambio.needs_admin) return ' y no pasa solo: el contacto tiene un usuario de Odoo, lo cambia un administrador en Odoo.';
  if (cambio.without_key) return ' y espera porque ya no tiene su clave o su permiso de Odoo.';
  return ' y pasa solo, a su nombre.';
}

/** One row per person and state, with what of theirs waits. */
function porPersona(cambios) {
  const grupos = new Map();
  for (const cambio of cambios) {
    const clave = `${cambio.by ?? ''}|${cambio.without_key}|${cambio.needs_admin}`;
    const grupo = grupos.get(clave) ?? { clave, by: cambio.by, porQue: porQueEspera(cambio), datos: [] };
    grupo.datos.push(DATOS[cambio.what] ?? cambio.what);
    grupos.set(clave, grupo);
  }
  return [...grupos.values()];
}

/**
 * On the customer's card: what is not in Odoo yet (`waiting_changes`), and whose. What waits for a key that stopped
 * working can be taken by whoever may do the same: it goes to Odoo in their name. `onChange` gets what still waits.
 */
export default function CambiosEnEspera({ custId, cambios, onChange }) {
  const [pasando, setPasando] = useState(false);
  const [error, setError] = useState(null);
  const [clave, setClave] = useState(null);

  if (!cambios?.length) return null;

  const pasar = async () => {
    setPasando(true);
    setError(null);
    setClave(null);
    try {
      const { data } = await api.post(`/clientes/${custId}/waiting-changes/take`);
      onChange(data);
    } catch (e) {
      const falta = sinClaveDe(e);
      if (falta) setClave(falta);
      else setError(errorApi(e, 'No se pudo pasar a tu nombre. Probá de nuevo.'));
    } finally {
      setPasando(false);
    }
  };

  return (
    <section className={styles.form} aria-label="Falta pasar a Odoo">
      {porPersona(cambios).map((grupo) => (
        <p key={grupo.clave} role="status" className={styles.nota}>
          Falta pasar a Odoo: {grupo.datos.join(', ')}.{' '}
          {grupo.by ? `Lo hizo ${grupo.by}` : 'Lo hizo alguien que ya no está en Pricing'}
          {grupo.porQue}
        </p>
      ))}
      {cambios.some((cambio) => cambio.can_take) && (
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={pasar} disabled={pasando}>
          {pasando ? 'Pasando...' : 'Pasarlo a mi nombre'}
        </button>
      )}
      {clave && <SinClaveOdoo clave={clave} />}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </section>
  );
}
