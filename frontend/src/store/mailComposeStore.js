import { create } from 'zustand';
import { useAuthStore } from './authStore';

// The mail being written, in the floating window (components/mail/ComposeWindow.jsx). It lives here and not in the Mail
// page, so it stays open on every page. Only in memory: its text and files stay in the mounted composer.

export const emptyCompose = {
  mail: null, // {id, initial, unsaved, sent}
  next: null, // the initial values of another mail, asked for while this one is unsaved
  minimized: false,
  mailboxes: [], // mine, as the Mail page loaded them
  changes: 0, // one more after each send: the Mail page reloads its list
};

let lastId = 0;
const started = (initial) => {
  lastId += 1;
  return { mail: { id: lastId, initial, unsaved: false, sent: false }, next: null, minimized: false };
};
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export const useMailComposeStore = create((set) => ({
  ...emptyCompose,
  setMailboxes: (mailboxes) => set({ mailboxes }),

  /** Starts a mail. The one already open is never lost silently: the same one comes back, and an unsaved one asks. */
  open: (initial) =>
    set(({ mail }) => {
      if (mail && !mail.sent && same(mail.initial, initial)) return { minimized: false, next: null };
      if (mail?.unsaved) return { minimized: false, next: initial };
      return started(initial);
    }),
  replace: () => set(({ next }) => (next ? started(next) : {})),
  keep: () => set({ next: null }),
  /** Closes mail `id`, or the open one. */
  close: (id) => set(({ mail }) => (id === undefined || mail?.id === id ? { mail: null, next: null, minimized: false } : {})),

  setMinimized: (minimized) => set({ minimized }),
  setUnsaved: (unsaved) => set(({ mail }) => (mail && mail.unsaved !== unsaved ? { mail: { ...mail, unsaved } } : {})),
  /** Mail `id` left. Another one asked for meanwhile takes its place: there is nothing to lose any more. */
  markSent: (id) =>
    set(({ mail, next, changes }) => ({
      changes: changes + 1,
      ...(mail?.id === id && (next ? started(next) : { mail: { ...mail, sent: true, unsaved: false } })),
    })),
}));

// It ends with the session: the next user of this tab never sees this one's mail or mailboxes.
useAuthStore.subscribe((now, before) => {
  if (before.user && now.user?.id !== before.user.id) useMailComposeStore.setState(emptyCompose);
});
