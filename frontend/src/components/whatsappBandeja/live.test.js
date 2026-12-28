/** Merging what a live event brings (owner 23/12), and the pace of the reads it causes. Invented data. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { catchUpParams, createLiveReader, mergeMessages, mergePage, mergeRows } from './live';

const msg = (id, minute, extra) => ({ id, ts: `2026-12-23T12:${String(minute).padStart(2, '0')}:00Z`, de_mi: false, ack: null, ...extra });
const row = (chat_id, minute, extra) => ({ chat_id, ultimo_mensaje: `2026-12-23T12:${String(minute).padStart(2, '0')}:00Z`, ...extra });
const ids = (list) => list.map((x) => x.id ?? x.chat_id);

describe('mergeMessages', () => {
  const thread = [msg(1, 1), msg(2, 2, { de_mi: true, ack: 1 }), msg(3, 3)];

  it('adds only the new message, once, and keeps every other object', () => {
    const { messages, added } = mergeMessages(thread, [msg(4, 4), msg(4, 4), { ...thread[0] }]);
    expect(ids(messages)).toEqual([1, 2, 3, 4]);
    expect(added).toEqual([4]);
    messages.slice(0, 3).forEach((m, i) => expect(m).toBe(thread[i]));
  });

  it('gives back the same array when nothing changed', () => {
    expect(mergeMessages(thread, [{ ...thread[1] }]).messages).toBe(thread);
  });

  it('puts a message stored late in its place by time', () => {
    expect(ids(mergeMessages(thread, [msg(9, 2)]).messages)).toEqual([1, 2, 9, 3]);
  });

  it('raises a tick with its time and never takes them back', () => {
    const read = mergeMessages(thread, [{ ...thread[1], ack: 3, read_at: 'R' }]).messages;
    expect(read[1]).toMatchObject({ ack: 3, read_at: 'R' });
    expect(mergeMessages(read, [{ ...thread[1], ack: 1, read_at: null }]).messages).toBe(read);
  });

  it('leaves a message older than the first page for that page', () => {
    expect(mergeMessages(thread, [msg(9, 0)], { hasOlder: true })).toEqual({ messages: thread, added: [] });
    expect(ids(mergeMessages(thread, [msg(9, 0)]).messages)).toEqual([9, 1, 2, 3]);
  });
});

it('after a disconnection asks from its newest message and for the ticks still open', () => {
  const thread = [msg(500, 1, { de_mi: true, ack: 2 }), msg(501, 2, { de_mi: true, ack: 3 }), msg(502, 3)];
  expect(catchUpParams(thread)).toEqual({ after_id: 452, message_ids: '500' });
  expect(catchUpParams([])).toEqual({ after_id: 0 });
});

it('an answer read before an edit never brings the old text back', () => {
  const thread = [msg(1, 1, { de_mi: true, ack: 1, texto: 'segunda', editado: true, editado_at: '2026-12-23T12:03:00Z' })];
  const copia = (texto, minuto) => mergeMessages(thread, [msg(1, 1, { de_mi: true, ack: 3, texto, editado: minuto != null, editado_at: minuto && `2026-12-23T12:0${minuto}:00Z` })]).messages[0];
  expect(copia('original', null)).toMatchObject({ texto: 'segunda', editado: true, ack: 3 });
  expect(copia('primera', 2)).toMatchObject({ texto: 'segunda', editado_at: '2026-12-23T12:03:00Z' });
  expect(copia('tercera', 4)).toMatchObject({ texto: 'tercera' });
});

it('after a disconnection also asks for the messages that could still be edited meanwhile', () => {
  const thread = [msg(500, 1, { de_mi: true, ack: 3 }), msg(501, 30), msg(502, 40, { de_mi: true, ack: 3 })];
  expect(catchUpParams(thread, Date.parse('2026-12-23T13:20:00Z')).message_ids).toBe('501,502');
  // a busy hour never pushes out our messages still without their ticks
  const muchos = [msg(1, 1, { de_mi: true, ack: 1 }), ...Array.from({ length: 150 }, (_, i) => msg(600 + i, 50))];
  const pedidos = catchUpParams(muchos, Date.parse('2026-12-23T13:20:00Z')).message_ids.split(',');
  expect(pedidos).toContain('1');
  expect(pedidos).toHaveLength(101);
});

describe('the list', () => {
  const rows = [row(1, 9), row(2, 8), row(3, 7)];

  it('moves the changed chat up and keeps the other rows', () => {
    const merged = mergeRows(rows, [3], [row(3, 30)]);
    expect(ids(merged)).toEqual([3, 1, 2]);
    expect(merged[1]).toBe(rows[0]);
    expect(merged[2]).toBe(rows[1]);
  });

  it('drops a chat the filter no longer matches and adds one that now does', () => {
    expect(ids(mergeRows(rows, [2, 4], [row(4, 20)]))).toEqual([4, 1, 3]);
  });

  it('does not add a chat that belongs further down than what is loaded', () => {
    expect(ids(mergeRows(rows, [5], [row(5, 1)], { hasMore: true }))).toEqual([1, 2, 3]);
    expect(ids(mergeRows(rows, [5], [row(5, 1)]))).toEqual([1, 2, 3, 5]);
  });

  it('never shows a chat twice, even if the answer brings one not asked for', () => {
    expect(ids(mergeRows(rows, [3], [row(3, 30), row(1, 9)]))).toEqual([3, 1, 2]);
  });

  it('refreshes the first page over a longer list', () => {
    const merged = mergePage(rows, [row(3, 40), { ...rows[0] }], { total: 2 });
    expect(ids(merged)).toEqual([3, 1]);
    expect(merged[1]).toBe(rows[0]);
    expect(ids(mergePage([...rows, row(4, 6)], [row(9, 50), { ...rows[0] }, { ...rows[1] }], { total: 5 }))).toEqual([9, 1, 2, 3, 4]);
  });
});

it('the page drops the chats the filter no longer matches, wherever they were', () => {
  const rows = [row(1, 9), row(2, 8), row(3, 7)];
  expect(mergePage([rows[0]], [], { total: 0 })).toEqual([]);
  expect(ids(mergePage(rows, [rows[0], rows[1]], { total: 2 }))).toEqual([1, 2]);
  // more rows exist than the page brings: only what comes after its last one stays
  expect(ids(mergePage(rows, [rows[1]], { total: 8 }))).toEqual([2, 3]);
});

describe('createLiveReader', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());
  const pass = (ms) => vi.advanceTimersByTimeAsync(ms);

  it('reads at once, then joins a burst into one read per gap, and none when idle', async () => {
    const read = vi.fn().mockResolvedValue();
    const reader = createLiveReader({ read, gapMs: 1000 });
    reader.changed([1]);
    await pass(5000);
    expect(read).not.toHaveBeenCalled(); // not ready: nothing loaded to merge into
    reader.setReady(true);
    await pass(0);
    expect(read.mock.calls).toEqual([[{ ids: [1], resync: false }]]);
    for (let i = 2; i <= 6; i += 1) {
      reader.changed([i]);
      await pass(100);
    }
    await pass(1000);
    expect(read).toHaveBeenCalledTimes(2);
    expect(read).toHaveBeenLastCalledWith({ ids: [2, 3, 4, 5, 6], resync: false });
    await pass(600000);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('never asks for more ids at once than one answer brings', async () => {
    const read = vi.fn().mockResolvedValue();
    const reader = createLiveReader({ read, gapMs: 1000, maxIds: 2 });
    reader.changed([1, 2, 3]);
    reader.setReady(true);
    await pass(1000);
    expect(read.mock.calls.map(([p]) => p.ids)).toEqual([[1, 2], [3]]);
  });

  it('asks again for what a failed read left out', async () => {
    const read = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue();
    const reader = createLiveReader({ read, gapMs: 1000 });
    reader.setReady(true);
    reader.changed([7]);
    await pass(1000);
    expect(read).toHaveBeenCalledTimes(1);
    await pass(1000);
    expect(read).toHaveBeenLastCalledWith({ ids: [7], resync: false });
  });

  it('a reconnection does not wait for the retry, and a stopped reader reads nothing', async () => {
    const read = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue();
    const reader = createLiveReader({ read, gapMs: 1000 });
    reader.setReady(true);
    reader.changed([7]);
    await pass(10);
    reader.resync();
    await pass(0);
    expect(read).toHaveBeenLastCalledWith({ ids: [7], resync: true });
    reader.stop();
    reader.changed([8]);
    await pass(60000);
    expect(read).toHaveBeenCalledTimes(2);
  });
});
