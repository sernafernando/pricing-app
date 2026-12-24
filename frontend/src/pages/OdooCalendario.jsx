import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { DndContext } from '@dnd-kit/core';
import { ChevronLeft, ChevronRight, ClipboardList, Plus, Users } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import EventoModal from '../components/odooCalendario/EventoModal';
import InvitacionModal from '../components/odooCalendario/InvitacionModal';
import SelectorPersonas from '../components/SelectorPersonas';
import { VistaMes, VistaTiempo } from '../components/odooCalendario/Vistas';
import { motivo } from '../components/odooCalendario/errores';
import { conNombres } from '../components/odooCalendario/nombres';
import useDragSensors from '../hooks/useDragSensors';
import useIsPhone from '../hooks/useIsPhone';
import { useAuthStore } from '../store/authStore';
import { diasDelEvento, diasDeVista, hoy as hoyBA, moverEvento, paso, rango, titulo } from '../components/odooCalendario/fechas';
import styles from '../components/odooCalendario/Calendario.module.css';

const VISTAS = [
  { id: 'mes', label: 'Mes' },
  { id: 'semana', label: 'Semana' },
  { id: 'dia', label: 'Día' },
];
const DIA_RE = /^\d{4}-\d{2}-\d{2}$/;
// Per browser, like the old view's choice: '0' hides the birthdays. Storage may be blocked: never fatal.
const CUMPLES_KEY = 'calendario.cumpleanos';
const leerVerCumples = () => {
  try {
    return localStorage.getItem(CUMPLES_KEY) !== '0';
  } catch {
    return true;
  }
};

const mismoMomento = (a, b, todoElDia) => (todoElDia ? a.slice(0, 10) === b.slice(0, 10) : Date.parse(a) === Date.parse(b));

/**
 * Calendario (Odoo P5, study §8.3): the person's Odoo events by month, week or day, read and written with the
 * person's own Odoo key through `/odoo/calendario/eventos`. The view and day live in the address (`?vista=&fecha=`),
 * so a link opens the same place. Events are created from "Nuevo evento" or a click on a day or a half-hour slot,
 * opened to edit or delete, and dragged to another day or time (only start and end are sent; a refusal puts the
 * event back). With `odoo.ver_equipo`, "Equipo" adds other people's events (`usuarios`).
 *
 * Birthdays (L-cumple): everyone has this screen. The birthdays come from `/odoo/calendario/cumpleanos` (read with the
 * system operator's key, so a person without Odoo sees them too), open read-only, and the "Cumpleaños" checkbox hides
 * them (remembered per browser). Without `odoo.calendario_tareas` only the birthdays show: no own events, team or new.
 *
 * On a phone it opens on the day, and a week or a month slides sideways inside its frame, with the asked day in sight.
 *
 * "Pegar o arrastrar invitación" (same permission as creating): a Google Calendar / Meet invite, pasted or dropped as
 * invite.ics, is read without AI and opens "Nuevo evento" filled in; the person reviews it and saves it as always.
 */
