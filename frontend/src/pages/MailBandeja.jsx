import { useEffect, useRef, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import {
  ChevronLeft,
  ChevronRight,
  FileSignature,
  FileText,
  Inbox,
  Mail,
  Mails,
  Paperclip,
  PenLine,
  Search,
  Send,
  Unlink,
} from 'lucide-react';
import api from '../services/api';
import Redactar from '../components/mail/Redactar';
import AccionesMasivas from '../components/mail/AccionesMasivas';
import ArbolCarpetas from '../components/mail/ArbolCarpetas';
import MailLector from '../components/mail/MailLector';
import PanelLector from '../components/mail/PanelLector';
import { downloadAttachment } from '../components/mail/downloadAttachment';
import CuentaTag from '../components/mail/CuentaTag';
import FirmaForm from '../components/mail/FirmaForm';
import ModalTesla from '../components/ModalTesla';
import { useAuthStore } from '../store/authStore';
import { usePermisos } from '../contexts/PermisosContext';
import { useMailUnread } from '../hooks/useMailUnread';
import { useResync } from '../hooks/useResync';
import { useSSEChannel } from '../hooks/useSSEChannel';
import styles from './MailBandeja.module.css';

const LIMITE = 50;
const CARPETAS = [
  { key: '', label: 'Todos', Icono: Mails },
  { key: 'recibidos', label: 'Recibidos', Icono: Inbox },
  { key: 'enviados', label: 'Enviados', Icono: Send },
];

// The list shows the hour for today's mail and the day otherwise: the column stays narrow and scannable.
const fechaCorta = (iso) => {
  if (!iso) return '';
  const d = new Date(iso);
  const hoy = new Date();
  return d.toDateString() === hoy.toDateString()
    ? d.toLocaleTimeString('es-AR', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString('es-AR', { day: 'numeric', month: 'short' });
};
const remitente = (m) => (m.entrante ? m.de_nombre || m.de : `Para: ${(m.para || []).join(', ')}`);

// The list's filters as API params, in a fixed order; also what "select every mail of this filter" sends.
const parametros = (filtros) => {
  const params = {};
  if (filtros.buzon_id) params.buzon_id = Number(filtros.buzon_id);
  if (filtros.carpeta) params.carpeta = filtros.carpeta;
  if (filtros.carpeta_servidor) params.carpeta_servidor = filtros.carpeta_servidor;
  if (filtros.q.trim()) params.q = filtros.q.trim();
  if (filtros.vinculo) params.vinculo = filtros.vinculo;
  if (filtros.no_leidos) params.no_leidos = true;
  return params;
};

const asuntoRespuesta = (asunto) => (/^re:/i.test(asunto || '') ? asunto : `Re: ${asunto || ''}`.trim());

// The page with those mails read, and its own unread count (Recibidos shows it while the folder tree never loaded).
const conLeidos = (pagina, ids) => {
  const nuevos = pagina.mensajes.filter((m) => ids.has(m.id) && m.leido === false);
  if (nuevos.length === 0) return pagina;
  return {
    ...pagina,
    no_leidos: Math.max(0, (pagina.no_leidos || 0) - nuevos.filter((m) => m.entrante).length),
    mensajes: pagina.mensajes.map((m) => (nuevos.includes(m) ? { ...m, leido: true } : m)),
  };
};

// CRM → Mail: the mail of the mailboxes assigned to me (mail.ver); with mail.escribir, write, reply and my drafts.
// Three panes (owner 15/12, direction A): folders with the unread count, the list, and the open mail; the composer
// docks bottom-right so the original stays readable.
export default function MailBandeja() {
  const { tienePermiso } = usePermisos();
  const puedeEscribir = tienePermiso('mail.escribir');
  const [redactando, setRedactando] = useState(null); // the composer's initial values
  const [editandoFirma, setEditandoFirma] = useState(false); // "Mi firma": every mail user edits their own
  const yo = useAuthStore((state) => state.user);
  const [borradores, setBorradores] = useState(null); // my drafts, when that list is open
  const cierre = useRef(null); // the composer's close after a send
  useEffect(() => () => clearTimeout(cierre.current), []);
  const [buzones, setBuzones] = useState([]);
  const [searchParams] = useSearchParams();
  const { key: visita } = useLocation(); // another one each time a link is followed, the same address included
  // `?filtro=no_leidos` (Inicio → Mis pendientes): open on the unread received mail; read once, like `?mensaje=`.
  const [filtros, setFiltros] = useState(() => {
    const sinLeer = searchParams.get('filtro') === 'no_leidos';
    return { buzon_id: '', carpeta: sinLeer ? 'recibidos' : '', carpeta_servidor: '', q: '', vinculo: '', no_leidos: sinLeer };
  });
  const pedido = searchParams.get('mensaje');
  const [pagina, setPagina] = useState({ total: 0, mensajes: [] });
  const [offset, setOffset] = useState(0);
  // Bumped when mail.sync stores mail or a read state changes (SSE), and after a send: the list reloads in place,
  // keeping the folder, the open mail and the scroll (owner 15/12: "no actualiza sola la sección").
  const [version, setVersion] = useState(0);
  // Every folder of my mailboxes and every unread circle (mail-todas-las-carpetas S2), shared with the rest of the app.
  const conteo = useMailUnread();
  const leidosRef = useRef(new Set()); // read since the last list request: its answer may still say unread
  const marcarLeidos = (ids) => {
    ids.forEach((id) => leidosRef.current.add(id));
    setPagina((p) => conLeidos(p, new Set(ids)));
  };
  // Back from a hidden tab or a lost channel: list and circles together.
  const ponerseAlDia = useResync(() => setVersion((v) => v + 1));
  const alLlegar = (evento) => {
    if (evento?.data?.hint === 'leido') {
      // Someone (or my other tab) read a mail: its row, never the whole list.
      marcarLeidos(evento.data.ids || []);
    } else setVersion((v) => v + 1);
  };
  useSSEChannel('mail:nuevo', alLlegar, { onOpen: ponerseAlDia });
  const [abierto, setAbierto] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api
      .get('/mail/mis-buzones')
      .then(({ data }) => setBuzones(data || []))
      .catch(() => setError('No se pudieron cargar tus buzones'));
  }, []);

  useEffect(() => {
    const ordenados = { ...parametros(filtros), offset, limit: LIMITE };
    let vigente = true; // a slow answer to earlier filters (one mailbox) must not replace this list ("Todos")
    const t = setTimeout(() => {
      leidosRef.current = new Set();
      api
        .get('/mail/mensajes', { params: ordenados })
        .then(({ data }) => {
          if (!vigente) return;
          setPagina(conLeidos(data, leidosRef.current));
          setError(null);
        })
        .catch(() => vigente && setError('No se pudo cargar el mail'));
    }, 250);
    return () => {
      vigente = false;
      clearTimeout(t);
    };
  }, [filtros, offset, version]);

  // Bulk actions (mail-acciones-masivas S1): the selected mail ids; a filter change starts over.
  const [seleccion, setSeleccion] = useState(() => new Set());
  const puedeVincular = tienePermiso('clientes.editar_contacto');
  const alternar = (id) =>
    setSeleccion((s) => {
      const nueva = new Set(s);
      if (nueva.has(id)) nueva.delete(id);
      else nueva.add(id);
      return nueva;
    });
  const idsPagina = pagina.mensajes.map((m) => m.id);
  const paginaEntera = idsPagina.length > 0 && idsPagina.every((id) => seleccion.has(id));
  const seleccionarFiltro = async () => {
    try {
      const { data } = await api.get('/mail/seleccion', { params: parametros(filtros) });
      setSeleccion(new Set(data.ids));
    } catch {
      setError('No se pudo seleccionar todo el filtro');
    }
  };
  // Moving needs one mailbox: the filtered one, the only one, or the one of every selected mail on this page.
  const buzonUnico = (() => {
    if (filtros.buzon_id) return Number(filtros.buzon_id);
    if (buzones.length === 1) return buzones[0].id;
    const deSeleccion = pagina.mensajes.filter((m) => seleccion.has(m.id));
    const distintos = new Set(deSeleccion.map((m) => m.buzon_id));
    return deSeleccion.length === seleccion.size && distintos.size === 1 ? [...distintos][0] : null;
  })();

  const filtrar = (cambio) => {
    setSeleccion(new Set());
    setOffset(0);
    setBorradores(null);
    setFiltros((f) => ({ ...f, ...cambio }));
  };

  // A bulk action's change in the unread circles, before the server answers.
  const anticiparAccion = (url, { ids, leido, carpeta }) =>
    conteo.anticipar(
      pagina.mensajes.filter((m) => ids.includes(m.id)),
      { leido, carpeta, borrar: url.endsWith('/borrar') },
    );

  const abrir = async (id) => {
    const fila = pagina.mensajes.find((m) => m.id === id);
    const terminar = fila?.leido === true ? null : conteo.anticipar(fila ? [fila] : [], { leido: true });
    try {
      const { data } = await api.get(`/mail/mensajes/${id}`);
      setAbierto(data);
      setError(null);
      // Opening it marks it read (the server gets its \Seen on the next sync): the list shows it without a reload.
      marcarLeidos([id]);
      terminar?.(true);
    } catch {
      terminar?.(false);
      setError('No se pudo abrir el mail');
    }
  };

  useEffect(() => {
    if (pedido) abrir(Number(pedido));
  }, [pedido, visita]); // open the mail the link names, each time it is followed

  const verBorradores = async () => {
    if (borradores) {
      setBorradores(null);
      return;
    }
    try {
      const { data } = await api.get('/mail/borradores');
      setBorradores(data);
    } catch {
      setError('No se pudieron cargar tus borradores');
    }
  };

  const vinculado = (data) => {
    setAbierto(data);
    setPagina((p) => ({
      ...p,
      mensajes: p.mensajes.map((m) => (m.contraparte === data.contraparte && !m.vinculo ? { ...m, vinculo: data.vinculo } : m)),
    }));
  };

  const bajar = async (adjunto) => {
    try {
      await downloadAttachment(abierto.id, adjunto, 'No se pudo bajar el adjunto');
    } catch (err) {
      setError(err.message);
    }
  };

  const responder = () =>
    setRedactando({
      buzon_id: abierto.buzon_id,
      para: abierto.contraparte ? [abierto.contraparte] : [],
      asunto: asuntoRespuesta(abierto.asunto),
      en_respuesta_a: abierto.id,
    });

  const recibidosSinLeer = conteo.recibidos(filtros.buzon_id) ?? pagina.no_leidos; // the list's own, without the tree
  const carpeta = (key, label, Icono, activo, onClick) => (
    <button
      key={label}
      type="button"
      aria-label={label}
      aria-pressed={activo}
      className={`${styles.carpeta} ${activo ? styles.carpetaActiva : ''}`}
      onClick={onClick}
    >
      <Icono size={16} aria-hidden="true" />
      <span className={styles.carpetaNombre}>{label}</span>
      {key === 'recibidos' && recibidosSinLeer > 0 && (
        <span className={styles.contador} aria-label={`${recibidosSinLeer} sin leer`}>
          {recibidosSinLeer}
        </span>
      )}
    </button>
  );

  return (
    <div className={styles.page}>
      <header className={styles.barra}>
        <h1 className={styles.titulo}>Mail</h1>
        <select
          aria-label="Buzón"
          className={styles.buzonSelect}
          value={filtros.buzon_id}
          onChange={(e) => filtrar({ buzon_id: e.target.value, carpeta_servidor: '' })}
        >
          <option value="">Todos mis buzones</option>
          {buzones.map((b) => (
            <option key={b.id} value={b.id}>
              {b.direccion}
            </option>
          ))}
        </select>
        <label className={styles.buscar}>
          <Search size={14} aria-hidden="true" />
          <input
            aria-label="Buscar"
            className={styles.buscarInput}
            placeholder="Buscar asunto o remitente"
            value={filtros.q}
            onChange={(e) => filtrar({ q: e.target.value })}
          />
        </label>
        <button type="button" className={styles.miFirma} onClick={() => setEditandoFirma(true)}>
          <FileSignature size={14} aria-hidden="true" /> Mi firma
        </button>
        {puedeEscribir && (
          <button
            type="button"
            className={styles.nuevo}
            onClick={() => setRedactando({ buzon_id: filtros.buzon_id ? Number(filtros.buzon_id) : undefined })}
          >
            <PenLine size={14} aria-hidden="true" /> Nuevo mail
          </button>
        )}
      </header>

      {error && (
        <div className={styles.error} role="alert">
          {error}
        </div>
      )}

      <div className={styles.columnas}>
        <nav className={styles.carpetas} aria-label="Carpetas">
          {CARPETAS.map((c) =>
            carpeta(
              c.key,
              c.label,
              c.Icono,
              !borradores && !filtros.carpeta_servidor && filtros.carpeta === c.key,
              // "Todos" is every mailbox: a folder of the tree had chosen one (owner 23/12).
              () => filtrar({ carpeta: c.key, carpeta_servidor: '', ...(c.key === '' && { buzon_id: '' }) }),
            ),
          )}
          <div className={styles.separador} />
          {carpeta('no_leidos', 'Sin leer', Mail, Boolean(filtros.no_leidos), () => filtrar({ no_leidos: !filtros.no_leidos }))}
          {carpeta('vinculo', 'Sin vincular', Unlink, Boolean(filtros.vinculo), () =>
            filtrar({ vinculo: filtros.vinculo ? '' : 'sin_vincular' }),
          )}
          {carpeta('borradores', 'Borradores', FileText, Boolean(borradores), verBorradores)}
          {conteo.carpetas.length > 0 && (
            <>
              <div className={styles.separador} />
              <ArbolCarpetas
                carpetas={conteo.carpetas}
                buzones={buzones}
                activa={!borradores && filtros.carpeta_servidor ? { buzon_id: Number(filtros.buzon_id), nombre: filtros.carpeta_servidor } : null}
                onElegir={(c) =>
                  filtrar({ buzon_id: String(c.buzon_id), carpeta: '', carpeta_servidor: c.nombre, no_leidos: false, vinculo: '' })
                }
              />
            </>
          )}
        </nav>

        {borradores ? (
          <ul className={styles.lista} aria-label="Borradores">
            {borradores.map((b) => (
              <li key={b.id}>
                <button type="button" className={styles.fila} onClick={() => setRedactando({ ...b, borrador_id: b.id })}>
                  <span className={styles.filaArriba}>
                    <span className={styles.remitente}>{(b.para || []).join(', ') || '(sin destinatario)'}</span>
                    {b.origen === 'mcp' && <span className={styles.origen}>IA</span>}
                  </span>
                  <span className={styles.asunto}>{b.asunto || '(sin asunto)'}</span>
                </button>
              </li>
            ))}
            {borradores.length === 0 && <li className={styles.vacio}>No tenés borradores</li>}
          </ul>
        ) : (
          <div className={styles.columnaLista}>
            {pagina.mensajes.length > 0 && (
              <div className={styles.seleccionBarra}>
                <label className={styles.check}>
                  <input
                    type="checkbox"
                    aria-label="Seleccionar todos"
                    checked={paginaEntera}
                    onChange={() =>
                      setSeleccion((s) => {
                        const nueva = new Set(s);
                        idsPagina.forEach((id) => (paginaEntera ? nueva.delete(id) : nueva.add(id)));
                        return nueva;
                      })
                    }
                  />
                </label>
                {paginaEntera && pagina.total > idsPagina.length && seleccion.size < pagina.total && (
                  <button type="button" className={styles.seleccionarFiltro} onClick={seleccionarFiltro}>
                    Seleccionar los {pagina.total} de este filtro
                  </button>
                )}
              </div>
            )}
            {seleccion.size > 0 && (
              <AccionesMasivas
                ids={[...seleccion]}
                buzonUnico={buzonUnico}
                puedeEscribir={puedeEscribir}
                puedeVincular={puedeVincular}
                onAntes={anticiparAccion}
                onHecho={(data) => {
                  setSeleccion(new Set((data.fallidos || []).map((f) => f.id))); // what failed stays selected
                  setVersion((v) => v + 1);
                }}
                onQuitados={(ids) => {
                  if (abierto && ids.includes(abierto.id)) setAbierto(null);
                }}
                onLimpiar={() => setSeleccion(new Set())}
              />
            )}
            <ul className={styles.lista} aria-label="Mails">
              {pagina.mensajes.map((m) => {
                const noLeido = m.leido === false;
                return (
                  <li key={m.id} className={styles.filaSeleccionable}>
                    <label className={styles.check}>
                      <input
                        type="checkbox"
                        aria-label={`Seleccionar ${m.asunto || '(sin asunto)'}`}
                        checked={seleccion.has(m.id)}
                        onChange={() => alternar(m.id)}
                      />
                    </label>
                    <button
                      type="button"
                      className={`${styles.fila} ${abierto?.id === m.id ? styles.filaActiva : ''} ${noLeido ? styles.noLeido : ''}`}
                      data-leido={noLeido ? 'false' : 'true'}
                      onClick={() => abrir(m.id)}
                    >
                      {noLeido && <span className={styles.srOnly}>No leído</span>}
                      <span className={styles.filaArriba}>
                        <span className={styles.remitente}>{remitente(m)}</span>
                        <span className={styles.fecha}>{fechaCorta(m.fecha)}</span>
                      </span>
                      <span className={styles.asunto}>
                        {!m.entrante && <Send size={12} aria-label="Enviado" />}
                        <span className={styles.asuntoTexto}>{m.asunto || '(sin asunto)'}</span>
                        {m.tiene_adjuntos && <Paperclip size={12} aria-label="Con adjuntos" />}
                      </span>
                      <span className={styles.extracto}>{m.extracto}</span>
                      {m.vinculo && (
                        <span className={styles.filaCuenta}>
                          <CuentaTag vinculo={m.vinculo} />
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
              {pagina.mensajes.length === 0 && <li className={styles.vacio}>No hay mails</li>}
              {pagina.total > LIMITE && (
                <li className={styles.paginas}>
                  <span className={styles.paginasTexto}>
                    {offset + 1}–{Math.min(offset + LIMITE, pagina.total)} de {pagina.total}
                  </span>
                  <button
                    type="button"
                    className={styles.paginaBoton}
                    aria-label="Anteriores"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - LIMITE))}
                  >
                    <ChevronLeft size={16} />
                  </button>
                  <button
                    type="button"
                    className={styles.paginaBoton}
                    aria-label="Siguientes"
                    disabled={offset + LIMITE >= pagina.total}
                    onClick={() => setOffset(offset + LIMITE)}
                  >
                    <ChevronRight size={16} />
                  </button>
                </li>
              )}
            </ul>
          </div>
        )}

        <PanelLector abierto={Boolean(abierto)} filtros={filtros} onVolver={() => setAbierto(null)}>
          {abierto ? (
            <MailLector
              mensaje={abierto}
              puedeResponder={puedeEscribir}
              onResponder={responder}
              onCerrar={() => setAbierto(null)}
              onVinculado={vinculado}
              onAbrir={abrir}
              onBajar={bajar}
            />
          ) : (
            <div className={styles.lectorVacio}>
              <Inbox size={20} aria-hidden="true" />
              <span>Elegí un mail para leerlo</span>
            </div>
          )}
        </PanelLector>

        {redactando && (
          <div className={styles.dock}>
            <Redactar
              key={JSON.stringify(redactando)}
              buzones={buzones}
              inicial={redactando}
              puedeEnviar={puedeEscribir}
              titulo={redactando.en_respuesta_a ? 'Respuesta' : 'Nuevo mail'}
              onCerrar={() => setRedactando(null)}
              onEnviado={(data) => {
                setBorradores(null);
                setVersion((v) => v + 1); // the sent mail is already in Enviados
                conteo.pedir();
                // Stay open while it offers to mark the customer's unanswered WhatsApp chats.
                if (!data.whatsapp_sin_responder?.length) cierre.current = setTimeout(() => setRedactando(null), 1500);
              }}
            />
          </div>
        )}
      </div>
      <ModalTesla
        isOpen={editandoFirma}
        onClose={() => setEditandoFirma(false)}
        title="Mi firma"
        subtitle="Va en los mails nuevos y en las respuestas; antes de enviar la podés cambiar o quitar"
        size="lg"
        closeOnOverlay={false}
      >
        {editandoFirma && (
          <FirmaForm url="/mail/firmas/mia" datos={{ nombre: yo?.nombre || '', email: yo?.email || '' }} />
        )}
      </ModalTesla>
    </div>
  );
}
