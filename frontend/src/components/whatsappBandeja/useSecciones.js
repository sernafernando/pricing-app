import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { SECCIONES_PREDETERMINADAS, aColumnas, desdeColumnas } from './secciones';

export const URL_LAYOUT = '/ml-publications/layouts/whatsapp';
// Per user, so a shared computer never shows or uploads another user's sections.
// Without a user there is no browser copy (null key).
export const claveLocal = (usuarioId) => (usuarioId == null ? null : `whatsapp.secciones.${usuarioId}`);
export const clavePendiente = (usuarioId) => (usuarioId == null ? null : `whatsapp.secciones.pendiente.${usuarioId}`);
const ESPERA_GUARDADO = 500;
const CONSULTA_ESCRITORIO = '(min-width: 1181px)';

/** The column layout this user kept in the browser, or null (no user, nothing kept, or unreadable). */
function leerColumnasLocales(usuarioId) {
  if (usuarioId == null) return null;
  try {
    const crudo = localStorage.getItem(claveLocal(usuarioId));
    return crudo ? JSON.parse(crudo) : null;
  } catch {
    return null;
  }
}

function leerLocal(usuarioId) {
  const columnas = leerColumnasLocales(usuarioId);
  return columnas ? desdeColumnas(columnas) : null;
}

/** Keep (`valor`) or drop (null) a browser entry; nothing without a user (`clave` null). */
function guardarLocal(clave, valor) {
  if (clave === null) return;
  if (valor === null) localStorage.removeItem(clave);
  else localStorage.setItem(clave, valor);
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
export function useSecciones(activo, usuarioId) {
  const [secciones, setSecciones] = useState(() => leerLocal(usuarioId) ?? SECCIONES_PREDETERMINADAS);
  const actuales = useRef(secciones);
  const pendiente = useRef(null); // { timer, columns } of the change waiting to be sent
  const tocado = useRef(false); // the user changed something before the server answered: his change wins

  const poner = useCallback((s) => {
    actuales.current = s;
    setSecciones(s);
  }, []);

  /** Send `columns` (null = defaults); the "not sent yet" mark is cleared only once the server took it. */
  const subir = useCallback(
    (columns) => {
      api
        .put(URL_LAYOUT, { columns, preset_activo_id: null })
        .then(() => !pendiente.current && guardarLocal(clavePendiente(usuarioId), null)) // a newer change keeps the mark
        .catch(() => {}); // the browser keeps it and the mark, so the next visit sends it again
    },
    [usuarioId],
  );

  const programar = useCallback(
    (columns) => {
      guardarLocal(clavePendiente(usuarioId), '1');
      clearTimeout(pendiente.current?.timer);
      const timer = setTimeout(() => {
        pendiente.current = null;
        subir(columns);
      }, ESPERA_GUARDADO);
      pendiente.current = { timer, columns };
    },
    [subir, usuarioId],
  );

  useEffect(() => {
    if (!activo) return undefined;
    let vigente = true;
    const traerDelServidor = () =>
      api
        .get(URL_LAYOUT)
        .then(({ data }) => {
          if (!vigente || tocado.current || !data?.columns) return;
          poner(desdeColumnas(data.columns));
          guardarLocal(claveLocal(usuarioId), JSON.stringify(data.columns));
        })
        .catch(() => {}); // the browser's copy (or the defaults) stays

    if (usuarioId != null && localStorage.getItem(clavePendiente(usuarioId))) {
      // This user's change that never reached the server wins, unless the server refuses it (422): then it is
      // dropped and the server copy is used, instead of being sent again on every visit.
      const columns = leerColumnasLocales(usuarioId);
      api
        .put(URL_LAYOUT, { columns, preset_activo_id: null })
        .then(() => !pendiente.current && guardarLocal(clavePendiente(usuarioId), null))
        .catch((e) => {
          if (e?.response?.status !== 422) return; // offline or failing: kept for the next visit
          guardarLocal(clavePendiente(usuarioId), null);
          guardarLocal(claveLocal(usuarioId), null);
          traerDelServidor();
        });
    } else {
      traerDelServidor();
    }
    return () => {
      vigente = false;
    };
  }, [activo, usuarioId, poner]);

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
      guardarLocal(claveLocal(usuarioId), JSON.stringify(columns));
      programar(columns);
    },
    [poner, programar, usuarioId],
  );

  const restablecer = useCallback(() => {
    tocado.current = true;
    guardarLocal(claveLocal(usuarioId), null);
    poner(SECCIONES_PREDETERMINADAS);
    programar(null);
  }, [poner, programar, usuarioId]);

  return { secciones, cambiar, restablecer };
}

/** The width of the element in `ref`, followed as the window or the layout changes; Infinity while unknown (not
 * mounted, not laid out, or `activo` false). */
export function useAncho(ref, activo) {
  const [ancho, setAncho] = useState(Infinity);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!activo || !el) return undefined;
    const medir = () => setAncho(el.clientWidth || Infinity);
    medir();
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', medir);
      return () => window.removeEventListener('resize', medir);
    }
    const observador = new ResizeObserver(medir);
    observador.observe(el);
    return () => observador.disconnect();
  }, [ref, activo]);
  return ancho;
}
