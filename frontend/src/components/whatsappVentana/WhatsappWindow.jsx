import { Suspense, lazy, useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import { usePermisos } from '../../contexts/PermisosContext';
import useWarnBeforeUnload from '../../hooks/useWarnBeforeUnload';
import { useAuthStore } from '../../store/authStore';
import { hasUnsent, useChatDrafts } from '../../store/whatsappDraftsStore';
import { useWhatsappWindow } from '../../store/whatsappWindowStore';
import { useWhatsappWindowChoice } from '../../store/whatsappWindowChoiceStore';
import ErrorBoundary from '../ErrorBoundary';

const OpenWindow = lazy(() => import('./OpenWindow'));

/**
 * WhatsApp over any page (owner 30/12), like Mail's composer: `AppLayout` mounts it outside the page and inside the live
 * stream, so it stays while the user goes through Pricing. Not in the inbox, where the chat would be twice, nor for who
 * unticked "Abrir los chats en ventana flotante".
 */
export default function WhatsappWindow() {
  const { tienePermiso } = usePermisos();
  const allowed = tienePermiso('whatsapp.ver');
  const userId = useAuthStore((state) => state.user?.id);
  const { floating, load } = useWhatsappWindowChoice();
  const open = useWhatsappWindow((state) => state.open);
  const { pathname } = useLocation();
  useWarnBeforeUnload(Boolean(useChatDrafts(hasUnsent))); // written in the window or in the inbox, a reload loses it
  useEffect(() => {
    if (allowed) load();
  }, [allowed, load, userId]);

  if (!allowed || !floating || !open || pathname === '/whatsapp') return null;
  return (
    <ErrorBoundary>
      <Suspense fallback={null}>
        <OpenWindow />
      </Suspense>
    </ErrorBoundary>
  );
}
