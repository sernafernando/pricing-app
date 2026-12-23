import { useEffect, useRef, useState } from 'react';
import { usePermisos } from '../../contexts/PermisosContext';
import useWarnBeforeUnload from '../../hooks/useWarnBeforeUnload';
import { useAuthStore } from '../../store/authStore';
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
  const { mail, next, minimized, mailboxes, replace, keep, close, setMinimized, setUnsaved, markSent } = useMailComposeStore();
  const { tienePermiso } = usePermisos();
  const userId = useAuthStore((state) => state.user?.id);
  const [owner] = useState(userId);
  const closing = useRef(null);

  // It ends with the session: the next user of this tab never sees it.
  useEffect(() => {
    if (userId !== owner) close();
  }, [userId, owner, close]);
  useEffect(() => () => clearTimeout(closing.current), []);
  useWarnBeforeUnload(Boolean(mail?.unsaved)); // a reload is the one way out that would lose it

  if (!mail || userId !== owner) return null;

  const sent = (data) => {
    markSent(mail.id);
    // Stay open while it offers to mark the customer's unanswered WhatsApp chats.
    if (data.whatsapp_sin_responder?.length) setMinimized(false);
    else closing.current = setTimeout(() => close(mail.id), CLOSE_AFTER_SEND_MS);
  };

  return (
    <div className={styles.window} data-minimized={minimized} onKeyDown={keepKeys}>
      {next && (
        <div role="alert" className={styles.ask}>
          <span>Tenés un mail sin guardar.</span>
          <button type="button" className={styles.button} onClick={keep}>
            Seguir con este
          </button>
          <button type="button" className={styles.quietButton} onClick={replace}>
            Descartarlo y abrir el otro
          </button>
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
        onUnsaved={setUnsaved}
        onCerrar={() => close(mail.id)}
        onEnviado={sent}
      />
    </div>
  );
}
