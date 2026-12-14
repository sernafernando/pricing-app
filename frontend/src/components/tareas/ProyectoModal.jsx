import { useEffect, useId, useState } from 'react';
import ModalTesla from '../ModalTesla';
import { odooTareasAPI } from '../../services/odooTareas';
import { motivo } from './tablero';
import styles from './Tareas.module.css';

const ordenados = (ids) => [...ids].sort((a, b) => a - b);
const iguales = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

let siguienteClave = 0;
const nuevaClave = () => `nueva-${(siguienteClave += 1)}`;

/** Editable form values from a project's detail (null = a new project). */
function formularioDe(detalle) {
  return {
    nombre: detalle?.nombre ?? '',
    miembros: new Set((detalle?.miembros ?? []).map((m) => m.usuario_id).filter((id) => id != null)),
    etapas: (detalle?.etapas ?? []).map((e) => ({ clave: `etapa-${e.id}`, id: e.id, nombre: e.nombre })),
  };
}

const etapasDe = (etapas) => etapas.map((e) => ({ id: e.id, nombre: e.nombre.trim() }));
const etapasIguales = (a, b) => a.length === b.length && a.every((e, i) => e.id === b[i].id && e.nombre === b[i].nombre);

/**
 * Create or edit an Odoo project (needs odoo.proyectos). Only the chosen people see it (Odoo followers); a Pricing team
 * is a shortcut that ticks its current members. Editing also renames, adds and reorders stages; stages are never
 * deleted from here. Odoo members without a Pricing user are shown apart.
 */
