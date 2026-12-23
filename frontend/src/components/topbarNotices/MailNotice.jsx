import { useRef } from 'react';
import { Mail } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import TopbarNotice from './TopbarNotice';
import { useUnreadNotice } from './useUnreadNotice';

const SHOWN = 8;

/** Unread mail of the INBOX of my mailboxes: the same count as Recibidos and Sin leer in CRM → Mail. */
async function loadUnreadMail() {
  const { data } = await api.get('/mail/mensajes', { params: { carpeta: 'recibidos', no_leidos: true, limit: SHOWN } });
  return {
    total: data.no_leidos,
    items: data.mensajes.map((m) => ({
      id: m.id,
      who: m.de_nombre || m.de || 'Sin remitente',
      text: m.asunto || '(sin asunto)',
      at: m.fecha,
      to: `/mail?mensaje=${m.id}`,
    })),
  };
}

/** The top bar's envelope (owner 23/12): only for who has a mailbox. */
export default function MailNotice() {
  const { tienePermiso } = usePermisos();
  const hasMailbox = useRef(false);
  const load = async () => {
    if (!hasMailbox.current) {
      const { data } = await api.get('/mail/mis-buzones');
      if (!data?.length) return null;
      hasMailbox.current = true;
    }
    return loadUnreadMail();
  };
  const { notice, arrivals } = useUnreadNotice({ channel: 'mail:nuevo', load, enabled: tienePermiso('mail.ver') });
  return (
    <TopbarNotice
      name="Mail"
      one="mail"
      many="mails"
      icon={<Mail size={20} strokeWidth={2} aria-hidden="true" />}
      notice={notice}
      arrivals={arrivals}
      allTo="/mail"
    />
  );
}
