import { User } from 'lucide-react';
import { telefono } from './formato';
import styles from './WhatsappBandeja.module.css';

// The digits of a WhatsApp number, or the phone as the card had it.
const comoSeLee = (t) => (/^\d{10,}$/.test(t) && !t.startsWith('0') ? telefono(t) : t);

/** The contacts of a card, sent or received (owner 28/12): name and phones. One stored before Pricing kept them says so. */
export default function TarjetaContacto({ m }) {
  if (!m.contactos?.length) {
    return (
      <div className={styles.media}>
        <span className={styles.contactoIcono}>
          <User size={18} aria-hidden="true" />
        </span>
        <span>
          <span className={styles.mediaNombre}>Contacto</span>
          <span className={styles.mediaDetalle}>Abrilo en el celular para ver los datos</span>
        </span>
      </div>
    );
  }
  return m.contactos.map((c, i) => (
    <div key={i} className={styles.media} role="group" aria-label={`Contacto ${c.nombre || 'sin nombre'}`}>
      <span className={styles.contactoIcono}>
        <User size={18} aria-hidden="true" />
      </span>
      <span className={styles.contactoDatos}>
        <span className={styles.mediaNombre}>{c.nombre || 'Sin nombre'}</span>
        {c.telefonos.map((t) => (
          <span key={t} className={styles.mediaDetalle}>
            {comoSeLee(t)}
          </span>
        ))}
      </span>
    </div>
  ));
}
