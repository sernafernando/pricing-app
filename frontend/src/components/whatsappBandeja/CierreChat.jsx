import { useState } from 'react';
import api from '../../services/api';
import { motivo } from './formato';
import styles from './WhatsappBandeja.module.css';

/** The two marks that close an unanswered chat without a WhatsApp reply, shared with CRM → Mi día. */
export const CIERRES = {
  contactado_mail: 'Contactado por mail',
  no_correspondia: 'Listo (no requiere respuesta)',
};

/**
 * "Contactado por mail" / "Listo (no requiere respuesta)" on an unanswered chat, or its mark and "Deshacer" once
 * closed (`PUT /whatsapp/chats/{id}/cierre`). The same mark Mi día sets: closing it here takes it out of "Sin
 * responder" in both; a new message from the customer reopens it.
 */
export default function CierreChat({ chat, onCambio }) {
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);
  if (!chat.cierre && !chat.sin_responder_desde) return null;

  const marcar = (tipo) => {
    setGuardando(true);
    setError(null);
    api
      .put(`/whatsapp/chats/${chat.chat_id}/cierre`, { tipo })
      .then(() => onCambio())
      .catch((e) => setError(motivo(e, 'No se pudo marcar el chat.')))
      .finally(() => setGuardando(false));
  };

  return (
    <div className={styles.cierre} role="group" aria-label="Cerrar sin responder">
      {chat.cierre ? (
        <>
          <span className={`${styles.chip} ${styles.tono_neutro}`}>{CIERRES[chat.cierre]}</span>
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
