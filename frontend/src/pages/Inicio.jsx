import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckSquare, ClipboardList, Mail, MessageCircle } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { useResync } from '../hooks/useResync';
import { useSSEChannel } from '../hooks/useSSEChannel';
import { SCREENS } from '../registry/screenCatalog';
import styles from './Inicio.module.css';

const ZONA = 'America/Argentina/Buenos_Aires';
const MAILS_A_MOSTRAR = 5; // the newest unread mail listed under the count
// YYYY-MM-DD of an instant in Buenos Aires (en-CA formats dates that way).
const diaLocal = (fecha) => new Intl.DateTimeFormat('en-CA', { timeZone: ZONA }).format(fecha);
// Saturday or Sunday for a YYYY-MM-DD calendar day (read at UTC noon, so no zone can move it to another day).
const esFinDeSemana = (dia) => [0, 6].includes(new Date(`${dia}T12:00:00Z`).getUTCDay());

/**
 * Reads one part: `null` while loading, `{datos}` when it answered, `{fallo: true}` on a server or network failure, and
 * `{oculto: true}` when the API refuses or does not exist yet (any 4xx: not deployed, no permission, no Odoo key).
 * A new `version` reads it again, in place: a failure then keeps what it showed, a refusal hides it.
 */
function useParte(pedir, activa, version = 0) {
  const [estado, setEstado] = useState(null);
  useEffect(() => {
    if (!activa) return undefined;
    let vigente = true;
    pedir()
      .then(({ data }) => vigente && setEstado({ datos: data }))
      .catch((e) => {
        if (!vigente) return;
        const status = e?.response?.status;
        const nuevo = status >= 400 && status < 500 ? { oculto: true } : { fallo: true };
        setEstado((previo) => (previo?.datos && nuevo.fallo ? previo : nuevo));
      });
    return () => {
      vigente = false;
    };
    // The request itself is fixed for the page's life; `version` repeats it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activa, version]);
  return estado;
}

function Parte({ titulo, icono, estado, children }) {
  if (!estado || estado.oculto) return null;
  const Icono = icono;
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
  // `hoy` is read once: a tab left open past midnight keeps the day it opened on until it is reloaded.
  const [hoy] = useState(() => diaLocal(new Date()));
  // Actividad diaria is loaded Monday to Friday; on a Buenos Aires weekend there is nothing to nag about.
  const conActividad = hay('/crm/actividad', 'crm.cargar_actividad') && !esFinDeSemana(hoy);
  const conMail = hay('/mail', 'mail.ver');

  const whatsapp = useParte(() => api.get('/whatsapp/chats', { params: { limit: 1 } }), conWhatsapp);
  const tareas = useParte(() => api.get('/odoo/tareas/mias'), conTareas);
  const actividad = useParte(() => api.get(`/crm/actividad/${hoy}`), conActividad);
  // Owner 15/12: the unread received mail of the mailboxes the user sees (the API applies the Mail inbox's rule).
  // It follows the inbox live: a mail read here, in another tab or by someone else changes the number (owner 23/12).
  const [versionMail, setVersionMail] = useState(0);
  const releerMail = useResync(() => setVersionMail((v) => v + 1));
  useSSEChannel('mail:nuevo', releerMail, { enabled: conMail, onOpen: releerMail });
  const mail = useParte(
    () => api.get('/mail/mensajes', { params: { carpeta: 'recibidos', no_leidos: true, limit: MAILS_A_MOSTRAR } }),
    conMail,
    versionMail,
  );

  return (
    <div className={styles.pagina}>
      <header>
        <h1 className={styles.encabezado}>Mis pendientes</h1>
        <p className={styles.nota}>Lo que te espera hoy. Tocá cada número para ir a resolverlo.</p>
      </header>
      {!conWhatsapp && !conTareas && !conActividad && !conMail ? (
        <p className={styles.nota}>No hay pendientes para mostrarte con tus permisos.</p>
      ) : (
        <div className={styles.partes}>
          <Parte titulo="WhatsApp" icono={MessageCircle} estado={whatsapp}>
            {({ conteos }) => {
              // The inbox counts every chat the user reads (every line with ver_todas_lineas), not only his own, and
              // over all lines: the inbox opens on all lines too, so the link lands on the same number.
              const n = conteos.sin_responder;
              if (n === 0) return <p className={styles.nota}>Ningún chat sin responder</p>;
              return (
                <Pendiente
                  to="/whatsapp?filtro=sin_responder"
                  cantidad={n}
                  texto={`${n === 1 ? 'chat' : 'chats'} sin responder en las líneas que leés`}
                />
              );
            }}
          </Parte>
          <Parte titulo="Mail" icono={Mail} estado={mail}>
            {({ no_leidos: n, mensajes }) => {
              if (!n) return <p className={styles.nota}>Ningún mail sin leer</p>;
              return (
                <div className={styles.lista}>
                  <Pendiente to="/mail?filtro=no_leidos" cantidad={n} texto={n === 1 ? 'mail sin leer' : 'mails sin leer'} />
                  {mensajes.map((m) => (
                    <Link key={m.id} to={`/mail?mensaje=${m.id}`} className={styles.mail}>
                      <span className={styles.mailDe}>{m.de_nombre || m.de}</span>
                      <span className={styles.mailAsunto}>{m.asunto || '(sin asunto)'}</span>
                    </Link>
                  ))}
                </div>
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
