import { useEffect, useState } from 'react';
import { StatusPill } from '../kit';
import { odooTareasAPI } from '../../services/odooTareas';
import { ESTADOS, diaCorto, motivo } from './tablero';
import styles from './Tareas.module.css';

/** "Mis tareas": the person's open tasks across projects, by deadline (as Odoo sends them), overdue ones marked. */
export default function MisTareas({ recarga, onAbrir }) {
  const [tareas, setTareas] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let activo = true;
    odooTareasAPI
      .mias()
      .then((lista) => {
        if (!activo) return;
        setTareas(lista);
        setError(null);
      })
      .catch((e) => activo && setError(motivo(e, 'No se pudieron leer tus tareas de Odoo.')));
    return () => {
      activo = false;
    };
  }, [recarga]);

  if (error) {
    return (
      <div role="alert" className={styles.error}>
        {error}
      </div>
    );
  }
  if (!tareas) return null;
  if (tareas.length === 0) return <p className={styles.vacio}>No tenés tareas abiertas.</p>;

  return (
    <div className={styles.tablaEnvoltura}>
    <table className={styles.tabla}>
      <thead>
        <tr>
          <th>Tarea</th>
          <th className={styles.colSecundaria}>Proyecto</th>
          <th>Vence</th>
          <th>Estado</th>
        </tr>
      </thead>
      <tbody>
        {tareas.map((t) => {
          const estado = ESTADOS[t.estado];
          return (
            <tr key={t.id}>
              <td>
                <button type="button" className={styles.enlace} aria-label={`Abrir ${t.nombre}`} onClick={() => onAbrir(t)}>
                  {t.prioridad === 1 && (
                    <span className={styles.estrella} role="img" aria-label="Prioritaria">
                      ★{' '}
                    </span>
                  )}
                  <span>{t.nombre}</span>
                </button>
              </td>
              <td className={styles.colSecundaria}>{t.proyecto?.nombre ?? '—'}</td>
              <td className={styles.sinCorte}>
                {t.vence ? diaCorto(t.vence) : '—'}{' '}
                {t.vencida && (
                  <StatusPill tone="danger" variant="soft">
                    Vencida
                  </StatusPill>
                )}
              </td>
              <td>{estado ? estado.texto : (t.estado ?? '—')}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
    </div>
  );
}
