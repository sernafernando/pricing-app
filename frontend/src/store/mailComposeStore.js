import { create } from 'zustand';
import { useAuthStore } from './authStore';

// The mail being written, in the floating window (components/mail/ComposeWindow.jsx). It lives here and not in the Mail
// page, so it stays open on every page. Only in memory: its text and files stay in the mounted composer, never on the disk.

export const emptyCompose = {
  mail: null, // {id, initial, draftId, unsaved, busy, sent}; busy: a send or a save is in progress
  next: null, // the initial values of another mail, asked for while this one is unsaved or busy
  closing: false, // the user wants to close it and it is unsaved: asked first
  minimized: false,
  waitingFor: null, // the id of the user whose session expired with this mail unsaved: hidden until they are back
  mailboxes: [], // mine, as the Mail page loaded them
  changes: 0, // one more after each send: the Mail page reloads its list
  saves: 0, // one more after each saved draft: the Mail page reloads its drafts
};

const CLOSED = { mail: null, next: null, closing: false, minimized: false };
let lastId = 0;
const started = (initial) => {
  lastId += 1;
  const mail = { id: lastId, initial, draftId: initial.borrador_id ?? null, unsaved: false, busy: false, sent: false };
  return { ...CLOSED, mail };
};
// A draft is the same one whatever its text; a new mail saved as a draft is not "a new mail" any more.
const isSame = (mail, initial) =>
  mail.draftId || initial.borrador_id
    ? mail.draftId === initial.borrador_id
    : JSON.stringify(mail.initial) === JSON.stringify(initial);

// The open mail changed: what was asked about it may be answered already.
const settled = (state, change) => {
  const mail = { ...state.mail, ...change };
  if (!mail.busy && !mail.unsaved && state.next) return started(state.next);
  return { mail, closing: state.closing && mail.unsaved && !mail.busy };
};

export const useMailComposeStore = create((set) => ({
  ...emptyCompose,
  setMailboxes: (mailboxes) => set({ mailboxes }),

  /** Starts a mail. The one already open is never lost silently: the same one comes back, an unsaved one asks, and one
   * being sent finishes first. */
  open: (initial) =>
    set(({ mail }) => {
      if (mail && !mail.sent) {
        const free = !mail.unsaved && !mail.busy;
        // A draft without changes starts again: `initial` has its text as it is now on the server.
        if (isSame(mail, initial) && !(free && mail.draftId)) return { minimized: false, next: null, closing: false };
        if (!free) return { minimized: false, next: initial, closing: false };
      }
      return started(initial);
    }),
  /** The user wants to close it: asks when something would be lost, and waits for a send. */
  askClose: () =>
    set(({ mail }) => {
      if (!mail || mail.busy) return {};
      return mail.unsaved ? { closing: true, next: null, minimized: false } : CLOSED;
    }),
  keep: () => set({ next: null, closing: false }),
  discard: () => set(({ mail, next }) => (mail?.busy ? {} : next ? started(next) : CLOSED)),
  /** Closes mail `id`, if it is still the open one. */
  close: (id) => set(({ mail }) => (mail?.id === id ? CLOSED : {})),

  setMinimized: (minimized) => set({ minimized }),
  /** What the composer says of itself: `{unsaved, busy}`. */
  report: (change) => set((state) => (state.mail ? settled(state, change) : {})),
  markSaved: (draftId) => set((state) => ({ saves: state.saves + 1, ...(state.mail && { mail: { ...state.mail, draftId } }) })),
  /** Mail `id` left. Another one asked for meanwhile takes its place: there is nothing to lose any more. */
  markSent: (id) =>
    set((state) => ({
      changes: state.changes + 1,
      ...(state.mail?.id === id && settled(state, { sent: true, unsaved: false, busy: false })),
    })),
}));

// The session ended. Cerrar sesión drops the mail; an expired session keeps an unsaved one, only in this tab's memory and
// out of the page (ComposeWindow), until the same user is back. Anybody else who logs in starts empty.
useAuthStore.subscribe((now, before) => {
  const id = now.user?.id;
  const closed = now.loggedOut && !before.loggedOut; // even if it expired while it was closing
  if (id === before.user?.id && !closed) return;
  const { mail, waitingFor } = useMailComposeStore.getState();
  const atStake = !now.loggedOut && (mail?.unsaved || mail?.busy);
  if (!now.user && atStake) useMailComposeStore.setState({ waitingFor: before.user.id });
  else if (now.user && waitingFor === id) useMailComposeStore.setState({ waitingFor: null, minimized: false });
  else useMailComposeStore.setState(emptyCompose);
});
