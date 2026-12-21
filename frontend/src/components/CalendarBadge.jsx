import { useState, useEffect, useRef, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { CalendarDays } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { fechaLarga, horaTexto, partesLocales } from './odooCalendario/fechas';
import styles from './CalendarBadge.module.css';

const REFRESCO_MS = 5 * 60 * 1000;
const PERMISO = 'odoo.calendario_tareas';
// The Calendario module's own permission (owner 21/12): without it the icon is not shown either.
const PERMISO_CALENDARIO = 'calendario.ver';

const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;

function cuando(evento, conDia) {
  const { dia, minutos } = partesLocales(evento.inicio);
  const hora = evento.todo_el_dia ? 'Todo el día' : horaTexto(minutos);
  return conDia ? `${fechaLarga(dia, false)} · ${hora}` : hora;
}

function etiqueta(resumen) {
  if (!resumen) return 'Calendario';
  const hoy = resumen.hoy > 0 ? `${plural(resumen.hoy, 'evento', 'eventos')} hoy` : 'Sin eventos hoy';
  return resumen.nuevos > 0 ? `${hoy}, ${plural(resumen.nuevos, 'invitación nueva', 'invitaciones nuevas')}` : hoy;
}

function Lista({ titulo, eventos, conDia, onIr }) {
  return (
    <section className={styles.seccion}>
      <h3 className={styles.titulo}>{titulo}</h3>
      <ul className={styles.lista}>
        {eventos.map((evento) => (
          <li key={evento.id}>
            <Link className={styles.item} to={`/calendario?evento=${evento.id}`} onClick={onIr}>
              <span className={styles.cuando}>{cuando(evento, conDia)}</span>
              <span className={styles.nombre}>{evento.nombre}</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * Top bar calendar icon (owner: "hay que hacer un ícono de calendario que anuncie ahí los eventos nuevos y cuantos
 * eventos tenés para el día"): the count of today's own Odoo events and a mark for invitations received since the
 * panel was last opened. Opening the panel marks them seen. Only with odoo.calendario_tareas and calendario.ver; when Odoo fails the
 * icon stays without a badge and says nothing (no error spam in the top bar).
 */
export default function CalendarBadge() {
  const { tienePermiso } = usePermisos();
  const permitido = tienePermiso(PERMISO) && tienePermiso(PERMISO_CALENDARIO);
  const [resumen, setResumen] = useState(null);
  const [nuevosVistos, setNuevosVistos] = useState(false);
  const [abierto, setAbierto] = useState(false);
  const ref = useRef(null);

  const cargar = useCallback(async () => {
    try {
      const { data } = await api.get('/odoo/calendario/resumen');
      setResumen({
        hoy: Number(data?.hoy) || 0,
        nuevos: Number(data?.nuevos) || 0,
        eventos_hoy: data?.eventos_hoy ?? [],
        eventos_nuevos: data?.eventos_nuevos ?? [],
      });
      setNuevosVistos(false);
    } catch {
      setResumen(null);
    }
  }, []);

  useEffect(() => {
    if (!permitido) return undefined;
    cargar();
    const intervalo = setInterval(cargar, REFRESCO_MS);
    return () => clearInterval(intervalo);
  }, [permitido, cargar]);

  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setAbierto(false);
    };
    document.addEventListener('mousedown', fuera);
    return () => document.removeEventListener('mousedown', fuera);
  }, [abierto]);

  if (!permitido) return null;

  const hayNuevos = Boolean(resumen?.nuevos) && !nuevosVistos;

  const alternar = () => {
    const abrir = !abierto;
    setAbierto(abrir);
    if (abrir && hayNuevos) {
      setNuevosVistos(true);
      api.post('/odoo/calendario/resumen/visto').catch(() => {});
    }
  };

  return (
    <div className={styles.container} ref={ref}>
      <button
        type="button"
        className={styles.boton}
        onClick={alternar}
        aria-label={resumen ? etiqueta({ ...resumen, nuevos: hayNuevos ? resumen.nuevos : 0 }) : 'Calendario'}
        aria-expanded={abierto}
        title={resumen ? etiqueta(resumen) : 'Calendario'}
      >
        <CalendarDays size={18} aria-hidden="true" />
        {resumen?.hoy > 0 && <span className={styles.cuenta}>{resumen.hoy}</span>}
        {hayNuevos && <span className={styles.nuevo} data-testid="calendario-nuevos" />}
      </button>

      {abierto && (
        <div className={styles.panel}>
          {resumen === null ? (
            <p className={styles.vacio}>No se pudo leer el calendario ahora.</p>
          ) : (
            <>
              {resumen.eventos_hoy.length > 0 ? (
                <Lista titulo="Hoy" eventos={resumen.eventos_hoy} conDia={false} onIr={() => setAbierto(false)} />
              ) : (
                <p className={styles.vacio}>No tenés eventos hoy.</p>
              )}
              {resumen.eventos_nuevos.length > 0 && (
                <Lista titulo="Invitaciones nuevas" eventos={resumen.eventos_nuevos} conDia onIr={() => setAbierto(false)} />
              )}
            </>
          )}
          <Link className={styles.pie} to="/calendario" onClick={() => setAbierto(false)}>
            Abrir el calendario
          </Link>
        </div>
      )}
    </div>
  );
}
