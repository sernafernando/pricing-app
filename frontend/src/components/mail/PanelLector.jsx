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

/**
 * The reader's pane of the Mail page. Wide, it sits next to the list. On a phone or a narrow window there is no room
 * for both: it shows only while something is `abierto`, over the list, which stays mounted underneath with its scroll
 * and selection. Opening there adds one entry to the browser's history, so back closes the mail instead of leaving Mail;
 * `onVolver` is what closes it.
 */
export default function PanelLector({ abierto, onVolver, children }) {
  const angosto = useSyncExternalStore(suscribir, () => window.matchMedia(ANGOSTO).matches);
  const navigate = useNavigate();
  const location = useLocation();
  const enHistorial = Boolean(location.state?.lector);
  const antes = useRef({ abierto: false, enHistorial: false });
  const volver = useRef(null);
  const origen = useRef(null); // the row that opened it, to give the focus back

  // Not a layout effect: on a reload the router is not listening yet at that point, and would miss the change.
  useEffect(() => {
    const previo = antes.current;
    antes.current = { abierto, enHistorial };
    if (abierto && !enHistorial) {
      if (previo.abierto && previo.enHistorial) onVolver(); // the browser's back
      else if (angosto) navigate(location, { state: { ...location.state, lector: true } });
    } else if (!abierto && enHistorial) {
      if (previo.abierto) navigate(-1); // closed from the page: its entry goes too
      else navigate(location, { replace: true, state: null }); // a reload or "forward" onto an entry with nothing open
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only these three changes move the history
  }, [abierto, enHistorial, angosto]);

  const cubre = abierto && angosto;
  useLayoutEffect(() => {
    if (!cubre) return undefined;
    origen.current = document.activeElement;
    volver.current?.focus({ preventScroll: true });
    return () => {
      if (origen.current?.isConnected) origen.current.focus({ preventScroll: true });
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
