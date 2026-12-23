import { useCallback, useEffect, useState } from 'react';
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  TouchSensor,
  closestCorners,
  useDroppable,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import { SortableContext, sortableKeyboardCoordinates, verticalListSortingStrategy } from '@dnd-kit/sortable';
import useIsPhone from '../../hooks/useIsPhone';
import { odooTareasAPI } from '../../services/odooTareas';
import TareaTarjeta from './TareaTarjeta';
import { aplicarMovimiento, destinoDeArrastre, enColumna, idColumna, idTarjeta, motivo } from './tablero';
import styles from './Tareas.module.css';

/** One column (Odoo stage) and the drop target for its cards. A folded column loads its cards only when asked. */
function Columna({ etapa, tareas, cargada, onVer, onAbrir, onNueva }) {
  const { setNodeRef, isOver } = useDroppable({ id: idColumna(etapa.id) });
  return (
    <section className={cargada ? styles.columna : `${styles.columna} ${styles.columnaPlegada}`} aria-label={etapa.nombre}>
      <header className={styles.columnaCabecera}>
        <span>{etapa.nombre}</span>
        {cargada && <span className={styles.cuenta}>{tareas.length}</span>}
        <button
          type="button"
          className={`btn-tesla ghost sm icon-only ${styles.empuje}`}
          aria-label={`Nueva tarea en ${etapa.nombre}`}
          onClick={() => onNueva(etapa.id)}
        >
          +
        </button>
      </header>
      {cargada ? (
        <SortableContext items={tareas.map((t) => idTarjeta(t.id))} strategy={verticalListSortingStrategy}>
          <div ref={setNodeRef} className={isOver ? `${styles.columnaTarjetas} ${styles.columnaSobre}` : styles.columnaTarjetas}>
            {tareas.map((t) => (
              <TareaTarjeta key={t.id} tarea={t} onAbrir={onAbrir} />
            ))}
          </div>
        </SortableContext>
      ) : (
        <button type="button" className="btn-tesla ghost sm" onClick={onVer}>
          Ver tareas
        </button>
      )}
    </section>
  );
}

/**
 * A project's board (study §8.4): columns in Odoo's order, cards by `orden`. A drag moves the card at once, saves its
 * column and the card it follows, then reloads the board (the server may renumber its neighbours); a refused move
 * puts the card back and says why.
 */
export default function Tablero({ proyectoId, recarga, onAbrir, onNueva }) {
  const [datos, setDatos] = useState(null);
  const [plegadas, setPlegadas] = useState(false);
  const [error, setError] = useState(null);
  const isPhone = useIsPhone();
  const arrastre = useSensor(PointerSensor, { activationConstraint: { distance: 5 } }); // a click still opens the card
  // On a phone a card is picked up by holding it: a finger that moves at once is scrolling, not moving a task
  const mantener = useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 8 } });
  const sensors = useSensors(
    isPhone ? mantener : arrastre,
    // Space picks a card up; Enter stays the button's own key, so it opens the card
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
      keyboardCodes: { start: ['Space'], cancel: ['Escape'], end: ['Space', 'Enter'] },
    }),
  );

  const cargar = useCallback(async () => {
    try {
      setDatos(await odooTareasAPI.tablero(proyectoId, { plegadas }));
      setError(null);
    } catch (e) {
      setError(motivo(e, 'No se pudo leer el tablero de Odoo.'));
    }
  }, [proyectoId, plegadas]);

  useEffect(() => {
    cargar();
  }, [cargar, recarga]);

  const onDragEnd = async ({ active, over }) => {
    if (!datos) return;
    const destino = destinoDeArrastre(datos.tareas, active?.id, over?.id ?? null);
    if (!destino) return;
    const previas = datos.tareas;
    setDatos((d) => ({ ...d, tareas: aplicarMovimiento(d.tareas, destino) }));
    try {
      await odooTareasAPI.mover(destino.tareaId, destino);
    } catch (e) {
      setDatos((d) => ({ ...d, tareas: previas }));
      setError(motivo(e, 'No se pudo mover la tarea.'));
      return;
    }
    await cargar();
  };

  return (
    <>
      {error && (
        <div role="alert" className={styles.error}>
          {error}
        </div>
      )}
      {datos && (
        <DndContext sensors={sensors} collisionDetection={closestCorners} onDragEnd={onDragEnd}>
          <div className={styles.tablero}>
            {datos.etapas.map((etapa) => (
              <Columna
                key={etapa.id}
                etapa={etapa}
                tareas={enColumna(datos.tareas, etapa.id)}
                cargada={!etapa.plegada || plegadas}
                onVer={() => setPlegadas(true)}
                onAbrir={onAbrir}
                onNueva={onNueva}
              />
            ))}
          </div>
        </DndContext>
      )}
      {datos && datos.etapas.length === 0 && <p className={styles.vacio}>Este proyecto no tiene columnas en Odoo.</p>}
    </>
  );
}
