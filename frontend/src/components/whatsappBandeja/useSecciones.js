import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { SECCIONES_PREDETERMINADAS, aColumnas, desdeColumnas } from './secciones';

export const URL_LAYOUT = '/ml-publications/layouts/whatsapp';
export const CLAVE_LOCAL = 'whatsapp.secciones';
export const CLAVE_PENDIENTE = 'whatsapp.secciones.pendiente';
const ESPERA_GUARDADO = 500;
const CONSULTA_ESCRITORIO = '(min-width: 1181px)';

/** The column layout kept in the browser, or null (nothing kept, or unreadable). */
function leerColumnasLocales() {
  try {
    const crudo = localStorage.getItem(CLAVE_LOCAL);
    return crudo ? JSON.parse(crudo) : null;
  } catch {
    return null;
  }
}

function leerLocal() {
  const columnas = leerColumnasLocales();
  return columnas ? desdeColumnas(columnas) : null;
}

/** Whether the page is on a desktop screen, where the three sections sit side by side (wider than 1180 px). */
export function useEscritorio() {
  const [es, setEs] = useState(() => window.matchMedia?.(CONSULTA_ESCRITORIO)?.matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.(CONSULTA_ESCRITORIO);
    if (!mq?.addEventListener) return undefined;
    const alCambiar = (e) => setEs(e.matches);
    mq.addEventListener('change', alCambiar);
    return () => mq.removeEventListener('change', alCambiar);
  }, []);
  return es;
}

/**
 * The user's inbox sections on a desktop screen: the browser's copy first, then the one saved for the user on the
 * server, which wins unless the browser holds a change that never reached the server (then that change is sent again
 * and kept). Every change is kept in the browser at once and saved on the server half a second after the last one, or
 * at once when the page closes; `restablecer` returns to the defaults. Nothing is read or saved when `activo` is false.
 */
export function useSecciones(activo) {
  const [secciones, setSecciones] = useState(() => leerLocal() ?? SECCIONES_PREDETERMINADAS);
  const actuales = useRef(secciones);
  const pendiente = useRef(null); // { timer, columns } of the change waiting to be sent
  const tocado = useRef(false); // the user changed something before the server answered: his change wins

  const poner = useCallback((s) => {
    actuales.current = s;
    setSecciones(s);
  }, []);

  /** Send `columns` (null = defaults); the "not sent yet" mark is cleared only once the server took it. */
  const subir = useCallback((columns) => {
    api
      .put(URL_LAYOUT, { columns, preset_activo_id: null })
      .then(() => !pendiente.current && localStorage.removeItem(CLAVE_PENDIENTE)) // a newer change keeps the mark
      .catch(() => {}); // the browser keeps it and the mark, so the next visit sends it again
  }, []);

  const programar = useCallback(
    (columns) => {
      localStorage.setItem(CLAVE_PENDIENTE, '1');
      clearTimeout(pendiente.current?.timer);
      const timer = setTimeout(() => {
        pendiente.current = null;
        subir(columns);
      }, ESPERA_GUARDADO);
      pendiente.current = { timer, columns };
    },
    [subir],
  );

  useEffect(() => {
    if (!activo) return undefined;
    if (localStorage.getItem(CLAVE_PENDIENTE)) {
      subir(leerColumnasLocales()); // a change that never reached the server: it wins
      return undefined;
    }
    let vigente = true;
    api
      .get(URL_LAYOUT)
      .then(({ data }) => {
        if (!vigente || tocado.current || !data?.columns) return;
        poner(desdeColumnas(data.columns));
        localStorage.setItem(CLAVE_LOCAL, JSON.stringify(data.columns));
      })
      .catch(() => {}); // the browser's copy (or the defaults) stays
    return () => {
      vigente = false;
    };
  }, [activo, poner, subir]);

  // Leaving the page sends the change still waiting, instead of dropping it.
  useEffect(
    () => () => {
      if (!pendiente.current) return;
      clearTimeout(pendiente.current.timer);
      subir(pendiente.current.columns);
      pendiente.current = null;
    },
    [subir],
  );

  /** Apply `cambio` (a function of the current sections) and keep the result: at once in the browser, half a second
   * after the last change on the server. */
  const cambiar = useCallback(
    (cambio) => {
      const s = cambio(actuales.current);
      if (s === actuales.current) return;
      tocado.current = true;
      poner(s);
      const columns = aColumnas(s);
      localStorage.setItem(CLAVE_LOCAL, JSON.stringify(columns));
      programar(columns);
    },
    [poner, programar],
  );

  const restablecer = useCallback(() => {
    tocado.current = true;
    localStorage.removeItem(CLAVE_LOCAL);
    poner(SECCIONES_PREDETERMINADAS);
    programar(null);
  }, [poner, programar]);

  return { secciones, cambiar, restablecer };
}
