import { useState } from 'react';
import { useLocation } from 'react-router-dom';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { useWhatsappWindow } from '../../store/whatsappWindowStore';
import { useWhatsappWindowChoice } from '../../store/whatsappWindowChoiceStore';
import { LIVE_CHANNEL } from '../whatsappBandeja/live';
import { nombreMedia, titulo } from '../whatsappBandeja/formato';
import TopbarNotice from './TopbarNotice';
import WhatsappGlyph from './WhatsappGlyph';
import { useUnreadNotice } from './useUnreadNotice';
import styles from './TopbarNotice.module.css';

function preview(last) {
  if (!last) return '';
  if (last.eliminado) return 'Mensaje eliminado';
  return `${last.de_mi ? 'Vos: ' : ''}${last.texto || (last.tiene_media ? nombreMedia(last.tipo) : '')}`;
}

const labelOf = (mine, shared) =>
  `WhatsApp sin leer: ${[mine && `${mine} ${mine === 1 ? 'tuyo' : 'tuyos'}`, shared && `${shared} de líneas compartidas`]
    .filter(Boolean)
    .join(' · ')}`;

async function loadUnreadChats() {
  const { data } = await api.get('/whatsapp/unread-chats');
  if (!data.available) return null;
  return {
    total: data.mine,
    shared: data.shared,
    label: labelOf(data.mine, data.shared),
    items: data.chats.map((c) => ({
      id: c.chat_id,
      who: titulo(c),
      text: preview(c.ultimo),
      at: c.ultimo_mensaje,
      ours: Boolean(c.ultimo?.de_mi),
      to: `/whatsapp?chat=${c.chat_id}`,
    })),
  };
}

const changesUnread = (data) => Boolean(data.resync || data.chats?.some((c) => c.new)); // not the ticks

/** The top bar's WhatsApp icon (owner 23/12): the chats I have unread, mine and the other ones on the shared
 * lines counted apart; only for who sees a line. A chat opens in the floating window (owner 30/12), unless the user
 * unticked it here or is in the inbox already. */
export default function WhatsappNotice() {
  const { tienePermiso } = usePermisos();
  const { notice, arrivals } = useUnreadNotice({
    channel: LIVE_CHANNEL,
    load: loadUnreadChats,
    counts: changesUnread,
    enabled: tienePermiso('whatsapp.ver'),
  });
  const { floating, setFloating } = useWhatsappWindowChoice();
  const { show, close } = useWhatsappWindow.getState();
  const [notSaved, setNotSaved] = useState(false);
  const { pathname } = useLocation();
  const inWindow = floating && pathname !== '/whatsapp';
  const choose = async (e) => {
    const { checked } = e.target;
    setNotSaved(false);
    if (!checked) close(); // what is written stays with its chat
    setNotSaved(!(await setFloating(checked)));
  };
  return (
    <TopbarNotice
      name="WhatsApp"
      many="chats"
      icon={<WhatsappGlyph size={20} />}
      activeClass={styles.whatsapp}
      notice={notice}
      arrivals={arrivals}
      allTo="/whatsapp"
      onItem={inWindow ? show : null}
      onSearch={inWindow ? () => show() : null}
    >
      <label className={styles.tick}>
        <input type="checkbox" checked={floating} onChange={choose} />
        Abrir los chats en ventana flotante
      </label>
      {notSaved && (
        <p className={styles.error} role="alert">
          No se pudo guardar. Probá de nuevo.
        </p>
      )}
    </TopbarNotice>
  );
}
