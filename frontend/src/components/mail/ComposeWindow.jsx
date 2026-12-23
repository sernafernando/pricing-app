import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { usePermisos } from '../../contexts/PermisosContext';
import useWarnBeforeUnload from '../../hooks/useWarnBeforeUnload';
import { useMailComposeStore } from '../../store/mailComposeStore';
import Redactar from './Redactar';
import styles from './ComposeWindow.module.css';

const CLOSE_AFTER_SEND_MS = 1500; // time to read "Enviado"

// Pages have shortcuts on `window`, and some only skip inputs: typed in the message, a "1" would classify a customer in
// Mi día. The keys stay in the window, except Ctrl+P (the calculator, on every page). A dialog opened from here is
// outside it in the document and keeps its own keys.
const keepKeys = (event) => {
  const calculator = (event.ctrlKey || event.metaKey) && event.key === 'p';
  if (!calculator && event.currentTarget.contains(event.target)) event.stopPropagation();
};

/**
 * The floating window where a mail is written. App mounts it outside the routes, so it stays open, with its text and
 * files, while the user goes through Pricing. On phones it takes the whole page.
 */
export default function ComposeWindow() {
  const { mail, next, closing, minimized, waitingFor, mailboxes, askClose, keep, discard, close, setMinimized, report, markSaved, markSent } =
    useMailComposeStore();
  const { tienePermiso } = usePermisos();
  const timer = useRef(null);
  // Its own element, taken out of the page while the session is expired: the composer stays alive with its text and
  // files, and whoever sits at the login page has nothing to look at.
  const [host] = useState(() => document.createElement('div'));
  const inPage = waitingFor === null;
  useLayoutEffect(() => {
    if (!inPage) return undefined;
    document.body.append(host);
    return () => host.remove();
  }, [host, inPage]);

  useEffect(() => () => clearTimeout(timer.current), []);
  useWarnBeforeUnload(Boolean(mail?.unsaved || mail?.busy)); // a reload would lose it, or how the send ended

  if (!mail) return null;

  const sent = (data) => {
    markSent(mail.id);
    // Stay open while it offers to mark the customer's unanswered WhatsApp chats.
    if (data.whatsapp_sin_responder?.length) setMinimized(false);
    else timer.current = setTimeout(() => close(mail.id), CLOSE_AFTER_SEND_MS);
  };

  return createPortal(
    <div className={styles.window} data-minimized={minimized} onKeyDown={keepKeys}>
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
    </div>,
    host,
  );
}
