import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle } from 'lucide-react';
import styles from './PreguntaFueraDeZona.module.css';

// "ELITE no hace Cañuelas": assign it all the same, or not. Over any window. No button has the focus when it opens: a
// barcode reader ends with Enter, and would answer by itself.
export default function PreguntaFueraDeZona({ logistica, zona, envio, cancelar, onResponder }) {
  const caja = useRef(null);
  useEffect(() => {
    caja.current?.focus();
  }, []);

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      onResponder(false);
    }
    if (e.key !== 'Tab') return;
    const botones = [...caja.current.querySelectorAll('button')];
    const actual = botones.indexOf(document.activeElement);
    e.preventDefault();
    const paso = e.shiftKey ? -1 : 1;
    const siguiente = actual === -1 ? (e.shiftKey ? botones.length - 1 : 0) : actual + paso;
    botones[(siguiente + botones.length) % botones.length].focus();
  };

  return createPortal(
    <div className={styles.fondo}>
      <div
        ref={caja}
        className={styles.caja}
        role="alertdialog"
        aria-modal="true"
        aria-label={`${logistica} no hace ${zona}`}
        tabIndex={-1}
        onKeyDown={onKeyDown}
      >
        <h3 className={styles.titulo}>
          <AlertTriangle size={20} aria-hidden="true" className={styles.icono} />
          {logistica} no hace {zona}
        </h3>
        <p className={styles.texto}>
          {envio ? `Envío ${envio}. ` : ''}¿Se la asignás igual?
        </p>
        <div className={styles.acciones}>
          <button type="button" className="btn-tesla ghost" onClick={() => onResponder(false)}>
            {cancelar}
          </button>
          <button type="button" className="btn-tesla outline-subtle-primary" onClick={() => onResponder(true)}>
            Asignar igual
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
