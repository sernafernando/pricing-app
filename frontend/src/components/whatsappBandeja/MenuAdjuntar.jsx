import { useEffect, useRef, useState } from 'react';
import { FileText, Paperclip, User } from 'lucide-react';
import styles from './WhatsappBandeja.module.css';

/**
 * The clip and its menu: a file, or a contact of the line's phone. The first item takes the focus and the arrows, Home
 * and End move it; Escape goes back to the clip, Tab or a click outside closes it.
 */
export default function MenuAdjuntar({ disabled, onArchivo, onContacto }) {
  const [abierto, setAbierto] = useState(false);
  const caja = useRef(null);
  const boton = useRef(null);

  useEffect(() => {
    if (!abierto) return undefined;
    caja.current?.querySelector('[role="menuitem"]')?.focus();
    const afuera = (e) => !caja.current?.contains(e.target) && setAbierto(false);
    document.addEventListener('mousedown', afuera);
    return () => document.removeEventListener('mousedown', afuera);
  }, [abierto]);

  const teclas = (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      setAbierto(false);
      boton.current?.focus();
      return;
    }
    if (e.key === 'Tab') {
      setAbierto(false);
      return;
    }
    const items = [...caja.current.querySelectorAll('[role="menuitem"]')];
    const actual = items.indexOf(document.activeElement);
    const destino = {
      ArrowDown: (actual + 1) % items.length,
      ArrowUp: (actual - 1 + items.length) % items.length,
      Home: 0,
      End: items.length - 1,
    }[e.key];
    if (destino === undefined) return;
    e.preventDefault();
    items[destino].focus();
  };
  const elegir = (accion) => () => {
    setAbierto(false);
    boton.current?.focus(); // where the focus returns when the file or contact picker closes
    accion();
  };

  return (
    <div className={styles.menuAdjuntar} ref={caja}>
      <button
        ref={boton}
        type="button"
        className={styles.adjuntar}
        aria-label="Adjuntar"
        title="Adjuntar"
        aria-haspopup="menu"
        aria-expanded={abierto}
        disabled={disabled}
        onClick={() => setAbierto((a) => !a)}
      >
        <Paperclip size={18} aria-hidden="true" />
      </button>
      {abierto && (
        <div className={styles.menuAdjuntarLista} role="menu" aria-label="Adjuntar" onKeyDown={teclas}>
          <button type="button" role="menuitem" onClick={elegir(onArchivo)}>
            <FileText size={18} aria-hidden="true" /> Foto o documento
          </button>
          <button type="button" role="menuitem" onClick={elegir(onContacto)}>
            <User size={18} aria-hidden="true" /> Contacto
          </button>
        </div>
      )}
    </div>
  );
}
