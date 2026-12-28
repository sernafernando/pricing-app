import { useEffect, useState } from 'react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import styles from './HistorialZonas.module.css';

const FECHA = { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' };

/** Who turned what on or off, newest first (the last 50 changes). */
export default function HistorialZonas({ onClose }) {
  const [cambios, setCambios] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let vigente = true;
    api
      .get('/logisticas-zonas/historial')
      .then(({ data }) => vigente && setCambios(data))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
    };
  }, []);

  return (
    <ModalTesla isOpen onClose={onClose} title="Historial de zonas" subtitle="Los últimos 50 cambios">
      {error && <p role="alert" className={styles.error}>No se pudo cargar el historial</p>}
      {!error && !cambios && <p>Cargando...</p>}
      {cambios?.length === 0 && <p>Todavía nadie cambió ninguna zona.</p>}
      {cambios?.length > 0 && (
        <ul className={styles.lista}>
          {cambios.map((c) => (
            <li key={c.id} className={styles.cambio}>
              <span>
                <strong>{c.logistica}</strong>{' '}
                <span className={c.hace ? styles.prendida : styles.apagada}>{c.hace ? 'ahora hace' : 'ya no hace'}</span>{' '}
                {c.descripcion}
              </span>
              <span className={styles.quien}>
                {c.usuario || 'Usuario borrado'} · {new Date(c.fecha).toLocaleString('es-AR', FECHA)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </ModalTesla>
  );
}
