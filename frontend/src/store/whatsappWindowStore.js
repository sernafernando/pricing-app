import { create } from 'zustand';
import onAnotherUser from './onAnotherUser';

// WhatsApp's floating window (components/whatsappVentana): one chat, or the list with `chatId` null.
const CLOSED = { open: false, chatId: null, minimized: false };

export const useWhatsappWindow = create((set) => ({
  ...CLOSED,
  show: (chatId = null) => set({ open: true, chatId, minimized: false }),
  close: () => set(CLOSED),
  setMinimized: (minimized) => set({ minimized }),
}));

onAnotherUser(() => useWhatsappWindow.setState(CLOSED));
