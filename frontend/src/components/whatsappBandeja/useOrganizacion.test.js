/**
 * useOrganizacion: a change settles only once the lists were read again (so a second click never works on a stale
 * order), and a reload that fails after the first one keeps the last good lists. Invented folders and flags.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import api from '../../services/api';
import { useOrganizacion } from './useOrganizacion';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const CARPETAS = [
  { id: 1, nombre: 'Clientes grandes', orden: 0 },
  { id: 2, nombre: 'Licitaciones', orden: 1 },
];
const MOVIDAS = [
  { id: 1, nombre: 'Clientes grandes', orden: 1 },
  { id: 2, nombre: 'Licitaciones', orden: 0 },
];
const ETIQUETAS = [{ id: 9, nombre: 'Urgente', color: 'rojo', global: true }];

let carpetas;
beforeEach(() => {
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  carpetas = () => Promise.resolve({ data: CARPETAS });
  api.get.mockImplementation((url) =>
    url === '/whatsapp/carpetas' ? carpetas() : Promise.resolve({ data: ETIQUETAS }),
  );
  api.put.mockResolvedValue({ data: {} });
});

describe('useOrganizacion', () => {
  it('settles a move only after the folders were read again', async () => {
    const { result } = renderHook(() => useOrganizacion());
    await waitFor(() => expect(result.current.disponible).toBe(true));
    let releer;
    carpetas = () => new Promise((r) => (releer = () => r({ data: MOVIDAS })));

    let listo = false;
    let movida;
    act(() => {
      movida = result.current.moverCarpeta(2, -1).then(() => (listo = true));
    });
    await waitFor(() => expect(releer).toBeDefined());
    await Promise.resolve();
    expect(listo).toBe(false);

    await act(async () => {
      releer();
      await movida;
    });
    expect(listo).toBe(true);
    expect(result.current.carpetas.map((c) => c.id)).toEqual([2, 1]);
  });

  it('keeps the last good lists when a later reload fails', async () => {
    const { result } = renderHook(() => useOrganizacion());
    await waitFor(() => expect(result.current.disponible).toBe(true));
    carpetas = () => Promise.reject(new Error('red'));

    await act(async () => {
      await result.current.renombrarCarpeta(1, 'Grandes').catch(() => {});
    });

    expect(result.current.disponible).toBe(true);
    expect(result.current.carpetas).toEqual(CARPETAS);
  });

  it('stays unavailable when the first read fails', async () => {
    carpetas = () => Promise.reject(new Error('red'));
    const { result } = renderHook(() => useOrganizacion());
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await act(async () => {});
    expect(result.current.disponible).toBe(false);
  });
});
