import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import styles from './AvisoFueraDeZona.module.css';

// "12 envíos de zonas que ELITE no hace", with which ones they are: none is left out in silence (owner, 28/12).
// `envios`: [{ shipping_id, zona, detalle? }]; `children` says what happens to them, and `onAsignarIgual` gives them to
// that logistics all the same. `traer`: scroll to it, when what was pressed is far from it.
export default function AvisoFueraDeZona({ logistica, envios, children, onAsignarIgual, asignando = false, traer = false, onClose }) {
  const aviso = useRef(null);
  useEffect(() => {
    if (traer) aviso.current?.scrollIntoView?.({ block: 'start' });
  }, [traer, envios]);
  const [abierto, setAbierto] = useState(false);
  if (envios.length === 0) return null;
  return (
    <section ref={aviso} className={styles.aviso} aria-label={`Zonas que ${logistica} no hace`}>
      <div className={styles.linea}>
        <AlertTriangle size={16} aria-hidden="true" className={styles.icono} />
        <p className={styles.texto} role="status">
          <strong>
            {envios.length} {envios.length === 1 ? 'envío' : 'envíos'} de zonas que {logistica} no hace.
          </strong>{' '}
          {children}
        </p>
        <button type="button" className={styles.ver} onClick={() => setAbierto((prev) => !prev)} aria-expanded={abierto}>
          {abierto ? 'Ocultar' : 'Ver cuáles'}
        </button>
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={onAsignarIgual} disabled={asignando}>
          Asignar igual
        </button>
        {onClose && (
          <button type="button" className={styles.cerrar} onClick={onClose} aria-label="Cerrar aviso">
            <X size={16} aria-hidden="true" />
          </button>
        )}
      </div>
      {abierto && (
        <ul className={styles.lista}>
          {envios.map((e) => (
            <li key={e.shipping_id}>
              <span className={styles.numero}>{e.shipping_id}</span>
              <span>{e.zona}</span>
              {e.detalle && <span className={styles.detalle}>{e.detalle}</span>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
