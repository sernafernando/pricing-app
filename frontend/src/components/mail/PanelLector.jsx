import { useEffect, useLayoutEffect, useRef, useSyncExternalStore } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import styles from './PanelLector.module.css';

const ANGOSTO = '(max-width: 1100px)'; // the same width as in the CSS of the Mail page
const suscribir = (avisar) => {
  const mql = window.matchMedia(ANGOSTO);
  mql.addEventListener('change', avisar);
  return () => mql.removeEventListener('change', avisar);
};

const escribiendo = () => Boolean(document.activeElement?.closest('input:not([type="checkbox"]), textarea, select, [contenteditable="true"]'));

/**
 * The reader's pane of the Mail page. Wide, it sits next to the list. On a phone or a narrow window there is no room
 * for both: it shows only while something is `abierto`, over the list, which stays mounted underneath with its scroll
 * and selection. Opening there adds one entry to the browser's history, so back closes the mail instead of leaving Mail;
 * `onVolver` is what closes it. The top bar stays usable over an open mail, so a change of `filtros` there closes it too:
 * otherwise the result would be hidden behind it.
 */
export default function PanelLector({ abierto, filtros, onVolver, children }) {
  const angosto = useSyncExternalStore(suscribir, () => window.matchMedia(ANGOSTO).matches);
  const navigate = useNavigate();
  const location = useLocation();
  const enHistorial = Boolean(location.state?.lector);
  const antes = useRef({ abierto: false, enHistorial: false });
  const saliendo = useRef(false); // its entry is being taken away, which takes a moment
  const volver = useRef(null);
  const origen = useRef(null); // the row that opened it, to give the focus back

  // Not a layout effect: on a reload the router is not listening yet at that point, and would miss the change.
  useEffect(() => {
    const previo = antes.current;
    antes.current = { abierto, enHistorial };
    const agregar = () => navigate(location, { state: { ...location.state, lector: true } });
    if (!enHistorial && saliendo.current) {
      saliendo.current = false; // our own way back, not the user's
      if (abierto && angosto) agregar(); // another mail was opened meanwhile
    } else if (abierto && !enHistorial) {
      if (previo.abierto && previo.enHistorial) onVolver(); // the browser's back
      else if (angosto) agregar();
    } else if (!abierto && enHistorial && !saliendo.current) {
      saliendo.current = true; // closed from the page, or reloaded: its entry goes too
      navigate(-1);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only these three changes move the history
  }, [abierto, enHistorial, angosto]);

  const cubre = abierto && angosto;
  const vistos = useRef(filtros);
  useEffect(() => {
    if (vistos.current === filtros) return;
    vistos.current = filtros;
    if (cubre) onVolver();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a change of the filters closes it
  }, [filtros]);

  // The focus follows the mail, but never leaves a field the user is typing in (the search, a reply when the window
  // narrows): on a phone that also closes the keyboard.
  useLayoutEffect(() => {
    if (!cubre) return undefined;
    origen.current = document.activeElement;
    if (!escribiendo()) volver.current?.focus({ preventScroll: true });
    return () => {
      if (!escribiendo() && origen.current?.isConnected) origen.current.focus({ preventScroll: true });
    };
  }, [cubre]);

  return (
    <section className={styles.panel} aria-label="Lector" data-lector-abierto={abierto || undefined}>
      {cubre && (
        <button ref={volver} type="button" className={styles.volver} onClick={onVolver}>
          <ArrowLeft size={16} aria-hidden="true" /> Volver a la lista
        </button>
      )}
      <div className={styles.contenido}>{children}</div>
    </section>
  );
}
