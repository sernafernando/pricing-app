import { useId, useState } from 'react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import SelectorPersonas from '../SelectorPersonas';
import { motivo } from './errores';
import { diferenciaDias, horaTexto, isoLocal, partesLocales, sumarDias } from './fechas';
import styles from './Calendario.module.css';

const ESTADOS = { accepted: 'Va', declined: 'No va', tentative: 'Tal vez', needsAction: 'Sin responder' };
const RESPUESTAS = [
  ['accepted', 'Voy'],
  ['declined', 'No voy'],
  ['tentative', 'Tal vez'],
];
const aMinutos = (hhmm) => {
  const [h, m] = (hhmm || '0:0').split(':').map(Number);
  return h * 60 + m;
};

// The form's values from an event (all-day: dates; timed: day, from, to and how many days it spans).
function desdeEvento(ev) {
  if (ev.todo_el_dia) {
    const desde = ev.inicio.slice(0, 10);
    return { todoElDia: true, dia: desde, diaHasta: ev.fin.slice(0, 10), desde: '09:00', hasta: '10:00', dias: 0 };
  }
  const a = partesLocales(ev.inicio);
  const b = partesLocales(ev.fin);
  return {
    todoElDia: false,
    dia: a.dia,
    diaHasta: a.dia,
    desde: horaTexto(a.minutos),
    hasta: horaTexto(b.minutos),
    dias: diferenciaDias(a.dia, b.dia),
  };
}

// A new event: the clicked day and slot, or everything read from an invite (`borrador`).
function inicialNuevo(inicial) {
  if (inicial.borrador) {
    const { todoElDia, dia, diaHasta, desde, hasta, dias } = inicial.borrador;
    return { todoElDia, dia, diaHasta, desde, hasta, dias };
  }
  const desde = inicial.minutos ?? 9 * 60;
  const hasta = Math.min(desde + 60, 23 * 60 + 59);
  return { todoElDia: false, dia: inicial.dia, diaHasta: inicial.dia, desde: horaTexto(desde), hasta: horaTexto(hasta), dias: 0 };
}

// Start and end for the API from the form.
function tiempos(f) {
  if (f.todoElDia) return { inicio: f.dia, fin: f.diaHasta < f.dia ? f.dia : f.diaHasta };
  return { inicio: isoLocal(f.dia, aMinutos(f.desde)), fin: isoLocal(sumarDias(f.dia, f.dias), aMinutos(f.hasta)) };
}

const mismoMomento = (a, b, todoElDia) => (todoElDia ? a.slice(0, 10) === b.slice(0, 10) : Date.parse(a) === Date.parse(b));

/**
 * Create, edit or delete an Odoo event (study §8.3). New: POST with every field. Edit: PATCH with only what changed,
 * so guests outside Pricing (no user to map) are never dropped. An event the person may not edit (`puede_editar` false)
 * opens read-only. Only the organizer (`puede_borrar`) sees "Los invitados pueden editar" and deletes the event;
 * attendees the organizer lets edit change the rest. Delete asks first. Refusals stay in the form with their reason.
 * An attendee who does not organize it (`miId` among the guests) sees his own answer and answers with Voy / No voy /
 * Tal vez (`PATCH …/respuesta`); the modal stays open with the event Odoo gives back (`onRespondido`).
 * A new event read from an invite (`inicial.borrador`) opens filled in, with a note to review it before saving.
 */
