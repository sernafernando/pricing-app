import { useAuthStore } from './authStore';

/** Calls `reset` when the user closes the session or another one logs in; not when a session expires and the same user
 * comes back: what was open and unsent is still theirs (like Mail's composer). */
export default function onAnotherUser(reset) {
  let last; // whose things these are
  useAuthStore.subscribe((now, before) => {
    last = before.user?.id ?? last;
    const id = now.user?.id;
    const closed = now.loggedOut && !before.loggedOut;
    if (closed || (id != null && last != null && id !== last)) reset();
  });
}
