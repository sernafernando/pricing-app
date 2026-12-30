import { create } from 'zustand';
import onAnotherUser from './onAnotherUser';

// WhatsApp's floating window (components/whatsappVentana): one chat, or the list with `chatId` null.
const CLOSED = { open: false, chatId: null, minimized: false };

export const useWhatsappWindow = create((set) => ({
  ...CLOSED,
  show: (chatId = null) => set({ open: true, chatId, minimized: false }),
  /** Back to the list, if `chatId` is still the one open. */
  leave: (chatId) => set((now) => (now.chatId === chatId ? { chatId: null } : {})),
  close: () => set(CLOSED),
  setMinimized: (minimized) => set({ minimized }),
}));

onAnotherUser(() => useWhatsappWindow.setState(CLOSED));