export default function ProyectoModal({ proyectoId, onGuardado, onCerrar }) {
  const nuevo = proyectoId == null;
  const [inicial, setInicial] = useState(() => formularioDe(null));
  const [form, setForm] = useState(() => formularioDe(null));
  const [soloOdoo, setSoloOdoo] = useState([]);
  const [cargado, setCargado] = useState(nuevo);
  const [personas, setPersonas] = useState([]);
  const [equipos, setEquipos] = useState([]);
  const [error, setError] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const id = useId();
  const campo = (nombre) => `${id}-${nombre}`;

  useEffect(() => {
    let activo = true;
    odooTareasAPI
      .personas()
      .then((lista) => activo && setPersonas(lista))
      .catch((e) => activo && setError(motivo(e, 'No se pudo leer la lista de personas.')));
    odooTareasAPI
      .equipos()
      .then((lista) => activo && setEquipos(lista))
      .catch((e) => activo && setError(motivo(e, 'No se pudo leer la lista de equipos.')));
    return () => {
      activo = false;
    };
  }, []);

  useEffect(() => {
    if (nuevo) return undefined;
    let activo = true;
    odooTareasAPI
      .proyecto(proyectoId)
      .then((detalle) => {
        if (!activo) return;
        const valores = formularioDe(detalle);
        setInicial(valores);
        setForm(valores);
        setSoloOdoo((detalle.miembros ?? []).filter((m) => m.usuario_id == null));
        setCargado(true);
      })
      .catch((e) => activo && setError(motivo(e, 'No se pudo leer el proyecto.')));
    return () => {
      activo = false;
    };
  }, [nuevo, proyectoId]);

  const cambiar = (clave, valor) => setForm((f) => ({ ...f, [clave]: valor }));
  const alternar = (usuarioId) =>
    setForm((f) => {
      const miembros = new Set(f.miembros);
      if (miembros.has(usuarioId)) miembros.delete(usuarioId);
      else miembros.add(usuarioId);
      return { ...f, miembros };
    });
  const sumarEquipo = (equipoId) => {
    const equipo = equipos.find((e) => String(e.id) === equipoId);
    if (!equipo) return;
    setForm((f) => ({ ...f, miembros: new Set([...f.miembros, ...equipo.usuario_ids]) }));
  };

  const cambiarEtapa = (indice, nombre) =>
    setForm((f) => ({ ...f, etapas: f.etapas.map((e, i) => (i === indice ? { ...e, nombre } : e)) }));
  const moverEtapa = (indice, paso) =>
    setForm((f) => {
      const etapas = [...f.etapas];
      [etapas[indice], etapas[indice + paso]] = [etapas[indice + paso], etapas[indice]];
      return { ...f, etapas };
    });
  const agregarEtapa = () =>
    setForm((f) => ({ ...f, etapas: [...f.etapas, { clave: nuevaClave(), id: null, nombre: '' }] }));
  const quitarEtapa = (indice) => setForm((f) => ({ ...f, etapas: f.etapas.filter((_, i) => i !== indice) }));

  const guardar = async (e) => {
    e?.preventDefault();
    const nombre = form.nombre.trim();
    if (!nombre) {
      setError('Poné un nombre al proyecto.');
      return;
    }
    const etapas = etapasDe(form.etapas);
    if (etapas.some((etapa) => !etapa.nombre)) {
      setError('Cada etapa necesita un nombre.');
      return;
    }
    const miembros = ordenados(form.miembros);
    setGuardando(true);
    setError(null);
    try {
      if (nuevo) {
        onGuardado(await odooTareasAPI.crearProyecto({ nombre, miembros }));
        return;
      }
      const cambios = {};
      if (nombre !== inicial.nombre.trim()) cambios.nombre = nombre;
      if (!iguales(miembros, ordenados(inicial.miembros))) cambios.miembros = miembros;
      const cambiaEtapas = !etapasIguales(etapas, etapasDe(inicial.etapas));
      if (Object.keys(cambios).length === 0 && !cambiaEtapas) {
        onCerrar();
        return;
      }
      let guardado = null;
      if (Object.keys(cambios).length > 0) {
        guardado = await odooTareasAPI.editarProyecto(proyectoId, cambios);
        // a later stage failure must not resend what Odoo already has
        setInicial((antes) => ({ ...antes, nombre, miembros: new Set(miembros) }));
      }
      if (cambiaEtapas) await odooTareasAPI.guardarEtapas(proyectoId, etapas);
      onGuardado(guardado ?? { id: proyectoId, nombre });
    } catch (err) {
      setError(motivo(err, 'No se pudo guardar el proyecto.'));
      setGuardando(false);
    }
  };

  const pie = (
    <>
      <button type="button" className="btn-tesla ghost" onClick={onCerrar}>
        Cancelar
      </button>
      <button type="button" className="btn-tesla primary" onClick={guardar} disabled={guardando || !cargado}>
        {nuevo ? 'Crear' : 'Guardar'}
      </button>
    </>
  );

  return (
    <ModalTesla isOpen onClose={onCerrar} title={nuevo ? 'Nuevo proyecto' : 'Editar proyecto'} size="md" closeOnOverlay={false} footer={pie}>
      <form className={styles.formulario} onSubmit={guardar}>
        {error && (
          <div role="alert" className={styles.error}>
            {error}
          </div>
        )}
        {!cargado && !error && <span className={styles.nota}>Cargando el proyecto…</span>}
        <div className={styles.campo}>
          <label htmlFor={campo('nombre')}>Nombre</label>
          <input
            id={campo('nombre')}
            className={styles.entrada}
            value={form.nombre}
            maxLength={120}
            disabled={!cargado}
            onChange={(e) => cambiar('nombre', e.target.value)}
          />
        </div>
        <fieldset className={styles.campo}>
          <legend>Quién lo ve</legend>
          <span className={styles.nota}>Solo lo ven las personas que elijas (y quien administra proyectos).</span>
          <span className={styles.nota}>Vos siempre lo ves.</span>
          <div className={styles.personas}>
            {personas.map((p) => (
              <label key={p.usuario_id} className={styles.check}>
                <input
                  type="checkbox"
                  checked={form.miembros.has(p.usuario_id)}
                  disabled={!cargado}
                  onChange={() => alternar(p.usuario_id)}
                />
                {p.nombre}
              </label>
            ))}
          </div>
          {soloOdoo.length > 0 && (
            <span className={styles.nota}>
              También lo ven en Odoo: {soloOdoo.map((m) => m.nombre).join(', ')} (sin usuario en Pricing).
            </span>
          )}
          <div className={styles.campo}>
            <label htmlFor={campo('equipo')}>Sumar equipo</label>
            <select
              id={campo('equipo')}
              className={styles.entrada}
              value=""
              disabled={!cargado || equipos.length === 0}
              onChange={(e) => sumarEquipo(e.target.value)}
            >
              <option value="">Elegí un equipo</option>
              {equipos.map((eq) => (
                <option key={eq.id} value={String(eq.id)}>
                  {eq.nombre}
                </option>
              ))}
            </select>
            <span className={styles.nota}>Suma a los que hoy están en el equipo.</span>
          </div>
        </fieldset>
        {nuevo ? (
          <span className={styles.nota}>Etapas: Pendiente, En curso y Hecho (las podés editar después).</span>
        ) : (
          cargado && (
            <fieldset className={styles.campo}>
              <legend>Etapas</legend>
              <ol className={styles.etapas}>
                {form.etapas.map((etapa, i) => {
                  const nombre = etapa.nombre.trim() || 'nueva';
                  return (
                    <li key={etapa.clave} className={styles.etapaFila}>
                      <input
                        aria-label={`Etapa ${i + 1}`}
                        className={styles.entrada}
                        value={etapa.nombre}
                        onChange={(e) => cambiarEtapa(i, e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn-tesla ghost sm"
                        aria-label={`Subir etapa ${nombre}`}
                        disabled={i === 0}
                        onClick={() => moverEtapa(i, -1)}
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        className="btn-tesla ghost sm"
                        aria-label={`Bajar etapa ${nombre}`}
                        disabled={i === form.etapas.length - 1}
                        onClick={() => moverEtapa(i, 1)}
                      >
                        ↓
                      </button>
                      {etapa.id == null && (
                        <button
                          type="button"
                          className="btn-tesla ghost sm"
                          aria-label={`Quitar etapa ${nombre}`}
                          onClick={() => quitarEtapa(i)}
                        >
                          Quitar
                        </button>
                      )}
                    </li>
                  );
                })}
              </ol>
              <button type="button" className={`btn-tesla outline-subtle-primary sm ${styles.agregarEtapa}`} onClick={agregarEtapa}>
                Agregar etapa
              </button>
              <span className={styles.nota}>Las etapas no se borran desde acá.</span>
            </fieldset>
          )
        )}
      </form>
    </ModalTesla>
  );
}
