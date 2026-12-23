import { create } from 'zustand';
import { menuPersonalAPI } from '../services/api';

/**
 * The user's personal sidebar menu (ODD menu-personal): the entries they hid (`ocultos`, the entries' paths) and
 * the page chosen as home (`inicio`, null = the first permitted page). Saved in the backend, so it follows the user
 * across devices. Hiding only shortens the sidebar; it never changes what the user may open.
 *
 * `cargado` turns true once the saved menu was read, or failed to be read (then the defaults apply, so the sidebar
 * and the home redirect never get stuck). `errorCarga` marks that failure: the defaults are not the user's menu, so
 * the editor must not save over it. `reiniciarMenuPersonal()` forgets it all when the session changes.
 */
export const MENU_VACIO = { ocultos: [], inicio: null };

// The read in flight, shared by every caller; `sesion` drops a read that a session change made stale.
let pedido = null;
let sesion = 0;

export const useMenuPersonalStore = create((set) => ({
  ...MENU_VACIO,
  cargado: false,
  errorCarga: false,

  cargar: () => {
    if (!pedido) {
      const deEstaSesion = sesion;
      const vigente = () => deEstaSesion === sesion;
      pedido = menuPersonalAPI
        .get()
        .then(({ data }) => {
          if (vigente()) {
            set({ ocultos: data?.ocultos ?? [], inicio: data?.inicio ?? null, cargado: true, errorCarga: false });
          }
        })
        .catch(() => {
          if (vigente()) set({ ...MENU_VACIO, cargado: true, errorCarga: true });
        })
        .finally(() => {
          if (vigente()) pedido = null;
        });
    }
    return pedido;
  },

  // Throws when the backend refuses it, so the editor can stay open and say so.
  guardar: async ({ ocultos, inicio }) => {
    const { data } = await menuPersonalAPI.guardar({ ocultos, inicio });
    set({ ocultos: data?.ocultos ?? ocultos, inicio: data?.inicio ?? null, cargado: true, errorCarga: false });
  },

  restablecer: async () => {
    await menuPersonalAPI.restablecer();
    set({ ...MENU_VACIO, cargado: true, errorCarga: false });
  },
}));

export function reiniciarMenuPersonal() {
  sesion += 1;
  pedido = null;
  useMenuPersonalStore.setState({ ...MENU_VACIO, cargado: false, errorCarga: false });
}
