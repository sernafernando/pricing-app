import { create } from 'zustand';
import api from '../services/api';

const JUNTAR_MS = 50; // every component asks on its own; asks this close together are one request

let turno = 0; // the newest request
let aceptado = 0; // answers up to this one no longer count: a newer one came, or an action started after it was asked
let enCurso = 0; // actions running
let enUso = 0; // components using it
let timer = null;

// What an action changes in the counts, from the rows on screen: [{buzon_id, carpeta, n}]. Rows of other pages are not
// known here; the server's count, asked when the action ends, has them.
const cambiosDe = (filas, { leido, carpeta, borrar }) =>
  filas.flatMap((m) => {
    const en = (nombre, n) => ({ buzon_id: m.buzon_id, carpeta: nombre, n });
    if (leido !== undefined) return m.entrante && m.leido !== leido ? [en(m.carpeta, leido ? -1 : 1)] : [];
    if (!m.entrante || m.leido !== false) return [];
    if (borrar) return [en(m.carpeta, -1)];
    return carpeta ? [en(m.carpeta, -1), en(carpeta, 1)] : [];
  });

/**
 * The one source of the user's unread mail counts, for the whole app: the folder tree of `/mail/carpetas` (null until
 * it loads once). Components read it through `useMailUnread`, which keeps it live.
 */
export const useMailUnreadStore = create((set) => {
  const pedir = () => {
    if (enCurso > 0) return; // `terminar` asks
    turno += 1;
    const mio = turno;
    api
      .get('/mail/carpetas')
      .then(({ data }) => {
        if (mio <= aceptado) return;
        aceptado = mio;
        set({ carpetas: data || [] });
      })
      .catch(() => {}); // the last counts stay
  };

  return {
    carpetas: null,

    pedir: () => {
      // The first ask sets the time: a run of live events never puts it off.
      timer ??= setTimeout(() => {
        timer = null;
        pedir();
      }, JUNTAR_MS);
    },

    /**
     * Changes the counts at once, before the server answers `accion` ({leido} | {carpeta} | {borrar}) on `filas`, and
     * returns `terminar(ok)`: refused, it goes back; either way the server's count is asked again. While an action
     * runs no answer is taken: it may carry the count from before it.
     */
    anticipar: (filas, accion) => {
      const cambios = cambiosDe(filas, accion);
      const sumar = (signo) =>
        set(({ carpetas }) => ({
          carpetas:
            carpetas?.map((c) => {
              if (c.papelera) return c; // the Trash shows no count
              const n = cambios.filter((x) => x.buzon_id === c.buzon_id && x.carpeta === c.nombre).reduce((t, x) => t + x.n, 0);
              return n ? { ...c, no_leidos: c.no_leidos + signo * n } : c;
            }) ?? null,
        }));
      enCurso += 1;
      aceptado = turno; // an answer on its way was read before this action
      sumar(1);
      return (ok) => {
        enCurso -= 1;
        if (!enUso) return;
        if (!ok) sumar(-1);
        pedir();
      };
    },

    // Nobody uses it (e.g. logged out): the next user must not see these counts.
    usar: () => {
      enUso += 1;
      return () => {
        enUso -= 1;
        if (enUso) return;
        clearTimeout(timer);
        timer = null;
        aceptado = turno;
        set({ carpetas: null });
      };
    },
  };
});
