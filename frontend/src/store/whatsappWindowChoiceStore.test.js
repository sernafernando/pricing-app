/** "Abrir los chats en ventana flotante": ticked unless the user said no, kept in the account. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from '@testing-library/react';
import api from '../services/api';
import { useAuthStore } from './authStore';
import { useWhatsappWindowChoice } from './whatsappWindowChoiceStore';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));
vi.mock('./authStore', async () => ({ useAuthStore: (await import('zustand')).create(() => ({ user: null })) }));

const URL = '/ml-publications/layouts/whatsapp_ventana';
const OFF = { columns: { visibility: { flotante: false }, order: [] }, preset_activo_id: null };
const TICKED = { columns: null, preset_activo_id: null };
const choice = () => useWhatsappWindowChoice.getState();
const login = (id) => act(() => useAuthStore.setState({ user: id ? { id } : null }));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((ok, no) => { resolve = ok; reject = no; });
  return { promise, resolve, reject };
};

beforeEach(() => {
  login(null);
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: TICKED });
  api.put.mockImplementation((_, body) => Promise.resolve({ data: body }));
  login(7);
});

describe('floating window choice', () => {
  it('is ticked when nothing is saved or it cannot be read', async () => {
    await choice().load();
    expect(api.get).toHaveBeenCalledWith(URL);
    expect(choice().floating).toBe(true);
    login(8);
    api.get.mockRejectedValue(new Error('red'));
    await choice().load();
    expect(choice().floating).toBe(true);
  });

  it('is read once, and is the one the user saved', async () => {
    api.get.mockResolvedValue({ data: OFF });
    await Promise.all([choice().load(), choice().load()]);
    await choice().load();
    expect(choice().floating).toBe(false);
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('a read that failed is asked again next time', async () => {
    api.get.mockRejectedValueOnce(new Error('red')).mockResolvedValue({ data: OFF });
    await choice().load();
    await choice().load();
    expect(choice().floating).toBe(false);
  });

  it('changes at once and is saved in the account, both ways', async () => {
    const off = choice().setFloating(false);
    expect(choice().floating).toBe(false);
    expect(await off).toBe(true);
    expect(api.put).toHaveBeenLastCalledWith(URL, OFF);
    await choice().setFloating(true);
    expect(choice().floating).toBe(true);
    expect(api.put).toHaveBeenLastCalledWith(URL, TICKED);
  });

  it('goes back and says so when it could not be saved', async () => {
    api.put.mockRejectedValue(new Error('red'));
    expect(await choice().setFloating(false)).toBe(false);
    expect(choice().floating).toBe(true);
  });

  it('two quick changes reach the account in order, and the last one stays', async () => {
    const first = deferred();
    api.put.mockReturnValueOnce(first.promise);
    const one = choice().setFloating(false);
    const two = choice().setFloating(true);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledTimes(1);
    first.reject(new Error('red'));
    await Promise.all([one, two]);
    expect(api.put).toHaveBeenLastCalledWith(URL, TICKED);
    expect(choice().floating).toBe(true);
  });

  it('an answer that was on its way does not undo what the user just chose', async () => {
    const slow = deferred();
    api.get.mockReturnValue(slow.promise);
    const loading = choice().load();
    await choice().setFloating(false);
    slow.resolve({ data: TICKED });
    await loading;
    expect(choice().floating).toBe(false);
  });

  it('is never the one of the user who was logged in before', async () => {
    const slow = deferred();
    api.get.mockReturnValueOnce(slow.promise);
    const loading = choice().load();
    login(8);
    await choice().load();
    slow.resolve({ data: OFF });
    await loading;
    expect(choice().floating).toBe(true);
    await choice().setFloating(false);
    login(7);
    expect(choice().floating).toBe(true);
  });

  it('a change of the user before that fails late does not touch the one of now', async () => {
    const slow = deferred();
    api.put.mockReturnValueOnce(slow.promise);
    const saving = choice().setFloating(false);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledTimes(1)); // it left
    login(8);
    await choice().setFloating(false);
    slow.reject(new Error('red'));
    await saving;
    expect(choice().floating).toBe(false);
  });

  // Owner 30/12: "que se pueda resizear el flotante, para que lo ajuste cada uno a su gusto y guarde eso".
  const sized = (flotante, ancho, alto) => ({
    columns: { visibility: { flotante }, order: [], widths: { ancho, alto } },
    preset_activo_id: null,
  });

  it('has no size of its own until the user gives it one, which is saved with the tick', async () => {
    expect(choice().size).toEqual({});
    await choice().setSize({ width: 520 });
    expect(api.put).toHaveBeenLastCalledWith(URL, {
      columns: { visibility: { flotante: true }, order: [], widths: { ancho: 520 } },
      preset_activo_id: null,
    });
    await choice().setSize({ height: 700 }); // the other side keeps its own
    expect(choice().size).toEqual({ width: 520, height: 700 });
    expect(api.put).toHaveBeenLastCalledWith(URL, sized(true, 520, 700));
    await choice().setFloating(false);
    expect(api.put).toHaveBeenLastCalledWith(URL, sized(false, 520, 700));
    await choice().setFloating(true);
    expect(choice().size).toEqual({ width: 520, height: 700 });
    expect(api.put).toHaveBeenLastCalledWith(URL, sized(true, 520, 700));
  });

  it('comes back with the size saved, and another user starts without it', async () => {
    api.get.mockResolvedValue({ data: sized(true, 520, 700) });
    await choice().load();
    expect(choice()).toMatchObject({ floating: true, size: { width: 520, height: 700 } });
    login(8);
    expect(choice().size).toEqual({});
  });

  it('a size that could not be saved stays on screen and goes with the next change', async () => {
    api.put.mockRejectedValueOnce(new Error('red'));
    expect(await choice().setSize({ width: 520, height: 700 })).toBe(false);
    expect(choice().size).toEqual({ width: 520, height: 700 });
    await choice().setFloating(false);
    expect(api.put).toHaveBeenLastCalledWith(URL, sized(false, 520, 700));
  });

  it('resizing before the account answers does not lose the tick saved there, nor unticking the size', async () => {
    const slow = deferred();
    api.get.mockReturnValueOnce(slow.promise);
    const loading = choice().load();
    await choice().setSize({ width: 600 });
    slow.resolve({ data: sized(false, 520, 700) });
    await loading;
    expect(choice()).toMatchObject({ floating: false, size: { width: 600, height: 700 } });
    await vi.waitFor(() => expect(api.put).toHaveBeenLastCalledWith(URL, sized(false, 600, 700)));

    login(8);
    const other = deferred();
    api.get.mockReturnValueOnce(other.promise);
    const again = choice().load();
    await choice().setFloating(false);
    other.resolve({ data: sized(true, 520, 700) });
    await again;
    expect(choice()).toMatchObject({ floating: false, size: { width: 520, height: 700 } });
    await vi.waitFor(() => expect(api.put).toHaveBeenLastCalledWith(URL, sized(false, 520, 700)));
  });

  it('what could not be read is read before saving, so nothing of the account is overwritten', async () => {
    api.get.mockRejectedValueOnce(new Error('red')).mockResolvedValue({ data: sized(false, 520, 700) });
    await choice().load();
    expect(await choice().setSize({ width: 600 })).toBe(true);
    expect(api.put.mock.calls).toEqual([[URL, sized(false, 600, 700)]]);
    expect(choice()).toMatchObject({ floating: false, size: { width: 600, height: 700 } });
  });

  it('and if it still can not be read, nothing is saved', async () => {
    api.get.mockRejectedValue(new Error('red'));
    await choice().load();
    expect(await choice().setFloating(false)).toBe(false);
    expect(choice().floating).toBe(true);
    expect(api.put).not.toHaveBeenCalled();
  });
});
