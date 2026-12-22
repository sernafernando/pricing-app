import { useEffect, useId, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Columns3, RotateCcw } from 'lucide-react';
import { LIMITES, NOMBRES, anchoDe, maximo, mover, redimensionar } from './secciones';
import styles from './WhatsappBandeja.module.css';

const PASO_TECLADO = 20;

/** "Secciones": moves each section of the inbox one place left or right, and Restablecer returns to the defaults.
 * `visibles` are the sections it offers (the folders only when they can be read). */
export function SeccionesMenu({ secciones, visibles = secciones.orden, onCambiar, onRestablecer }) {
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

  const ultimo = visibles.length - 1;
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
            {visibles.map((clave, i) => (
              <li key={clave} className={styles.seccionesFila}>
                <span>{NOMBRES[clave]}</span>
                <span className={styles.seccionesAcciones}>
                  <button
                    type="button"
                    aria-label={`Mover ${NOMBRES[clave]} a la izquierda`}
                    disabled={i === 0}
                    onClick={() => onCambiar((s) => mover(s, clave, -1, visibles))}
                  >
                    <ArrowLeft size={14} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label={`Mover ${NOMBRES[clave]} a la derecha`}
                    disabled={i === ultimo}
                    onClick={() => onCambiar((s) => mover(s, clave, 1, visibles))}
                  >
                    <ArrowRight size={14} aria-hidden="true" />
                  </button>
                </span>
              </li>
            ))}
          </ol>
          <p className={styles.seccionesAyuda}>Arrastrá el borde de Chats o de Cliente para cambiar su ancho.</p>
          <button type="button" className={styles.seccionesRestablecer} onClick={onRestablecer}>
            <RotateCcw size={14} aria-hidden="true" />
            Restablecer
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * The drag handles of the list and the panel, each on its edge facing the conversation (the conversation takes the
 * rest). Mouse or touch drag, or the arrow keys once focused; `contenedor` gives the page width for the limits.
 */
export function SeccionesSeparadores({ secciones, onCambiar, contenedor }) {
  const { orden, anchos } = secciones; // `orden` holds only the sections shown
  const ancho0 = (k) => anchoDe(secciones, k);
  const centro = orden.indexOf('conversacion');
  const total = () => contenedor.current?.clientWidth || Infinity;
  const soltarArrastre = useRef(null); // ends the drag in progress, if any

  // Leaving the page in the middle of a drag releases it.
  useEffect(() => () => soltarArrastre.current?.(), []);

  return orden.map((clave, i) => {
    if (!LIMITES[clave]) return null; // the conversation takes the rest; the folders have a fixed width
    const izquierda = i < centro; // left of the conversation: its right edge moves; otherwise its left edge
    const borde = izquierda
      ? orden.slice(0, i + 1).reduce((s, k) => s + ancho0(k), 0)
      : orden.slice(i).reduce((s, k) => s + ancho0(k), 0);
    const signo = izquierda ? 1 : -1;
    // Resizing starts from what is painted: the other sections keep the width they show (they may have given way).
    const ancho = (valor) =>
      onCambiar((s) => redimensionar({ ...s, anchos: { ...anchos, [clave]: s.anchos[clave] } }, clave, valor, total(), orden));

    const alArrastrar = (e) => {
      e.preventDefault();
      const inicio = e.clientX;
      const desde = anchos[clave];
      const mover = (ev) => ancho(desde + signo * (ev.clientX - inicio));
      // Released, cancelled (touch or pen taken over by the browser) or left: the handle lets go either way.
      const soltar = () => {
        window.removeEventListener('pointermove', mover);
        window.removeEventListener('pointerup', soltar);
        window.removeEventListener('pointercancel', soltar);
        document.body.classList.remove(styles.arrastrando);
        soltarArrastre.current = null;
      };
      soltarArrastre.current?.();
      soltarArrastre.current = soltar;
      document.body.classList.add(styles.arrastrando);
      window.addEventListener('pointermove', mover);
      window.addEventListener('pointerup', soltar);
      window.addEventListener('pointercancel', soltar);
    };

    const alTeclear = (e) => {
      const paso = { ArrowRight: PASO_TECLADO, ArrowLeft: -PASO_TECLADO }[e.key];
      if (!paso) return;
      e.preventDefault();
      ancho(anchos[clave] + signo * paso);
    };

    return (
      <div
        key={clave}
        role="separator"
        aria-orientation="vertical"
        aria-label={`Ancho de ${NOMBRES[clave]}`}
        aria-valuenow={anchos[clave]}
        aria-valuemin={LIMITES[clave][0]}
        aria-valuemax={maximo(secciones, clave, total(), orden)}
        tabIndex={0}
        className={`${styles.separador} ${izquierda ? '' : styles.separadorDerecho}`}
        style={izquierda ? { left: `${borde}px` } : { right: `${borde}px` }}
        onPointerDown={alArrastrar}
        onKeyDown={alTeclear}
      />
    );
  });
}
