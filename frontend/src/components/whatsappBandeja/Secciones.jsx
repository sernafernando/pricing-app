import { useEffect, useId, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Columns3, RotateCcw } from 'lucide-react';
import { NOMBRES, mover } from './secciones';
import styles from './WhatsappBandeja.module.css';

/** "Secciones": moves each section of the inbox one place left or right, and Restablecer returns to the defaults. */
export function SeccionesMenu({ secciones, onCambiar, onRestablecer }) {
  const [abierto, setAbierto] = useState(false);
  const raiz = useRef(null);
  const menuId = useId();

  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (e) => raiz.current && !raiz.current.contains(e.target) && setAbierto(false);
    const escape = (e) => e.key === 'Escape' && setAbierto(false);
    document.addEventListener('mousedown', fuera);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('mousedown', fuera);
      document.removeEventListener('keydown', escape);
    };
  }, [abierto]);

  const ultimo = secciones.orden.length - 1;
  return (
    <div className={styles.secciones} ref={raiz}>
      <button
        type="button"
        className={styles.seccionesBoton}
        aria-expanded={abierto}
        aria-controls={menuId}
        onClick={() => setAbierto((a) => !a)}
        aria-label="Secciones"
        title="Secciones: ordenar y restablecer"
      >
        <Columns3 size={16} aria-hidden="true" />
      </button>
      {abierto && (
        <div className={styles.seccionesMenu} id={menuId} role="group" aria-label="Orden de las secciones">
          <ol className={styles.seccionesLista}>
            {secciones.orden.map((clave, i) => (
              <li key={clave} className={styles.seccionesFila}>
                <span>{NOMBRES[clave]}</span>
                <span className={styles.seccionesAcciones}>
                  <button
                    type="button"
                    aria-label={`Mover ${NOMBRES[clave]} a la izquierda`}
                    disabled={i === 0}
                    onClick={() => onCambiar((s) => mover(s, clave, -1))}
                  >
                    <ArrowLeft size={14} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label={`Mover ${NOMBRES[clave]} a la derecha`}
                    disabled={i === ultimo}
                    onClick={() => onCambiar((s) => mover(s, clave, 1))}
                  >
                    <ArrowRight size={14} aria-hidden="true" />
                  </button>
                </span>
              </li>
            ))}
          </ol>
          <button type="button" className={styles.seccionesRestablecer} onClick={onRestablecer}>
            <RotateCcw size={14} aria-hidden="true" />
            Restablecer
          </button>
        </div>
      )}
    </div>
  );
}
