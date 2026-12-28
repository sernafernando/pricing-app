/**
 * Live WhatsApp (owner 23/12: "no se tiene que actualizar toda la pantalla sino entrar el mensaje como un chat"): what
 * an event brings is merged into what is on screen. A message or row that did not change keeps its own object, so
 * React leaves its DOM node alone.
 */

export const LIVE_CHANNEL = 'whatsapp:changed';
/** This tab: the notice of a chat it marked itself comes back with it, and asks for nothing. */
export const TAB_ID = Math.random().toString(36).slice(2, 12);
// Ids are given in storing order, but two messages stored at once may show up out of order: a catch-up asks from a
// little before the newest one it has (merging makes the overlap harmless).
const OVERLAP = 50;
// Our newest messages still without the blue ticks, asked again after a disconnection.
const PENDING_TICKS = 100;
// The messages of the last hour are asked again too: one may have been edited (up to 15 minutes after it was sent)
// while the connection was down, however long that took to notice.
const RECENT_MS = 60 * 60000;
const RECENT = 100;
const RETRY_CAP_MS = 30000;

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const byTime = (a, b) => Date.parse(a.ts) - Date.parse(b.ts) || a.id - b.id;

const editedAt = (m) => Date.parse(m.editado_at) || 0;

/** The newer copy of a message; an answer that arrives late never takes back a tick, its time or an edit. */
function newer(current, incoming) {
  const merged = {
    ...current,
    ...incoming,
    ...(editedAt(current) > editedAt(incoming)
      ? { texto: current.texto, editado: current.editado, editado_at: current.editado_at }
      : {}),
    ack: current.ack == null ? incoming.ack : Math.max(current.ack, incoming.ack ?? 0),
    delivered_at: incoming.delivered_at ?? current.delivered_at,
    read_at: incoming.read_at ?? current.read_at,
  };
  return same(current, merged) ? current : merged;
}

/**
 * `incoming` merged into the thread, by id and in time order: `{ messages, added }` (`added`: the new ids). With
 * `hasOlder` (older pages not loaded yet) a new message from before the first one shown is left for its own page.
 * The same array comes back when nothing changed.
 */
export function mergeMessages(current, incoming, { hasOlder = false } = {}) {
  const known = new Map(current.map((m) => [m.id, m]));
  const added = [];
  let changed = false;
  incoming.forEach((m) => {
    const previous = known.get(m.id);
    if (!previous) {
      if (hasOlder && current.length && byTime(m, current[0]) < 0) return;
      known.set(m.id, m);
      added.push(m.id);
      changed = true;
      return;
    }
    const next = newer(previous, m);
    if (next !== previous) {
      known.set(m.id, next);
      changed = true;
    }
  });
  return { messages: changed ? [...known.values()].sort(byTime) : current, added };
}

/** What to ask for after a disconnection: everything stored since, our messages whose ticks may have moved, and
 * the recent ones, which may have been edited. */
export function catchUpParams(messages, now = Date.now()) {
  const newest = messages.reduce((max, m) => Math.max(max, m.id), 0);
  const ticks = messages.filter((m) => m.de_mi && (m.ack ?? 0) < 3).slice(-PENDING_TICKS);
  const recent = messages.filter((m) => now - Date.parse(m.ts) < RECENT_MS).slice(-RECENT);
  const again = [...new Set([...ticks, ...recent].map((m) => m.id))].sort((a, b) => a - b);
  return {
    after_id: Math.max(0, newest - OVERLAP),
    ...(again.length ? { message_ids: again.join(',') } : {}),
  };
}

const newestFirst = (a, b) => (Date.parse(b.ultimo_mensaje) || 0) - (Date.parse(a.ultimo_mensaje) || 0) || b.chat_id - a.chat_id;

/**
 * The chat list with only the rows of `asked` replaced by `incoming`, newest message first. One asked for and not
 * returned no longer matches the filter: it goes. With `hasMore`, a row older than the last one shown stays for its page.
 */
export function mergeRows(rows, asked, incoming, { hasMore = false } = {}) {
  const wanted = new Set(asked);
  const previous = new Map(rows.map((r) => [r.chat_id, r]));
  const rest = rows.filter((r) => !wanted.has(r.chat_id));
  const last = rest.at(-1);
  const fresh = incoming
    .filter((r) => wanted.has(r.chat_id)) // never a second copy of a row that stays
    .filter((r) => !hasMore || !last || previous.has(r.chat_id) || newestFirst(r, last) < 0)
    .map((r) => (same(previous.get(r.chat_id), r) ? previous.get(r.chat_id) : r));
  return [...rest, ...fresh].sort(newestFirst);
}

/**
 * The first page asked again (after a disconnection or a change), in place of the rows it covers: one that is not in it
 * no longer matches the filter. When more exist than it brings, the rows loaded after its last one stay.
 */
export function mergePage(rows, page, { total }) {
  const previous = new Map(rows.map((r) => [r.chat_id, r]));
  const fresh = page.map((r) => (same(previous.get(r.chat_id), r) ? previous.get(r.chat_id) : r));
  const ids = new Set(page.map((r) => r.chat_id));
  const last = page.at(-1);
  const rest = last && total > page.length ? rows.filter((r) => !ids.has(r.chat_id) && newestFirst(r, last) > 0) : [];
  return [...fresh, ...rest];
}

/**
 * One read at a time for what the events name: the first goes out at once, the ones that arrive meanwhile (a burst of
 * ticks) go together in the next, at least `gapMs` later. Idle = no requests. `read({ ids, resync })` returns a
 * promise (at most `maxIds` at once); when it fails, the same ids are asked again (2 s, then up to 30 s apart).
 */
export function createLiveReader({ read, gapMs, maxIds = 200 }) {
  let ids = new Set();
  let resync = false;
  let ready = false;
  let running = false;
  let stopped = false;
  let timer = null;
  let last = -Infinity;
  let failures = 0;

  const schedule = () => {
    if (stopped || !ready || running || timer != null || (!ids.size && !resync)) return;
    const wait = failures ? Math.min(RETRY_CAP_MS, 1000 * 2 ** failures) : Math.max(0, last + gapMs - Date.now());
    timer = setTimeout(run, wait);
  };
  async function run() {
    timer = null;
    running = true;
    last = Date.now();
    const taken = { ids: [...ids].slice(0, maxIds), resync };
    taken.ids.forEach((id) => ids.delete(id));
    resync = false;
    try {
      await read(taken);
      failures = 0;
    } catch {
      failures += 1;
      taken.ids.forEach((id) => ids.add(id));
      resync = resync || taken.resync;
    }
    running = false;
    schedule();
  }
  return {
    changed(newIds) {
      newIds.forEach((id) => ids.add(id));
      schedule();
    },
    /** Ask for whatever was missed, without waiting out the gap or a retry. */
    resync() {
      resync = true;
      failures = 0;
      last = -Infinity;
      clearTimeout(timer);
      timer = null;
      schedule();
    },
    setReady(value) {
      ready = value;
      schedule();
    },
    stop() {
      stopped = true;
      clearTimeout(timer);
    },
  };
}
