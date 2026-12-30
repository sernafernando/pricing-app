import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Expand, Maximize2, Minus, X } from 'lucide-react';
import { useWhatsappWindow } from '../../store/whatsappWindowStore';
import { useWhatsappWindowChoice } from '../../store/whatsappWindowChoiceStore';
import FloatingWindow from '../floating/FloatingWindow';
import WhatsappGlyph from '../topbarNotices/WhatsappGlyph';
import ChatLista from '../whatsappBandeja/ChatLista';
import Conversacion from '../whatsappBandeja/Conversacion';
import { titulo } from '../whatsappBandeja/formato';
import { useChatList } from '../whatsappBandeja/useChatList';
import inbox from '../whatsappBandeja/WhatsappBandeja.module.css';
import useRoomForMail from './useRoomForMail';
import styles from './WhatsappWindow.module.css';

/** The window while it is open: the inbox's own list or one of its chats, one at a time. Minimized, the chat stays
 * mounted and live, but nothing that comes in is told as read. */
export default function OpenWindow() {
  const { chatId, minimized, show, leave, close, setMinimized } = useWhatsappWindow();
  const { size, setSize } = useWhatsappWindowChoice();
  const navigate = useNavigate();
  const [now] = useState(() => new Date());
  const [read, setRead] = useState(null); // the open chat as it was read: it may not be in the list's page
  const chats = useChatList({ elegido: chatId });
  useRoomForMail(minimized, setMinimized);

  const row = [chats.datos?.items.find((c) => c.chat_id === chatId), chats.filaViva].find((c) => c?.chat_id === chatId);
  const chat = row ?? (read?.chat_id === chatId ? read : null);
  const unread = minimized ? (row?.unread ?? 0) : 0;
  const unreadText = unread === 1 ? '1 mensaje sin leer' : `${unread} mensajes sin leer`;
  return (
    <FloatingWindow className={styles.size} minimized={minimized} size={size} onResize={setSize}>
      <section className={styles.window} aria-label="Ventana de WhatsApp" data-minimized={minimized}>
        <div className={styles.head}>
          <span className={styles.glyph} aria-hidden="true">
            <WhatsappGlyph size={16} />
          </span>
          <span className={styles.title} data-title onClick={minimized ? () => setMinimized(false) : undefined}>
            {minimized && chat ? titulo(chat) : 'WhatsApp'}
          </span>
          {unread > 0 && (
            <span role="img" className={styles.unread} aria-label={unreadText} title={unreadText}>
              {unread > 99 ? '99+' : unread}
            </span>
          )}
          <button
            type="button"
            className={styles.button}
            aria-label="Abrir en la bandeja completa"
            title="Abrir en la bandeja completa"
            onClick={() => {
              navigate(chatId ? `/whatsapp?chat=${chatId}` : '/whatsapp');
              close();
            }}
          >
            <Expand size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className={styles.button}
            aria-label={minimized ? 'Restaurar' : 'Minimizar'}
            title={minimized ? 'Restaurar' : 'Minimizar'}
            onClick={() => setMinimized(!minimized)}
          >
            {minimized ? <Maximize2 size={16} aria-hidden="true" /> : <Minus size={16} aria-hidden="true" />}
          </button>
          <button type="button" className={styles.button} aria-label="Cerrar" title="Cerrar" onClick={close}>
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        <div className={`${styles.body} ${inbox.enVentana}`}>
          {chatId ? (
            <Conversacion
              key={chatId}
              enVentana
              oculta={minimized}
              chatId={chatId}
              ahora={now}
              fila={chats.filaViva}
              onChat={setRead}
              onCambio={() => chats.cambio(chatId)}
              onVisto={chats.visto}
              onNoLeido={(id) => {
                chats.noLeido(id);
                leave(id); // open, it would be seen again
              }}
              onElegir={show}
              onVolver={() => show()}
            />
          ) : (
            <ChatLista {...chats.lista} elegido={null} onElegir={show} />
          )}
        </div>
      </section>
    </FloatingWindow>
  );
}
