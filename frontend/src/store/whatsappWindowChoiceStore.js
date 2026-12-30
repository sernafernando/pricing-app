import { create } from 'zustand';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';
import { useAuthStore } from './authStore';

// "Abrir los chats en ventana flotante" (owner 30/12: ticked, and whoever does not want it unticks it). Kept in the
// account as one more per-user layout, so it is the same on every computer; nothing saved means ticked.
const VIEW = 'whatsapp_ventana';
const toLayout = (floating) => ({
  columns: floating ? null : { visibility: { flotante: false }, order: [] },
  preset_activo_id: null,
});
const fromLayout = (layout) => layout?.columns?.visibility?.flotante !== false;

const fresh = () => ({
  saved: true, // what the account has, as far as is known
  changes: 0, // the user's changes: an answer from before one of them no longer counts
  loading: null,
  queue: Promise.resolve(), // one save at a time, so the account ends with the last one
});
let session = fresh(); // of the logged in user

export const useWhatsappWindowChoice = create((set) => ({
  floating: true,

  /** Reads it from the account, once per user; a failure is asked again next time. */
  load: () => {
    const mine = session;
    const { changes } = mine;
    mine.loading ??= mlPublicationsPresetsAPI
      .getLayout(VIEW)
      .then((layout) => {
        if (mine !== session || changes !== mine.changes) return;
        mine.saved = fromLayout(layout);
        set({ floating: mine.saved });
      })
      .catch(() => {
        mine.loading = null;
      });
    return mine.loading;
  },

  /** Changes it at once and saves it. Resolves to whether it was saved; if not, it goes back to what the account has. */
  setFloating: (floating) => {
    const mine = session;
    mine.changes += 1;
    const change = mine.changes;
    set({ floating });
    const saving = mine.queue.then(async () => {
      if (mine !== session) return false;
      try {
        await mlPublicationsPresetsAPI.saveLayout(VIEW, toLayout(floating));
        mine.saved = floating;
        return true;
      } catch {
        if (mine === session && change === mine.changes) set({ floating: mine.saved });
        return false;
      }
    });
    mine.queue = saving;
    return saving;
  },
}));

// Another user, or none: nothing of the one before is left.
useAuthStore.subscribe((now, before) => {
  if (now.user?.id === before.user?.id) return;
  session = fresh();
  useWhatsappWindowChoice.setState({ floating: true });
});
