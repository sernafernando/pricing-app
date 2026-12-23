/**
 * Personal sidebar menu store (ODD menu-personal): reads the saved menu once, falls back to the defaults when the
 * backend fails, and forgets it when the session changes, even if a read of the previous session lands later.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { menuPersonalAPI } from '../services/api';
import { useMenuPersonalStore, reiniciarMenuPersonal, MENU_VACIO } from './menuPersonalStore';

const estado = () => {
  const { ocultos, inicio, cargado } = useMenuPersonalStore.getState();
  return { ocultos, inicio, cargado };
};

beforeEach(() => {
  vi.clearAllMocks();
  reiniciarMenuPersonal();
});

describe('menuPersonalStore', () => {
  it('loads the saved menu once for every caller at the same time', async () => {
    menuPersonalAPI.get.mockResolvedValue({ data: { ocultos: ['/claims'], inicio: '/rma' } });
    const { cargar } = useMenuPersonalStore.getState();
    await Promise.all([cargar(), cargar()]);
    expect(menuPersonalAPI.get).toHaveBeenCalledTimes(1);
    expect(estado()).toEqual({ ocultos: ['/claims'], inicio: '/rma', cargado: true });
  });

  it('uses the defaults, loaded, when the backend fails', async () => {
    menuPersonalAPI.get.mockRejectedValue(new Error('500'));
    await useMenuPersonalStore.getState().cargar();
    expect(estado()).toEqual({ ...MENU_VACIO, cargado: true });
    expect(useMenuPersonalStore.getState().errorCarga).toBe(true);
  });

  it('drops a read of the previous session that lands after the session changed', async () => {
    let responder;
    menuPersonalAPI.get.mockReturnValueOnce(new Promise((resolve) => (responder = resolve)));
    const anterior = useMenuPersonalStore.getState().cargar();
    reiniciarMenuPersonal();
    responder({ data: { ocultos: ['/claims'], inicio: '/rma' } });
    await anterior;
    expect(estado()).toEqual({ ...MENU_VACIO, cargado: false });
  });

  it('keeps what the backend saved and forgets it on restablecer', async () => {
    await useMenuPersonalStore.getState().guardar({ ocultos: ['/claims'], inicio: '/rma' });
    expect(estado()).toEqual({ ocultos: ['/claims'], inicio: '/rma', cargado: true });
    await useMenuPersonalStore.getState().restablecer();
    expect(menuPersonalAPI.restablecer).toHaveBeenCalledTimes(1);
    expect(estado()).toEqual({ ...MENU_VACIO, cargado: true });
  });
});