export default function OdooCalendario() {
  const { tienePermiso } = usePermisos();
  const usaOdoo = tienePermiso('odoo.calendario_tareas');
  const verEquipo = usaOdoo && tienePermiso('odoo.ver_equipo');
  const [params, setParams] = useSearchParams();
  const hoy = useMemo(() => hoyBA(), []);
  // On a phone it opens on the day: a week's columns do not fit. A link that names its view keeps it.
  const isPhone = useIsPhone();
  // Chosen once, on opening: turning the phone sideways must not change the view.
  const [porDefecto] = useState(isPhone ? 'dia' : 'semana');
  const vista = VISTAS.some((v) => v.id === params.get('vista')) ? params.get('vista') : porDefecto;
  const fecha = DIA_RE.test(params.get('fecha') ?? '') ? params.get('fecha') : hoy;

  const [eventos, setEventos] = useState([]);
  const [cumples, setCumples] = useState([]);
  const [verCumples, setVerCumples] = useState(leerVerCumples);
  const [avisoCumples, setAvisoCumples] = useState(null);
  const [cargando, setCargando] = useState(usaOdoo);
  const [error, setError] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [personas, setPersonas] = useState([]);
  const [errorPersonas, setErrorPersonas] = useState(null);
  const [equipo, setEquipo] = useState(() => new Set());
  const [equipoAbierto, setEquipoAbierto] = useState(false);
  const yo = useAuthStore((estado) => estado.user);
  // On a phone, "Hoy" opens the period again, so today comes back into sight after sliding it away.
  const [vueltasAHoy, setVueltasAHoy] = useState(0);
  const [modal, setModal] = useState(null); // { evento } | { inicial: {dia, minutos?, borrador?} }
  const [pegando, setPegando] = useState(false);
  const equipoRef = useRef(null);

  const sensors = useDragSensors({ distance: 6 });
  const usuarios = [...equipo].sort((a, b) => a - b).join(',');

  const ir = (cambios) =>
    setParams(
      (actual) => {
        const siguiente = new URLSearchParams(actual);
        Object.entries(cambios).forEach(([k, v]) => siguiente.set(k, v));
        return siguiente;
      },
      { replace: true },
    );

  useEffect(() => {
    if (!usaOdoo) return;
    api
      .get('/odoo/calendario/personas')
      .then(({ data }) => setPersonas(data))
      .catch((e) => setErrorPersonas(`No se pudo cargar la lista de personas: ${motivo(e, 'probá recargar la página.')}`));
  }, []);

  // A bell link (`?evento=<id>`, study §9.5): open that event on its day, then drop the parameter so a reload or a
  // shared link of the page does not reopen it.
  const eventoPedido = params.get('evento');
  useEffect(() => {
    if (!eventoPedido || !usaOdoo) return;
    // One address change per outcome: setParams' updater sees this render's params, so two calls would undo each other.
    const sinEvento = (fecha) => {
      const siguiente = new URLSearchParams(params);
      siguiente.delete('evento');
      if (fecha) siguiente.set('fecha', fecha);
      setParams(siguiente, { replace: true });
    };
    if (!/^\d+$/.test(eventoPedido)) {
      sinEvento();
      return;
    }
    api
      .get(`/odoo/calendario/eventos/${eventoPedido}`)
      .then(({ data }) => {
        sinEvento(diasDelEvento(data).desde);
        setModal({ evento: data });
      })
      .catch((e) => {
        sinEvento();
        setAviso(`No se pudo abrir el evento: ${motivo(e, 'Odoo no lo devolvió.')}`);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eventoPedido]);

  useEffect(() => {
    if (!usaOdoo) return undefined;
    let vigente = true;
    setCargando(true);
    setError(null);
    const pedido = { ...rango(vista, fecha) };
    if (usuarios) pedido.usuarios = usuarios;
    api
      .get('/odoo/calendario/eventos', { params: pedido })
      .then(({ data }) => vigente && setEventos(data))
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron leer los eventos.')))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [vista, fecha, usuarios, usaOdoo]);

  useEffect(() => {
    if (!verCumples) return undefined;
    let vigente = true;
    setAvisoCumples(null);
    api
      .get('/odoo/calendario/cumpleanos', { params: rango(vista, fecha) })
      .then(({ data }) => vigente && setCumples(data.map((c) => ({ ...c, cumpleanos: true }))))
      .catch((e) => vigente && setAvisoCumples(`No se pudieron leer los cumpleaños: ${motivo(e, 'Odoo no respondió.')}`));
    return () => {
      vigente = false;
    };
  }, [vista, fecha, verCumples]);

  const cambiarVerCumples = (ver) => {
    setVerCumples(ver);
    if (!ver) setAvisoCumples(null);
    try {
      localStorage.setItem(CUMPLES_KEY, ver ? '1' : '0');
    } catch {
      // storage blocked: the choice lasts until the page is left
    }
  };

  useEffect(() => {
    if (!equipoAbierto) return undefined;
    const fuera = (e) => equipoRef.current && !equipoRef.current.contains(e.target) && setEquipoAbierto(false);
    document.addEventListener('mousedown', fuera);
    return () => document.removeEventListener('mousedown', fuera);
  }, [equipoAbierto]);

  const reemplazar = (ev) => setEventos((lista) => [...lista.filter((x) => x.id !== ev.id), ev]);

  const alSoltar = ({ active, over }) => {
    if (!over) return;
    const ev = eventos.find((x) => `evento-${x.id}` === String(active.id));
    const destino = String(over.id).match(/^(?:dia|slot)-(\d{4}-\d{2}-\d{2})(?:-(\d+))?$/);
    if (!ev || !ev.puede_editar || !destino) return;
    const nuevo = moverEvento(ev, { dia: destino[1], minutos: destino[2] == null ? undefined : Number(destino[2]) });
    if (mismoMomento(nuevo.inicio, ev.inicio, ev.todo_el_dia) && mismoMomento(nuevo.fin, ev.fin, ev.todo_el_dia)) return;
    setAviso(null);
    reemplazar({ ...ev, ...nuevo });
    return api
      .patch(`/odoo/calendario/eventos/${ev.id}`, nuevo)
      .then(({ data }) => reemplazar(data))
      .catch((e) => {
        reemplazar(ev);
        setAviso(`No se movió: ${motivo(e, 'Odoo no aceptó el cambio.')}`);
      });
  };

  const irAHoy = () => {
    ir({ fecha: hoy });
    if (isPhone) setVueltasAHoy((n) => n + 1);
  };

  const dias = diasDeVista(vista, fecha);
  const nombrados = eventos.map((ev) => conNombres(ev, personas, yo));
  const visibles = verCumples ? [...nombrados, ...cumples] : nombrados;
  const comunes = {
    hoy,
    eventos: visibles,
    onAbrir: (evento) => setModal({ evento }),
    onNuevo: (inicial) => usaOdoo && setModal({ inicial }),
  };
  const alertas = [error, aviso, avisoCumples].filter(Boolean);
  return (
    <div className={styles.pagina}>
      <div className={styles.barra}>
        <h1 className={styles.oculto}>Calendario</h1>
        <button type="button" className="btn-tesla ghost sm" onClick={irAHoy}>
          Hoy
        </button>
        <button type="button" className="btn-tesla ghost sm icon-only" aria-label="Anterior" onClick={() => ir({ fecha: paso(vista, fecha, -1) })}>
          <ChevronLeft size={18} aria-hidden="true" />
        </button>
        <button type="button" className="btn-tesla ghost sm icon-only" aria-label="Siguiente" onClick={() => ir({ fecha: paso(vista, fecha, 1) })}>
          <ChevronRight size={18} aria-hidden="true" />
        </button>
        <h2 className={styles.titulo}>{titulo(vista, fecha)}</h2>
        {cargando && <span className={styles.cargando}>Cargando…</span>}
        {verEquipo && (
          <div className={styles.equipo} ref={equipoRef}>
            <button
              type="button"
              className="btn-tesla ghost sm"
              aria-expanded={equipoAbierto}
              onClick={() => setEquipoAbierto((a) => !a)}
            >
              <Users size={16} aria-hidden="true" /> Equipo{equipo.size > 0 ? ` (${equipo.size})` : ''}
            </button>
            {equipoAbierto && (
              <div className={styles.equipoLista}>
                {errorPersonas && <span className={styles.error}>{errorPersonas}</span>}
                {!errorPersonas && personas.length === 0 && <span className={styles.nota}>No hay otras personas con Odoo.</span>}
                {personas.length > 0 && (
                  <SelectorPersonas titulo="Ver el calendario de" personas={personas} seleccionados={equipo} onChange={setEquipo} />
                )}
              </div>
            )}
          </div>
        )}
        <label className={styles.check}>
          <input type="checkbox" checked={verCumples} onChange={(e) => cambiarVerCumples(e.target.checked)} />
          Cumpleaños
        </label>
        <div className={styles.vistas} role="group" aria-label="Vista">
          {VISTAS.map((v) => (
            <button key={v.id} type="button" aria-pressed={vista === v.id} onClick={() => ir({ vista: v.id })}>
              {v.label}
            </button>
          ))}
        </div>
        {usaOdoo && (
          <button type="button" className="btn-tesla ghost sm" onClick={() => setPegando(true)}>
            <ClipboardList size={16} aria-hidden="true" /> Pegar o arrastrar invitación
          </button>
        )}
        {usaOdoo && (
          <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setModal({ inicial: { dia: fecha } })}>
            <Plus size={16} aria-hidden="true" /> Nuevo evento
          </button>
        )}
      </div>
      {alertas.length > 0 && (
        <div role="alert">
          {alertas.map((mensaje) => (
            <p key={mensaje} className={styles.error}>
              {mensaje}
            </p>
          ))}
        </div>
      )}
      <DndContext sensors={sensors} onDragEnd={alSoltar}>
        {vista === 'mes' ? (
          <VistaMes key={`${fecha.slice(0, 7)}-${vueltasAHoy}`} dias={dias} fecha={fecha} mes={fecha.slice(0, 7)} {...comunes} onIrADia={(dia) => ir({ vista: 'dia', fecha: dia })} />
        ) : (
          <VistaTiempo key={`${vista}-${dias[0]}-${vueltasAHoy}`} dias={dias} fecha={fecha} {...comunes} />
        )}
      </DndContext>
      {pegando && (
        <InvitacionModal
          hoy={hoyBA()}
          onCerrar={() => setPegando(false)}
          onLeido={(borrador) => {
            setPegando(false);
            setModal({ inicial: { dia: borrador.dia, borrador } });
          }}
        />
      )}
      {modal && (
        <EventoModal
          evento={conNombres(modal.evento, personas, yo)}
          inicial={modal.inicial}
          personas={personas}
          errorPersonas={errorPersonas}
          miId={yo?.id}
          onCerrar={() => setModal(null)}
          onRespondido={(ev) => {
            reemplazar(ev);
            setModal((m) => (m ? { ...m, evento: ev } : m));
          }}
          onGuardado={(ev) => {
            reemplazar(ev);
            setModal(null);
          }}
          onEliminado={(id) => {
            setEventos((lista) => lista.filter((x) => x.id !== id));
            setModal(null);
          }}
        />
      )}
    </div>
  );
}
