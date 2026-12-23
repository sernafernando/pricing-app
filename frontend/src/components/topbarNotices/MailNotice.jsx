import { Mail } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { useMailUnread } from '../../hooks/useMailUnread';
import TopbarNotice from './TopbarNotice';
import { useUnreadNotice } from './useUnreadNotice';

const SHOWN = 8;

/** The newest unread mail of the INBOX of my mailboxes. */
async function loadUnreadMail() {
  const { data } = await api.get('/mail/mensajes', { params: { carpeta: 'recibidos', no_leidos: true, limit: SHOWN } });
  return {
    items: data.mensajes.map((m) => ({
      id: m.id,
      who: m.de_nombre || m.de || 'Sin remitente',
      text: m.asunto || '(sin asunto)',
      at: m.fecha,
      to: `/mail?mensaje=${m.id}`,
    })),
  };
}

/** The top bar's envelope (owner 23/12): only for who has a mailbox. Its count is the app's one source of unread mail,
 * so it changes together with the circles of CRM → Mail. */
export default function MailNotice() {
  const { tienePermiso } = usePermisos();
  const enabled = tienePermiso('mail.ver');
  const { carpetas, recibidos } = useMailUnread({ enabled });
  const hasMailbox = enabled && carpetas.length > 0;
  const { notice, arrivals } = useUnreadNotice({ channel: 'mail:nuevo', load: loadUnreadMail, enabled: hasMailbox });
  const total = recibidos() ?? 0;
  return (
    <TopbarNotice
      name="Mail"
      many="mails"
      icon={<Mail size={20} strokeWidth={2} aria-hidden="true" />}
      notice={hasMailbox ? { total, items: notice?.items ?? [], label: `${total} ${total === 1 ? 'mail' : 'mails'} sin leer` } : null}
      arrivals={arrivals}
      allTo="/mail"
    />
  );
}