export default function EventoModal({ evento, inicial, personas, errorPersonas, miId, onCerrar, onGuardado, onEliminado, onRespondido }) {
  const id = useId();
  const nuevo = !evento;
  const soloLectura = !nuevo && !evento.puede_editar;
  const organiza = nuevo || Boolean(evento.puede_borrar);
  const mia = !nuevo && !organiza && miId != null ? evento.invitados?.find((i) => i.usuario_id === miId) : undefined;
  const [respondiendo, setRespondiendo] = useState(false);
  const leido = nuevo ? inicial.borrador : undefined;
  const [form, setForm] = useState(() => ({
    nombre: evento?.nombre ?? leido?.nombre ?? '',
    ubicacion: evento?.ubicacion ?? leido?.ubicacion ?? '',
    descripcion: evento?.descripcion ?? leido?.descripcion ?? '',
    privado: evento?.privado ?? false,
    invitadosEditan: evento?.invitados_editan ?? false,
    invitados: new Set((evento?.invitados ?? []).map((i) => i.usuario_id).filter((u) => u != null)),
    ...(nuevo ? inicialNuevo(inicial) : desdeEvento(evento)),
  }));
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);
  const [confirmarBorrado, setConfirmarBorrado] = useState(false);

  const cambiar = (campo, valor) => setForm((f) => ({ ...f, [campo]: valor }));

  const cuerpo = () => {
    const { inicio, fin } = tiempos(form);
    const invitados = [...form.invitados].sort((a, b) => a - b);
    if (nuevo) {
      const datos = { nombre: form.nombre.trim(), inicio, fin, todo_el_dia: form.todoElDia, invitados };
      if (form.ubicacion.trim()) datos.ubicacion = form.ubicacion.trim();
      if (form.descripcion.trim()) datos.descripcion = form.descripcion.trim();
      datos.privado = form.privado;
      datos.invitados_editan = form.invitadosEditan;
      return datos;
    }
    const cambios = {};
    if (form.nombre.trim() !== evento.nombre) cambios.nombre = form.nombre.trim();
    if (form.todoElDia !== evento.todo_el_dia) cambios.todo_el_dia = form.todoElDia;
    if (cambios.todo_el_dia !== undefined || !mismoMomento(inicio, evento.inicio, form.todoElDia)) cambios.inicio = inicio;
    if (cambios.todo_el_dia !== undefined || !mismoMomento(fin, evento.fin, form.todoElDia)) cambios.fin = fin;
    const antes = (evento.invitados ?? []).map((i) => i.usuario_id).filter((u) => u != null).sort((a, b) => a - b);
    if (antes.join() !== invitados.join()) cambios.invitados = invitados;
    if (form.ubicacion.trim() !== (evento.ubicacion ?? '')) cambios.ubicacion = form.ubicacion.trim();
    if (form.descripcion.trim() !== (evento.descripcion ?? '')) cambios.descripcion = form.descripcion.trim();
    if (form.privado !== evento.privado) cambios.privado = form.privado;
    if (organiza && form.invitadosEditan !== Boolean(evento.invitados_editan)) cambios.invitados_editan = form.invitadosEditan;
    return cambios;
  };

  const guardar = () => {
    const datos = cuerpo();
    if (!nuevo && Object.keys(datos).length === 0) {
      onCerrar();
      return;
    }
    setGuardando(true);
    setError(null);
    const pedido = nuevo ? api.post('/odoo/calendario/eventos', datos) : api.patch(`/odoo/calendario/eventos/${evento.id}`, datos);
    pedido
      .then(({ data }) => onGuardado(data))
      .catch((e) => {
        setError(motivo(e, 'No se pudo guardar el evento.'));
        setGuardando(false);
      });
  };

  const eliminar = () => {
    setGuardando(true);
    setError(null);
    api
      .delete(`/odoo/calendario/eventos/${evento.id}`)
      .then(() => onEliminado(evento.id))
      .catch((e) => {
        setError(motivo(e, 'No se pudo eliminar el evento.'));
        setGuardando(false);
        setConfirmarBorrado(false);
      });
  };

  const responder = (estado) => {
    setRespondiendo(true);
    setError(null);
    api
      .patch(`/odoo/calendario/eventos/${evento.id}/respuesta`, { estado })
      .then(({ data }) => onRespondido(data))
      .catch((e) => setError(motivo(e, 'No se pudo guardar tu respuesta.')))
      .finally(() => setRespondiendo(false));
  };

  const pie = soloLectura ? (
    <div className={styles.pie}>
      <div className={styles.pieDerecha}>
        <button type="button" className="btn-tesla ghost" onClick={onCerrar}>
          Cerrar
        </button>
      </div>
    </div>
  ) : confirmarBorrado ? (
    <div className={styles.pie}>
      <span className={styles.nota}>¿Eliminar este evento? Se borra para todos los invitados.</span>
      <div className={styles.pieDerecha}>
        <button type="button" className="btn-tesla ghost" onClick={() => setConfirmarBorrado(false)} disabled={guardando}>
          No
        </button>
        <button type="button" className="btn-tesla outline-subtle-danger" onClick={eliminar} disabled={guardando}>
          Sí, eliminar
        </button>
      </div>
    </div>
  ) : (
    <div className={styles.pie}>
      {!nuevo && organiza && (
        <button type="button" className="btn-tesla outline-subtle-danger" onClick={() => setConfirmarBorrado(true)} disabled={guardando}>
          Eliminar
        </button>
      )}
      <div className={styles.pieDerecha}>
        <button type="button" className="btn-tesla ghost" onClick={onCerrar} disabled={guardando}>
          Cancelar
        </button>
        <button
          type="button"
          className={`btn-tesla outline-subtle-primary ${guardando ? 'loading' : ''}`}
          onClick={guardar}
          disabled={guardando || !form.nombre.trim()}
        >
          Guardar
        </button>
      </div>
    </div>
  );

  const campo = (sufijo) => `${id}-${sufijo}`;
  return (
    <ModalTesla isOpen onClose={onCerrar} title={nuevo ? 'Nuevo evento' : soloLectura ? 'Evento' : 'Editar evento'} size="md" closeOnOverlay={false} footer={pie}>
      {leido && <p className={styles.nota}>Revisá los datos leídos de la invitación y tocá Guardar.</p>}
      {soloLectura && (
        <p className={styles.nota}>
          {evento.cumpleanos
            ? 'Cumpleaños del legajo. Se cambia desde el legajo en RRHH.'
            : `Organiza ${evento.organizador?.nombre ?? 'otra persona'}. Solo quien lo organiza puede cambiarlo.`}
        </p>
      )}
      <div className={styles.campo}>
        <label htmlFor={campo('nombre')}>Nombre</label>
        <input id={campo('nombre')} className={styles.entrada} value={form.nombre} readOnly={soloLectura} maxLength={200} onChange={(e) => cambiar('nombre', e.target.value)} />
      </div>
      <label className={styles.check}>
        <input type="checkbox" checked={form.todoElDia} disabled={soloLectura} onChange={(e) => cambiar('todoElDia', e.target.checked)} />
        Todo el día
      </label>
      {form.todoElDia ? (
        <div className={styles.fila2}>
          <div className={styles.campo}>
            <label htmlFor={campo('dia')}>Desde el día</label>
            <input id={campo('dia')} type="date" className={styles.entrada} value={form.dia} readOnly={soloLectura} onChange={(e) => cambiar('dia', e.target.value)} />
          </div>
          <div className={styles.campo}>
            <label htmlFor={campo('diaHasta')}>Hasta el día</label>
            <input id={campo('diaHasta')} type="date" className={styles.entrada} value={form.diaHasta} readOnly={soloLectura} onChange={(e) => cambiar('diaHasta', e.target.value)} />
          </div>
        </div>
      ) : (
        <div className={styles.fila}>
          <div className={styles.campo}>
            <label htmlFor={campo('dia')}>Día</label>
            <input id={campo('dia')} type="date" className={styles.entrada} value={form.dia} readOnly={soloLectura} onChange={(e) => cambiar('dia', e.target.value)} />
          </div>
          <div className={styles.campo}>
            <label htmlFor={campo('desde')}>Desde</label>
            <input id={campo('desde')} type="time" className={styles.entrada} value={form.desde} readOnly={soloLectura} onChange={(e) => cambiar('desde', e.target.value)} />
          </div>
          <div className={styles.campo}>
            <label htmlFor={campo('hasta')}>Hasta</label>
            <input id={campo('hasta')} type="time" className={styles.entrada} value={form.hasta} readOnly={soloLectura} onChange={(e) => cambiar('hasta', e.target.value)} />
          </div>
        </div>
      )}
      {!nuevo && evento.invitados?.length > 0 && (
        <>
          <p className={styles.nota}>Invitados</p>
          <ul className={styles.respuestas}>
            {evento.invitados.map((i) => (
              <li key={`${i.usuario_id ?? 'x'}-${i.nombre}`}>
                <span>{i.nombre}</span>
                <span>{ESTADOS[i.estado] ?? i.estado}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {mia && (
        <div role="group" aria-label="Tu respuesta" className={styles.miRespuesta}>
          <span className={styles.nota}>
            Tu respuesta: <strong>{ESTADOS[mia.estado] ?? 'Sin responder'}</strong>
          </span>
          <div className={styles.botonesRespuesta}>
            {RESPUESTAS.map(([estado, texto]) => (
              <button
                key={estado}
                type="button"
                className={`btn-tesla ${mia.estado === estado ? 'outline-subtle-primary' : 'ghost'}`}
                aria-pressed={mia.estado === estado}
                onClick={() => responder(estado)}
                disabled={respondiendo || guardando}
              >
                {texto}
              </button>
            ))}
          </div>
        </div>
      )}
      {!soloLectura && (
        <fieldset className={styles.campo}>
          <legend>Invitar a</legend>
          {errorPersonas && <span className={styles.error}>{errorPersonas}</span>}
          {!errorPersonas && personas.length === 0 && <span className={styles.nota}>No hay otras personas con Odoo.</span>}
          {personas.length > 0 && (
            <SelectorPersonas
              titulo="Invitados"
              personas={personas}
              seleccionados={form.invitados}
              onChange={(invitados) => cambiar('invitados', invitados)}
            />
          )}
        </fieldset>
      )}
      <div className={styles.campo}>
        <label htmlFor={campo('ubicacion')}>Ubicación</label>
        <input id={campo('ubicacion')} className={styles.entrada} value={form.ubicacion} readOnly={soloLectura} maxLength={200} onChange={(e) => cambiar('ubicacion', e.target.value)} />
      </div>
      <div className={styles.campo}>
        <label htmlFor={campo('descripcion')}>Descripción</label>
        <textarea id={campo('descripcion')} className={styles.texto} value={form.descripcion} readOnly={soloLectura} onChange={(e) => cambiar('descripcion', e.target.value)} />
      </div>
      <label className={styles.check}>
        <input type="checkbox" checked={form.privado} disabled={soloLectura} onChange={(e) => cambiar('privado', e.target.checked)} />
        Privado (los demás solo ven que estás ocupado)
      </label>
      {organiza && !soloLectura && (
        <label className={styles.check}>
          <input type="checkbox" role="switch" checked={form.invitadosEditan} onChange={(e) => cambiar('invitadosEditan', e.target.checked)} />
          Los invitados pueden editar
        </label>
      )}
      {error && (
        <p className={styles.formError} role="alert">
          {error}
        </p>
      )}
    </ModalTesla>
  );
}
