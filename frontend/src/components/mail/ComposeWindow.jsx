import { useEffect, useRef } from 'react';
import { usePermisos } from '../../contexts/PermisosContext';
import useWarnBeforeUnload from '../../hooks/useWarnBeforeUnload';
import { useMailComposeStore } from '../../store/mailComposeStore';
import FloatingWindow from '../floating/FloatingWindow';
import Redactar from './Redactar';
import styles from './ComposeWindow.module.css';

const CLOSE_AFTER_SEND_MS = 1500; // time to read "Enviado"

/**
 * The floating window where a mail is written. App mounts it outside the routes, so it stays open, with its text and
 * files, while the user goes through Pricing. On phones it takes the whole page.
 */
export default function ComposeWindow() {
  const { mail, next, closing, minimized, waitingFor, mailboxes, askClose, keep, discard, close, setMinimized, report, markSaved, markSent } =
    useMailComposeStore();
  const { tienePermiso } = usePermisos();
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  useWarnBeforeUnload(Boolean(mail?.unsaved || mail?.busy)); // a reload would lose it, or how the send ended

  if (!mail) return null;

  const sent = (data) => {
    markSent(mail.id);
    // Stay open while it offers to mark the customer's unanswered WhatsApp chats.
    if (data.whatsapp_sin_responder?.length) setMinimized(false);
    else timer.current = setTimeout(() => close(mail.id), CLOSE_AFTER_SEND_MS);
  };

  return (
    <FloatingWindow className={styles.window} minimized={minimized} inPage={waitingFor === null}>
      {(next || closing) && (
        <div role="alert" className={styles.ask}>
          <span>{mail.busy ? 'Se está enviando o guardando este mail. Cuando termine se abre el otro.' : 'Tenés un mail sin guardar.'}</span>
          <button type="button" className={styles.button} onClick={keep}>
            Seguir con este
          </button>
          {!mail.busy && (
            <button type="button" className={styles.quietButton} onClick={discard}>
              Descartar este
            </button>
          )}
        </div>
      )}
      <Redactar
        key={mail.id}
        buzones={mailboxes}
        inicial={mail.initial}
        puedeEnviar={tienePermiso('mail.escribir')}
        titulo={mail.initial.en_respuesta_a ? 'Respuesta' : 'Nuevo mail'}
        minimized={minimized}
        onMinimize={setMinimized}
        onState={report}
        onSaved={markSaved}
        onCerrar={askClose}
        onEnviado={sent}
      />
    </FloatingWindow>
  );
}
