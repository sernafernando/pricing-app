import { useEffect, useId, useMemo, useState } from 'react';
import ModalTesla from '../ModalTesla';
import SelectorPersonas from '../SelectorPersonas';
import { odooTareasAPI } from '../../services/odooTareas';
import { useAuthStore } from '../../store/authStore';
import { inputAVence, motivo, venceAInput } from './tablero';
import styles from './Tareas.module.css';

function formularioDe(tarea, proyectoId) {
  return {
    nombre: tarea?.nombre ?? '',
    proyectoId: String(tarea?.proyecto?.id ?? proyectoId ?? ''),
    asignados: new Set((tarea?.asignados ?? []).map((p) => p.usuario_id).filter((id) => id != null)),
    vence: venceAInput(tarea?.vence),
    prioritaria: tarea?.prioridad === 1,
    descripcion: tarea?.descripcion ?? '',
    custId: tarea?.cust_id != null ? String(tarea.cust_id) : '',
    ref: tarea?.ref ?? '',
  };
}

const ordenados = (ids) => [...ids].sort((a, b) => a - b);
const iguales = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

/** The form as API values. */
function valoresDe(form) {
  return {
    proyecto_id: Number(form.proyectoId),
    nombre: form.nombre.trim(),
    asignados: ordenados(form.asignados),
    vence: inputAVence(form.vence),
    prioridad: form.prioritaria ? 1 : 0,
    descripcion: form.descripcion.trim() || null,
    cust_id: form.custId === '' ? null : Number(form.custId),
    ref: form.ref.trim() || null,
  };
}

/** The body to send: everything for a new task (study §8.4 `TareaCrear`), only what changed for an edit. */
function cuerpo(form, inicial, { nueva, etapaId }) {
  const valores = valoresDe(form);
  if (nueva) {
    const nuevo = { proyecto_id: valores.proyecto_id, nombre: valores.nombre, asignados: valores.asignados };
    if (etapaId) nuevo.etapa_id = etapaId;
    for (const campo of ['vence', 'descripcion', 'cust_id', 'ref']) if (valores[campo] != null) nuevo[campo] = valores[campo];
    if (valores.prioridad === 1) nuevo.prioridad = 1;
    return nuevo;
  }
  const antes = valoresDe(inicial);
  return Object.fromEntries(
    Object.entries(valores).filter(([campo, valor]) =>
      campo === 'asignados' ? !iguales(valor, antes.asignados) : valor !== antes[campo],
    ),
  );
}

/**
 * Create or edit a task (study §8.4). Assignees are the Pricing users with an Odoo twin (`/odoo/calendario/personas`); an
 * assignee Odoo has without a Pricing user is shown, and is replaced only if the assignees are changed here.
 */
/** The people list leaves the signed-in user out (it is the calendar's invitees list); a task can be one's own. */
const asignables = (personas, yo) =>
  yo?.id == null || personas.some((p) => p.usuario_id === yo.id)
    ? personas
    : [{ usuario_id: yo.id, nombre: yo.nombre }, ...personas];

