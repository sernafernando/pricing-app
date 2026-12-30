import { create } from 'zustand';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';
import { useAuthStore } from './authStore';

// "Abrir los chats en ventana flotante" (owner 30/12: ticked, and whoever does not want it unticks it) and the size
// each user drags the window to. Kept in the account as one more per-user layout, so it is the same on every computer;
// nothing saved means ticked and the window's own size.
const VIEW = 'whatsapp_ventana';
const toLayout = ({ floating, size }) => {
  const widths = {};
  if (size.width) widths.ancho = size.width;
  if (size.height) widths.alto = size.height;
  const sized = Object.keys(widths).length > 0;
  const columns = { visibility: { flotante: floating }, order: [], ...(sized && { widths }) };
  return { columns: floating && !sized ? null : columns, preset_activo_id: null };
};
const fromLayout = (layout) => {
  const { ancho, alto } = layout?.columns?.widths ?? {};
  return {
    floating: layout?.columns?.visibility?.flotante !== false,
    size: { ...(ancho && { width: ancho }), ...(alto && { height: alto }) },
  };
};

const fresh = () => ({
  saved: true, // the tick the account has, as far as is known
  ticked: false, // the user changed the tick here: a slower answer does not undo it
  resized: {}, // the sides the user changed here, same
  changes: 0,
  loading: null, // the read, on its way or done; resolves to whether it could be read
  queue: Promise.resolve(), // one save at a time, so the account ends with the last one
});
let session = fresh(); // of the logged in user

export const useWhatsappWindowChoice = create((set, get) => {
  const read = () => {
    const mine = session;
    mine.loading ??= mlPublicationsPresetsAPI
      .getLayout(VIEW)
      .then((layout) => {
        if (mine !== session) return false;
        const account = fromLayout(layout);
        mine.saved = account.floating;
        set((now) => ({
          floating: mine.ticked ? now.floating : account.floating,
          size: { ...account.size, ...mine.resized },
        }));
        return true;
      })
      .catch(() => {
        mine.loading = null;
        return false;
      });
    return mine.loading;
  };

  /** Saves what is chosen now. Resolves to whether it was saved; if not, the tick goes back to what the account has. */
  const save = () => {
    const mine = session;
    mine.changes += 1;
    const change = mine.changes;
    const saving = mine.queue.then(async () => {
      if (mine !== session) return false;
      try {
        // The whole layout is saved: without knowing the account's, the rest of it would be lost.
        if (!mine.loading && !(await read())) throw new Error('unread');
        if (mine !== session) return false;
        const { floating, size } = get();
        await mlPublicationsPresetsAPI.saveLayout(VIEW, toLayout({ floating, size }));
        mine.saved = floating;
        return true;
      } catch {
        if (mine === session && change === mine.changes) {
          mine.ticked = false;
          set({ floating: mine.saved });
        }
        return false;
      }
    });
    mine.queue = saving;
    return saving;
  };

  return {
    floating: true,
    size: {}, // { width?, height? } in px

    /** Reads it from the account, once per user; a failure is asked again next time. */
    load: async () => {
      const mine = session;
      if (mine.loading) {
        await mine.loading;
        return;
      }
      const known = await read();
      if (known && mine === session && mine.changes > 0) save(); // what was saved meanwhile did not know the rest
    },

    setFloating: (floating) => {
      session.ticked = true;
      set({ floating });
      return save();
    },

    /** `size`: the sides that changed. One that could not be saved stays on screen and goes with the next change. */
    setSize: (size) => {
      Object.assign(session.resized, size);
      set((now) => ({ size: { ...now.size, ...size } }));
      return save();
    },
  };
});

// Another user, or none: nothing of the one before is left.
useAuthStore.subscribe((now, before) => {
  if (now.user?.id === before.user?.id) return;
  session = fresh();
  useWhatsappWindowChoice.setState({ floating: true, size: {} });
});
