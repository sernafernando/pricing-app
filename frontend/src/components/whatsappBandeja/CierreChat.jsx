import { useState } from 'react';
import api from '../../services/api';
import { CIERRES, etiquetaCierre, motivo } from './formato';
import styles from './WhatsappBandeja.module.css';


/**
 * "Contactado por mail" / "Listo (no requiere respuesta)" on any chat the user may answer, whoever wrote last
 * (owner 30/12: "que esté siempre disponible"), or its mark and "Deshacer" once closed
 * (`PUT /whatsapp/chats/{id}/cierre`). `ultimoVisto`: the last message on screen; the server refuses the mark when the
 * customer already wrote a newer one, so nothing is closed unseen. The same mark Mi día sets: closing it here takes it out of "Sin
 * responder" in both; a new message from the customer reopens it.
 */
export default function CierreChat({ chat, ultimoVisto = null, onCambio }) {
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);

  const marcar = (tipo) => {
    setGuardando(true);
    setError(null);
    api
      .put(`/whatsapp/chats/${chat.chat_id}/cierre`, { tipo, ultimo_visto: ultimoVisto })
      .then(() => onCambio())
      .catch((e) => setError(motivo(e, 'No se pudo marcar el chat.')))
      .finally(() => setGuardando(false));
  };

  return (
    <div className={styles.cierre} role="group" aria-label="Cerrar sin responder">
      {chat.cierre ? (
        <>
          <span className={`${styles.chip} ${styles.tono_neutro}`}>{etiquetaCierre(chat.cierre, chat.closed_by_system)}</span>
          <button type="button" className={styles.cierreBoton} disabled={guardando} onClick={() => marcar(null)}>
            Deshacer
          </button>
        </>
      ) : (
        Object.entries(CIERRES).map(([tipo, label]) => (
          <button key={tipo} type="button" className={styles.cierreBoton} disabled={guardando} onClick={() => marcar(tipo)}>
            {label}
          </button>
        ))
      )}
      {error && (
        <span role="alert" className={styles.cierreError}>
          {error}
        </span>
      )}
    </div>
  );
}
