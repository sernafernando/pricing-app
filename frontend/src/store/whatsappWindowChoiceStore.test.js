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
    await Promise.resolve();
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
});
