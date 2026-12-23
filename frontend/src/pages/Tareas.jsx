import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { odooTareasAPI } from '../services/odooTareas';
import Tablero from '../components/tareas/Tablero';
import MisTareas from '../components/tareas/MisTareas';
import TareaModal from '../components/tareas/TareaModal';
import ProyectoModal from '../components/tareas/ProyectoModal';
import { motivo } from '../components/tareas/tablero';
import { usePermisos } from '../contexts/PermisosContext';
import styles from '../components/tareas/Tareas.module.css';

/**
 * Tareas (Odoo P7 frontend, study §8.4): the kanban of an Odoo project (columns are its stages) and "Mis tareas"
 * across projects. Everything runs in Odoo with the person's own key through `/odoo/tareas`. The project and the view
 * live in the address (`?proyecto=7`, `?vista=mias`), so a link opens the same board. With `odoo.proyectos` the
 * toolbar also creates and edits projects (who sees them, their stages).
 */
export default function Tareas() {
  const { tienePermiso } = usePermisos();
  const administraProyectos = tienePermiso('odoo.proyectos');
  const [params, setParams] = useSearchParams();
  const vista = params.get('vista') === 'mias' ? 'mias' : 'tablero';
  const [proyectos, setProyectos] = useState(null);
  const [error, setError] = useState(null);
  const [modal, setModal] = useState(null); // {tarea} to edit, or {etapaId} for a new one
  const [modalProyecto, setModalProyecto] = useState(null); // {proyectoId}: null for a new project
  const [recarga, setRecarga] = useState(0);
  const [recargaProyectos, setRecargaProyectos] = useState(0);

  useEffect(() => {
    let activo = true;
    odooTareasAPI
      .proyectos()
      .then((lista) => activo && setProyectos(lista))
      .catch((e) => activo && setError(motivo(e, 'No se pudieron leer los proyectos de Odoo.')));
    return () => {
      activo = false;
    };
  }, [recargaProyectos]);

  const pedido = Number(params.get('proyecto'));
  const proyectoId = Number.isInteger(pedido) && pedido > 0 ? pedido : proyectos?.[0]?.id;
  const tareaPedida = Number(params.get('tarea'));
  const abriendo = Number.isInteger(tareaPedida) && tareaPedida > 0;

  const cambiarParams = useCallback(
    (cambios) =>
      setParams((actuales) => {
        const siguientes = new URLSearchParams(actuales);
        for (const [clave, valor] of Object.entries(cambios)) {
          if (valor == null) siguientes.delete(clave);
          else siguientes.set(clave, String(valor));
        }
        return siguientes;
      }),
    [setParams],
  );

  // `?tarea=` (a link, the bell): open that task over its own project's board, then drop it from the address
  useEffect(() => {
    if (!abriendo) return undefined;
    let activo = true;
    odooTareasAPI
      .tarea(tareaPedida)
      .then((tarea) => {
        if (!activo) return;
        setModal({ tarea });
        cambiarParams({ tarea: null, vista: null, proyecto: tarea.proyecto?.id ?? null });
      })
      .catch((e) => {
        if (!activo) return;
        setError(motivo(e, 'No se pudo abrir la tarea.'));
        cambiarParams({ tarea: null });
      });
    return () => {
      activo = false;
    };
  }, [abriendo, tareaPedida, cambiarParams]);

  const guardada = () => {
    setModal(null);
    setRecarga((n) => n + 1);
  };

  const proyectoGuardado = (proyecto) => {
    const creado = modalProyecto?.proyectoId == null;
    setModalProyecto(null);
    setRecargaProyectos((n) => n + 1);
    setRecarga((n) => n + 1); // the stages may have changed
    if (creado && proyecto?.id != null) cambiarParams({ proyecto: proyecto.id, vista: null });
  };

  const hayProyectos = proyectos?.length > 0;

  return (
    <div className={styles.pagina}>
      <div className={styles.cabecera}>
        <h1 className={styles.titulo}>Tareas</h1>
        <div className={styles.pestanas} role="tablist" aria-label="Vista">
          <button
            type="button"
            role="tab"
            aria-selected={vista === 'tablero'}
            className={styles.pestana}
            onClick={() => cambiarParams({ vista: null })}
          >
            Tablero
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={vista === 'mias'}
            className={styles.pestana}
            onClick={() => cambiarParams({ vista: 'mias' })}
          >
            Mis tareas
          </button>
        </div>
        {vista === 'tablero' && hayProyectos && (
          <>
            <label className={styles.selector}>
              <span aria-hidden="true">Proyecto</span>
              <select
                aria-label="Proyecto"
                className={styles.entrada}
                value={proyectoId != null ? String(proyectoId) : ''}
                onChange={(e) => cambiarParams({ proyecto: e.target.value })}
              >
                {proyectos.map((p) => (
                  <option key={p.id} value={String(p.id)}>
                    {p.mis_abiertas > 0 ? `${p.nombre} (${p.mis_abiertas} mías)` : p.nombre}
                  </option>
                ))}
              </select>
            </label>
            {administraProyectos && proyectoId != null && (
              <button
                type="button"
                className="btn-tesla ghost sm"
                onClick={() => setModalProyecto({ proyectoId })}
              >
                Editar proyecto
              </button>
            )}
            <button
              type="button"
              className={`btn-tesla outline-subtle-primary sm ${styles.empuje}`}
              onClick={() => setModal({ etapaId: null })}
            >
              Nueva tarea
            </button>
          </>
        )}
        {vista === 'tablero' && administraProyectos && proyectos && (
          <button
            type="button"
            className={`btn-tesla outline-subtle-primary sm ${hayProyectos ? '' : styles.empuje}`}
            onClick={() => setModalProyecto({ proyectoId: null })}
          >
            Nuevo proyecto
          </button>
        )}
      </div>

      {error && (
        <div role="alert" className={styles.error}>
          {error}
        </div>
      )}
      {proyectos?.length === 0 && vista === 'tablero' && (
        <p className={styles.vacio}>
          {administraProyectos
            ? 'Todavía no hay proyectos: creá el primero con «Nuevo proyecto».'
            : 'No tenés proyectos: pedile a quien administra proyectos que te sume'}
        </p>
      )}

      {vista === 'tablero' && proyectoId != null && !abriendo && (
        <Tablero
          key={proyectoId}
          proyectoId={proyectoId}
          recarga={recarga}
          onAbrir={(tarea) => setModal({ tarea })}
          onNueva={(etapaId) => setModal({ etapaId })}
        />
      )}
      {vista === 'mias' && <MisTareas recarga={recarga} onAbrir={(tarea) => setModal({ tarea })} />}

      {modal && proyectos && (
        <TareaModal
          tarea={modal.tarea ?? null}
          proyectoId={proyectoId}
          etapaId={modal.etapaId ?? null}
          proyectos={proyectos}
          onGuardada={guardada}
          onCerrar={() => setModal(null)}
        />
      )}
      {modalProyecto && (
        <ProyectoModal
          proyectoId={modalProyecto.proyectoId}
          onGuardado={proyectoGuardado}
          onCerrar={() => setModalProyecto(null)}
        />
      )}
    </div>
  );
}
