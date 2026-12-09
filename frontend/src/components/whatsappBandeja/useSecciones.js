import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { SECCIONES_PREDETERMINADAS, aColumnas, desdeColumnas } from './secciones';

export const URL_LAYOUT = '/ml-publications/layouts/whatsapp';
export const CLAVE_LOCAL = 'whatsapp.secciones';
const ESPERA_GUARDADO = 500;
const CONSULTA_ESCRITORIO = '(min-width: 1181px)';

function leerLocal() {
  try {
    const crudo = localStorage.getItem(CLAVE_LOCAL);
    return crudo ? desdeColumnas(JSON.parse(crudo)) : null;
  } catch {
    return null;
  }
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
 * server, which wins. Every change is kept in the browser at once and saved on the server half a second after the
 * last one; `restablecer` returns to the defaults and clears both. Nothing is read or saved when `activo` is false.
 */
export function useSecciones(activo) {
  const [secciones, setSecciones] = useState(() => leerLocal() ?? SECCIONES_PREDETERMINADAS);
  const actuales = useRef(secciones);
  const pendiente = useRef(null);
  const tocado = useRef(false); // the user changed something before the server answered: his change wins

  const poner = useCallback((s) => {
    actuales.current = s;
    setSecciones(s);
  }, []);

  useEffect(() => {
    if (!activo) return undefined;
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
  }, [activo, poner]);

  useEffect(() => () => clearTimeout(pendiente.current), []);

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
      clearTimeout(pendiente.current);
      pendiente.current = setTimeout(() => {
        api.put(URL_LAYOUT, { columns, preset_activo_id: null }).catch(() => {}); // the browser keeps it meanwhile
      }, ESPERA_GUARDADO);
    },
    [poner],
  );

  const restablecer = useCallback(() => {
    tocado.current = true;
    clearTimeout(pendiente.current);
    localStorage.removeItem(CLAVE_LOCAL);
    poner(SECCIONES_PREDETERMINADAS);
    api.put(URL_LAYOUT, { columns: null, preset_activo_id: null }).catch(() => {});
  }, [poner]);

  return { secciones, cambiar, restablecer };
}
