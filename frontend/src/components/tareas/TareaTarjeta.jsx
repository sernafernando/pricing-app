import { useSortable } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { StatusPill } from '../kit';
import { ESTADOS, diaCorto, idTarjeta } from './tablero';
import styles from './Tareas.module.css';

/** One task on the board: draggable (dnd-kit sortable), and opened with a click or Enter. */
export default function TareaTarjeta({ tarea, onAbrir }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: idTarjeta(tarea.id),
  });
  const estado = tarea.estado && tarea.estado !== '01_in_progress' ? ESTADOS[tarea.estado] : null;

  return (
    <button
      type="button"
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={isDragging ? `${styles.tarjeta} ${styles.arrastrando}` : styles.tarjeta}
      aria-label={`Abrir ${tarea.nombre}`}
      onClick={() => onAbrir(tarea)}
      {...attributes}
      {...listeners}
    >
      <span className={styles.tarjetaNombre}>
        {tarea.prioridad === 1 && (
          <span className={styles.estrella} role="img" aria-label="Prioritaria">
            ★
          </span>
        )}
        <span>{tarea.nombre}</span>
      </span>
      <span className={styles.meta}>
        {tarea.vence && (
          <span className={tarea.vencida ? styles.vencida : undefined}>
            {tarea.vencida ? 'Venció' : 'Vence'} {diaCorto(tarea.vence)}
          </span>
        )}
        {tarea.asignados.map((p, i) => (
          <span key={p.usuario_id ?? `odoo-${i}`}>{p.nombre}</span>
        ))}
        {estado && (
          <StatusPill tone={estado.tono} variant="soft">
            {estado.texto}
          </StatusPill>
        )}
        {tarea.etiquetas.map((e) => (
          <span key={e} className={styles.etiqueta}>
            {e}
          </span>
        ))}
      </span>
    </button>
  );
}