export default function TareaModal({ tarea, proyectoId, etapaId, proyectos, onGuardada, onCerrar }) {
  const nueva = !tarea;
  const inicial = useMemo(() => formularioDe(tarea, proyectoId), [tarea, proyectoId]);
  const [form, setForm] = useState(inicial);
  const [personas, setPersonas] = useState([]);
  const yo = useAuthStore((estado) => estado.user);
  const [error, setError] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const id = useId();
  const campo = (nombre) => `${id}-${nombre}`;
  const sinUsuario = (tarea?.asignados ?? []).filter((p) => p.usuario_id == null);

  useEffect(() => {
    let activo = true;
    odooTareasAPI
      .personas()
      .then((lista) => activo && setPersonas(lista))
      .catch((e) => activo && setError(motivo(e, 'No se pudo leer la lista de personas.')));
    return () => {
      activo = false;
    };
  }, []);

  const cambiar = (clave, valor) => setForm((f) => ({ ...f, [clave]: valor }));

  const guardar = async (e) => {
    e?.preventDefault();
    if (!form.nombre.trim()) {
      setError('Poné un nombre a la tarea.');
      return;
    }
    const datos = cuerpo(form, inicial, { nueva, etapaId });
    if (!nueva && Object.keys(datos).length === 0) {
      onCerrar();
      return;
    }
    setGuardando(true);
    setError(null);
    try {
      const guardada = nueva ? await odooTareasAPI.crear(datos) : await odooTareasAPI.editar(tarea.id, datos);
      onGuardada(guardada);
    } catch (err) {
      setError(motivo(err, 'No se pudo guardar la tarea.'));
      setGuardando(false);
    }
  };

  const pie = (
    <>
      <button type="button" className="btn-tesla ghost" onClick={onCerrar}>
        Cancelar
      </button>
      <button type="button" className="btn-tesla primary" onClick={guardar} disabled={guardando}>
        {nueva ? 'Crear' : 'Guardar'}
      </button>
    </>
  );

  return (
    <ModalTesla isOpen onClose={onCerrar} title={nueva ? 'Nueva tarea' : 'Editar tarea'} size="md" className={styles.ventana} bodyClassName={styles.ventanaCuerpo} closeOnOverlay={false} footer={pie}>
      <form className={styles.formulario} onSubmit={guardar}>
        {error && (
          <div role="alert" className={styles.error}>
            {error}
          </div>
        )}
        <div className={styles.campo}>
          <label htmlFor={campo('nombre')}>Nombre</label>
          <input
            id={campo('nombre')}
            className={styles.entrada}
            value={form.nombre}
            maxLength={500}
            onChange={(e) => cambiar('nombre', e.target.value)}
          />
        </div>
        <div className={styles.campo}>
          <label htmlFor={campo('proyecto')}>Proyecto</label>
          <select
            id={campo('proyecto')}
            className={styles.entrada}
            value={form.proyectoId}
            disabled={nueva && etapaId != null} // a column's "+" creates in that project
            onChange={(e) => cambiar('proyectoId', e.target.value)}
          >
            {proyectos.map((p) => (
              <option key={p.id} value={String(p.id)}>
                {p.nombre}
              </option>
            ))}
          </select>
        </div>
        <fieldset className={styles.campo}>
          <legend>Asignados</legend>
          <SelectorPersonas
            titulo="Personas asignadas"
            personas={asignables(personas, yo)}
            seleccionados={form.asignados}
            onChange={(asignados) => cambiar('asignados', asignados)}
          />
          {sinUsuario.length > 0 && (
            <span className={styles.nota}>
              También en Odoo: {sinUsuario.map((p) => p.nombre).join(', ')} (sin usuario en Pricing; se quita si cambiás los
              asignados).
            </span>
          )}
        </fieldset>
        <div className={styles.fila}>
          <div className={styles.campo}>
            <label htmlFor={campo('vence')}>Vence</label>
            <input
              id={campo('vence')}
              type="date"
              className={styles.entrada}
              value={form.vence}
              onChange={(e) => cambiar('vence', e.target.value)}
            />
          </div>
          <label className={styles.check}>
            <input type="checkbox" checked={form.prioritaria} onChange={(e) => cambiar('prioritaria', e.target.checked)} />
            Prioritaria
          </label>
        </div>
        <div className={styles.campo}>
          <label htmlFor={campo('descripcion')}>Descripción</label>
          <textarea
            id={campo('descripcion')}
            className={styles.texto}
            value={form.descripcion}
            maxLength={20000}
            onChange={(e) => cambiar('descripcion', e.target.value)}
          />
        </div>
        <div className={styles.fila}>
          <div className={styles.campo}>
            <label htmlFor={campo('cliente')}>Cliente (cust_id)</label>
            <input
              id={campo('cliente')}
              type="number"
              min="1"
              className={styles.entrada}
              value={form.custId}
              onChange={(e) => cambiar('custId', e.target.value)}
            />
          </div>
          <div className={styles.campo}>
            <label htmlFor={campo('ref')}>Referencia</label>
            <input
              id={campo('ref')}
              className={styles.entrada}
              value={form.ref}
              maxLength={100}
              onChange={(e) => cambiar('ref', e.target.value)}
            />
          </div>
        </div>
      </form>
    </ModalTesla>
  );
}
