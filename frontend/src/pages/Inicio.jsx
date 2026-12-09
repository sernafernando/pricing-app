import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckSquare, ClipboardList, MessageCircle } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { SCREENS } from '../registry/screenCatalog';
import styles from './Inicio.module.css';

const ZONA = 'America/Argentina/Buenos_Aires';
// YYYY-MM-DD of an instant in Buenos Aires (en-CA formats dates that way).
const diaLocal = (fecha) => new Intl.DateTimeFormat('en-CA', { timeZone: ZONA }).format(fecha);

/**
 * Reads one part: `null` while loading, `{datos}` when it answered, `{fallo: true}` on a server or network failure, and
 * `{oculto: true}` when the API refuses or does not exist yet (any 4xx: not deployed, no permission, no Odoo key).
 */
function useParte(pedir, activa) {
  const [estado, setEstado] = useState(null);
  useEffect(() => {
    if (!activa) return undefined;
    let vigente = true;
    pedir()
      .then(({ data }) => vigente && setEstado({ datos: data }))
      .catch((e) => {
        if (!vigente) return;
        const status = e?.response?.status;
        setEstado(status >= 400 && status < 500 ? { oculto: true } : { fallo: true });
      });
    return () => {
      vigente = false;
    };
    // The request is fixed for the page's life.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activa]);
  return estado;
}

function Parte({ titulo, icono: Icono, estado, children }) {
  if (!estado || estado.oculto) return null;
  return (
    <section className={styles.parte} aria-label={titulo}>
      <h2 className={styles.titulo}>
        <Icono size={16} aria-hidden="true" /> {titulo}
      </h2>
      {estado.fallo ? <p className={styles.nota}>No se pudo leer. Probá de nuevo en un rato.</p> : children(estado.datos)}
    </section>
  );
}

function Pendiente({ to, cantidad, texto }) {
  return (
    <Link to={to} className={styles.pendiente}>
      <span className={styles.cantidad}>{cantidad}</span> {texto}
    </Link>
  );
}

/**
 * Inicio → Mis pendientes: what waits on the user today, each a count that opens its screen. A part shows only with
 * its permission and its screen in this build; its API decides the rest (see `useParte`), so parts whose backend is
 * not deployed yet stay hidden without errors.
 */
export default function Inicio() {
  const { tienePermiso } = usePermisos();
  const hay = (path, permiso) => tienePermiso(permiso) && SCREENS.some((s) => s.path === path);
  const conWhatsapp = hay('/whatsapp', 'whatsapp.ver');
  const conTareas = hay('/tareas', 'odoo.calendario_tareas');
  const conActividad = hay('/crm/actividad', 'crm.cargar_actividad');
  const [hoy] = useState(() => diaLocal(new Date()));

  const whatsapp = useParte(() => api.get('/whatsapp/chats', { params: { limit: 1 } }), conWhatsapp);
  const tareas = useParte(() => api.get('/odoo/tareas/mias'), conTareas);
  const actividad = useParte(() => api.get(`/crm/actividad/${hoy}`), conActividad);

  return (
    <div className={styles.pagina}>
      <header>
        <h1 className={styles.encabezado}>Mis pendientes</h1>
        <p className={styles.nota}>Lo que te espera hoy. Tocá cada número para ir a resolverlo.</p>
      </header>
      {!conWhatsapp && !conTareas && !conActividad ? (
        <p className={styles.nota}>No hay pendientes para mostrarte con tus permisos.</p>
      ) : (
        <div className={styles.partes}>
          <Parte titulo="WhatsApp" icono={MessageCircle} estado={whatsapp}>
            {({ conteos }) => {
              // `mios_sin_responder` (the user's own chats) when the inbox gives it; else every chat the user reads.
              const propios = conteos.mios_sin_responder != null;
              const n = propios ? conteos.mios_sin_responder : conteos.sin_responder;
              if (n === 0) return <p className={styles.nota}>Ningún chat sin responder</p>;
              return (
                <Pendiente
                  to="/whatsapp?filtro=sin_responder"
                  cantidad={n}
                  texto={propios ? `${n === 1 ? 'chat tuyo' : 'chats tuyos'} sin responder` : `${n === 1 ? 'chat' : 'chats'} sin responder`}
                />
              );
            }}
          </Parte>
          <Parte titulo="Tareas de Odoo" icono={CheckSquare} estado={tareas}>
            {(lista) => {
              const vencidas = lista.filter((t) => t.vencida).length;
              const paraHoy = lista.filter((t) => !t.vencida && t.vence && diaLocal(new Date(t.vence)) === hoy).length;
              if (vencidas === 0 && paraHoy === 0) return <p className={styles.nota}>Nada vencido ni para hoy</p>;
              return (
                <div className={styles.lista}>
                  {vencidas > 0 && <Pendiente to="/tareas" cantidad={vencidas} texto={vencidas === 1 ? 'vencida' : 'vencidas'} />}
                  {paraHoy > 0 && <Pendiente to="/tareas" cantidad={paraHoy} texto="para hoy" />}
                </div>
              );
            }}
          </Parte>
          <Parte titulo="Actividad diaria" icono={ClipboardList} estado={actividad}>
            {(dia) =>
              dia.estado === 'sin_cargar' ? (
                <Link to="/crm/actividad" className={styles.pendiente}>
                  Hoy sin cargar
                </Link>
              ) : (
                <p className={styles.nota}>Hoy ya está cargada</p>
              )
            }
          </Parte>
        </div>
      )}
    </div>
  );
}
