import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { ArrowDown, ArrowLeft, Ban, Building2, Check, CheckCheck, ChevronUp, Clock, Info, Lock, CircleDot, PanelRightOpen, Pencil, Reply, Forward, Smartphone, User } from 'lucide-react';
import api from '../../services/api';
import useIsPhone from '../../hooks/useIsPhone';
import { useSSEChannel } from '../../hooks/useSSEChannel';
import { useChatDrafts } from '../../store/whatsappDraftsStore';
import ClientePanel from './ClientePanel';
import TextoConEnlaces from './TextoConEnlaces';
import MediaMensaje from './MediaMensaje';
import TarjetaContacto from './TarjetaContacto';
import CierreChat from './CierreChat';
import PasarAMiWhatsapp, { BannerDerivacion } from './Derivar';
import OrganizarChat from './OrganizarChat';
import Redactor from './Redactor';
import EditarMensaje from './EditarMensaje';
import Reenviar from './Reenviar';
import InfoMensaje from './InfoMensaje';
import { LIVE_CHANNEL, TAB_ID, catchUpParams, mergeMessages } from './live';
import { useLiveReader } from './useLiveReader';
import { ESTADOS, claveDia, dia, esTarjeta, fechaHora, hora, iniciales, motivo, nombreMedia, telefono, titulo } from './formato';
import { CoverNote } from './lend/LendChats';
import { leftByText, lentNote } from './lend/texts';
import { useLoanEnd } from './lend/useLoanEnd';
import lendStyles from './lend/LendChats.module.css';
import styles from './WhatsappBandeja.module.css';

const POR_PAGINA = 50;
const LIVE_GAP_MS = 1000; // at most one read per second, however many ticks and messages arrive
const CATCH_UP_LIMIT = 200;
const CERCA_DEL_FONDO = 40; // px: still "at the bottom"

const irAlFondo = (el) => {
  el.scrollTop = el.scrollHeight;
};

function Tilde({ m }) {
  // WAHA ack of our messages: 0 pending, 1 sent, 2 delivered, 3 read, 4 played. The time only when it is known.
  const { ack } = m;
  if (ack == null) return null;
  const [Icono, estado, cuando] =
    ack <= 0
      ? [Clock, 'Pendiente', null]
      : ack === 1
        ? [Check, 'Enviado', null]
        : ack === 2
          ? [CheckCheck, 'Entregado', m.delivered_at]
          : [CheckCheck, 'Leído', m.read_at];
  const texto = cuando ? `${estado} ${fechaHora(cuando)}` : estado;
  return (
    <span role="img" aria-label={texto} title={texto} className={`${styles.tilde} ${ack >= 3 ? styles.tildeLeido : ''}`}>
      <Icono size={ack <= 0 ? 13 : 14} aria-hidden="true" />
    </span>
  );
}

// What a quote shows, like WhatsApp: its text, else what kind of file it quotes, else that it is not available.
const textoCita = (c) => c.texto ?? (c.media_tipo ? nombreMedia(null, c.media_tipo) : 'Mensaje no disponible');

function Burbuja({ m, entra, onEditar, onCitar, onReenviar, onInfo }) {
  return (
    <div className={`${styles.burbuja} ${m.de_mi ? styles.burbujaYo : ''} ${entra ? styles.burbujaEntra : ''}`} data-mensaje={m.id}>
      {(onCitar || onReenviar || m.de_mi) && !m.eliminado && (
        <span className={styles.acciones}>
          {onEditar && (
            <button type="button" className={styles.citar} aria-label="Editar este mensaje" title="Editar" onClick={() => onEditar(m)}>
              <Pencil size={14} aria-hidden="true" />
            </button>
          )}
          {onCitar && (
            <button type="button" className={styles.citar} aria-label="Responder este mensaje" title="Responder" onClick={() => onCitar(m)}>
              <Reply size={14} aria-hidden="true" />
            </button>
          )}
          {onReenviar && (
            <button type="button" className={styles.citar} aria-label="Reenviar este mensaje" title="Reenviar" onClick={() => onReenviar(m)}>
              <Forward size={14} aria-hidden="true" />
            </button>
          )}
          {m.de_mi && (
            <button type="button" className={styles.citar} aria-label="Info. del mensaje" title="Info. del mensaje" onClick={() => onInfo(m)}>
              <Info size={14} aria-hidden="true" />
            </button>
          )}
        </span>
      )}
      {/* Owner L4: who wrote it from Pricing; nothing for one sent from the phone (`enviado_por` null). */}
      {m.de_mi && m.enviado_por?.nombre && (
        <span className={styles.remitente} data-remitente>
          {m.enviado_por.nombre}
        </span>
      )}
      {m.cita && (
        <div className={styles.cita}>
          <span className={styles.citaQuien}>{m.cita.de_mi == null ? 'Mensaje citado' : m.cita.de_mi ? 'Vos' : 'Cliente'}</span>
          <span className={styles.citaTexto}>{textoCita(m.cita)}</span>
        </div>
      )}
      {m.eliminado ? (
        <p className={styles.eliminado}>
          <Ban size={14} aria-hidden="true" /> Mensaje eliminado
        </p>
      ) : (
        <>
          {m.tiene_media && <MediaMensaje m={m} />}
          {esTarjeta(m) && <TarjetaContacto m={m} />}
          {m.texto && (
            <p className={styles.texto}>
              <TextoConEnlaces texto={m.texto} />
            </p>
          )}
        </>
      )}
      {m.via_linea && <span className={lendStyles.via}>{leftByText(m.via_linea)}</span>}
      <span className={styles.pie}>
        {m.editado && !m.eliminado && <span className={styles.editado}>Editado</span>}
        <time dateTime={m.ts}>{hora(m.ts)}</time>
        {m.de_mi && <Tilde m={m} />}
      </span>
    </div>
  );
}

/**
 * One chat of the WhatsApp inbox (artboard 01, center pane): header, the stored messages oldest first with day rules,
 * quotes, media and contact cards, edited and deleted marks and our ticks, older pages on demand, and the reply box (`Redactor`)
 * when the user may answer on this line (`puede_responder`), with a quote button on each message.
 * Live (owner 23/12), like WhatsApp Web: an event names the messages that arrived or changed and only those are asked for
 * and put in place; the rest of the thread, the scroll and the reply box are not touched. At the bottom it follows the
 * new message; scrolled up, it stays and offers "N mensajes nuevos".
 * `enVentana`: in the floating window, laid out as on a phone; `oculta`: that window is minimized, so nothing is seen.
 * `onChat` gets the chat each time it is read.
 */
export default function Conversacion({ chatId, ahora, fila = null, onCambio, onVisto, onNoLeido, onElegir, onVolver, onChat, organizacion = null, enVentana = false, oculta = false }) {
  const conTeclado = !useIsPhone(); // Enter sends
  const esTelefono = enVentana || !conTeclado;
  const [detalle, setDetalle] = useState(null);
  const [panelAbierto, setPanelAbierto] = useState(false);
  const panelId = useId();
  const [mensajes, setMensajes] = useState([]);
  const [hayMas, setHayMas] = useState(false);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState(null);
  // The quote goes with what is written in this chat.
  const cita = useChatDrafts((s) => s.of(chatId).quote);
  const cambiarBorrador = useChatDrafts((s) => s.change);
  const [edicion, setEdicion] = useState(null); // our message being edited
  const [guardando, setGuardando] = useState(false); // that edit is on its way
  const [reenviar, setReenviar] = useState(null); // the message being forwarded
  const [info, setInfo] = useState(null); // the id of the message whose times are shown
  const [nuevos, setNuevos] = useState(0); // arrived below while reading further up
  const [entrantes, setEntrantes] = useState(() => new Set()); // arrived live: they come in with a small motion
  const [reloj, setReloj] = useState(ahora);
  const [marcando, setMarcando] = useState(false);
  const visto = useRef(null); // the newest message told as seen
  const leyendo = useRef(Promise.resolve()); // the last "seen" on its way: a "no leído" goes after it
  const pausado = useRef(false); // a "no leído" being saved: nothing is told as seen, or it would undo it
  const hilo = useRef(null);
  const enElFondo = useRef(true);
  // What the next change of the thread does to the scroll: 'fondo', 'quieto', or the distance to the end to keep
  // (older messages prepended).
  const scroll = useRef('fondo');
  const vigentes = useRef([]); // the thread as last set, for answers that arrive between renders
  const poner = (lista) => {
    vigentes.current = lista;
    setMensajes(lista);
  };
  // One message or a page, merged without repeating any.
  const sumar = (items) => {
    poner(mergeMessages(vigentes.current, items).messages);
    setReloj(new Date());
  };

  useEffect(() => {
    let vigente = true;
    setCargando(true);
    setError(null);
    setDetalle(null);
    vigentes.current = [];
    setMensajes([]);
    setEdicion(null);
    Promise.all([
      api.get(`/whatsapp/chats/${chatId}`),
      api.get(`/whatsapp/chats/${chatId}/mensajes`, { params: { limit: POR_PAGINA } }),
    ])
      .then(([d, m]) => {
        if (!vigente) return;
        scroll.current = 'fondo';
        setDetalle(d.data);
        vigentes.current = m.data.items;
        setMensajes(m.data.items);
        setReloj(new Date());
        setHayMas(m.data.hay_mas);
      })
      .catch((e) => vigente && setError(motivo(e, 'No se pudo abrir el chat.')))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [chatId]);

  // A pencil goes away when its message's time to be edited ends.
  useEffect(() => {
    const plazos = mensajes.map((m) => Date.parse(m.editable_hasta) - reloj.getTime()).filter((ms) => ms > 0);
    if (!plazos.length) return undefined;
    const timer = setTimeout(() => setReloj(new Date()), Math.min(...plazos) + 50);
    return () => clearTimeout(timer);
  }, [mensajes, reloj]);

  useLayoutEffect(() => {
    const el = hilo.current;
    if (!el) return;
    if (scroll.current === 'fondo') {
      irAlFondo(el);
      enElFondo.current = true;
      setNuevos(0);
    } else if (scroll.current !== 'quieto') {
      el.scrollTop = el.scrollHeight - scroll.current;
    }
    scroll.current = 'quieto';
  }, [mensajes]);

  // Seen (owner 23/12) = on screen: the tab visible and the thread at its end. Opening the chat always tells it (that
  // also takes away a "no leído" mark); later, only a message of the customer does. A failure is told again next time.
  const marcarVisto = () => {
    if (pausado.current || oculta || document.hidden || !enElFondo.current || !detalle) return;
    const lista = vigentes.current;
    if (visto.current != null && !lista.some((m) => !m.de_mi && m.id > visto.current)) return;
    const previo = visto.current;
    const ultimo = lista.reduce((max, m) => Math.max(max, m.id), 1);
    visto.current = ultimo;
    leyendo.current = api
      .put(`/whatsapp/chats/${chatId}/read`, { message_id: ultimo }, { params: { origin: TAB_ID } })
      .then(() => onVisto(chatId, ultimo))
      .catch(() => {
        if (visto.current === ultimo) visto.current = previo;
      });
  };
  const marcarVistoRef = useRef(marcarVisto);
  useEffect(() => {
    marcarVistoRef.current = marcarVisto;
  });
  // Out of sight the thread has no size and loses its place: back where it was before telling anything as seen.
  const lugar = useRef(0);
  useLayoutEffect(() => {
    const el = hilo.current;
    if (oculta || !el) return;
    if (enElFondo.current) irAlFondo(el);
    else el.scrollTop = lugar.current;
  }, [oculta]);
  useEffect(() => marcarVistoRef.current(), [mensajes, detalle, oculta]);
  useEffect(() => {
    const alVolver = () => marcarVistoRef.current();
    document.addEventListener('visibilitychange', alVolver);
    return () => document.removeEventListener('visibilitychange', alVolver);
  }, []);

  const noLeido = () => {
    setMarcando(true);
    setError(null);
    pausado.current = true;
    leyendo.current
      .then(() => api.put(`/whatsapp/chats/${chatId}/unread`, null, { params: { origin: TAB_ID } }))
      .then(() => onNoLeido(chatId))
      .catch((e) => {
        setError(motivo(e, 'No se pudo marcar como no leído.'));
        setMarcando(false);
        pausado.current = false;
        marcarVistoRef.current();
      });
  };

  const alDesplazar = () => {
    if (oculta) return;
    const el = hilo.current;
    lugar.current = el.scrollTop;
    enElFondo.current = el.scrollHeight - el.scrollTop - el.clientHeight <= CERCA_DEL_FONDO;
    if (enElFondo.current) {
      setNuevos(0);
      marcarVisto();
    }
  };

  const entrar = (items) => {
    const { messages, added } = mergeMessages(vigentes.current, items, { hasOlder: hayMas });
    if (messages === vigentes.current) return;
    const ultimoPrevio = vigentes.current.at(-1)?.id;
    const abajo = messages.slice(messages.findIndex((m) => m.id === ultimoPrevio) + 1).length;
    scroll.current = enElFondo.current ? 'fondo' : 'quieto';
    poner(messages);
    setReloj(new Date());
    if (added.length) setEntrantes((previas) => new Set([...previas, ...added]));
    if (!enElFondo.current) setNuevos((n) => n + abajo);
  };

  const leer = async ({ ids, resync }) => {
    const pedir = (params) => api.get(`/whatsapp/chats/${chatId}/mensajes`, { params }).then(({ data }) => data);
    try {
      if (ids.length) entrar((await pedir({ message_ids: ids.join(','), limit: CATCH_UP_LIMIT })).items);
      if (!resync) return;
      if (detalle?.prestamo) recargarDetalle(); // the loan may have changed: whether, and from which number, I answer
      let params = { ...catchUpParams(vigentes.current), limit: CATCH_UP_LIMIT };
      for (;;) {
        const data = await pedir(params);
        entrar(data.items);
        if (!data.hay_mas) return;
        params = { after_id: Math.max(params.after_id, ...data.items.map((m) => m.id)), limit: CATCH_UP_LIMIT };
      }
    } catch (e) {
      const status = e?.response?.status;
      if (status !== 403 && status !== 404) throw e; // the reader tries again
      setDetalle(null); // no longer the user's to read
      poner([]);
      setError(motivo(e, 'No se pudo abrir el chat.'));
    }
  };
  const vivo = useLiveReader({ read: leer, gapMs: LIVE_GAP_MS, ready: detalle != null });
  useSSEChannel(
    LIVE_CHANNEL,
    ({ data }) => {
      if (data.resync) vivo.current.resync();
      else vivo.current.changed(data.chats.find((c) => c.chat_id === chatId)?.message_ids ?? []);
    },
    { onOpen: () => vivo.current.resync() },
  );

  useLoanEnd([detalle?.prestamo?.hasta], () => vivo.current.resync()); // ended with the chat open: it closes

  const contarChat = useRef(onChat);
  useEffect(() => {
    contarChat.current = onChat;
  });
  useEffect(() => {
    if (detalle) contarChat.current?.(detalle.chat);
  }, [detalle]);

  // What a message changes in the header (waiting, closing buttons) follows the chat's row, which the live list already
  // asked for. Its link and state stay as `recargar` left them: a row read just before an unlink must not undo it.
  useEffect(() => {
    if (fila?.chat_id !== chatId) return;
    const { ultimo_mensaje, ultimo, sin_responder_desde, volvio_a_escribir, cierre, closed_by_system } = fila;
    const nuevo = { ultimo_mensaje, ultimo, sin_responder_desde, volvio_a_escribir, cierre, closed_by_system };
    setDetalle((actual) => (actual ? { ...actual, chat: { ...actual.chat, ...nuevo } } : actual));
  }, [fila, chatId]);

  // After a link, unlink, state or contact change in the panel: the chat again (state, customer, contacts) and the list.
  const recargarDetalle = () => {
    api
      .get(`/whatsapp/chats/${chatId}`)
      .then(({ data }) => setDetalle(data))
      .catch((e) => setError(motivo(e, 'No se pudo actualizar el chat.')));
  };
  const recargar = () => {
    recargarDetalle();
    onCambio();
  };

  // A hand-off (W5): the banner now, its message at the end of the thread when stored, then the list again.
  const derivado = ({ derivacion, mensaje }) => {
    setDetalle((actual) => (actual ? { ...actual, derivacion } : actual));
    if (mensaje) {
      scroll.current = 'fondo';
      sumar([mensaje]);
    }
    onCambio();
  };

  const anteriores = () => {
    setCargando(true);
    api
      .get(`/whatsapp/chats/${chatId}/mensajes`, { params: { limit: POR_PAGINA, antes_de: mensajes[0].id } })
      .then(({ data }) => {
        scroll.current = hilo.current ? hilo.current.scrollHeight - hilo.current.scrollTop : 0;
        sumar(data.items);
        setHayMas(data.hay_mas);
      })
      .catch((e) => setError(motivo(e, 'No se pudieron traer los mensajes anteriores.')))
      .finally(() => setCargando(false));
  };

  // After our own message: to the end, also when the live event had put it there already.
  const irAlFondoYa = () => {
    scroll.current = 'fondo';
    enElFondo.current = true;
    setNuevos(0);
    if (hilo.current) irAlFondo(hilo.current);
    marcarVisto();
  };

  // Our sent message, stored by W1: at the end of the thread (once), then the list again (state, last message).
  // `null`: accepted (202) but not stored yet; the reconcile brings it, so only the list is asked again.
  const enviado = (m) => {
    if (m) {
      irAlFondoYa();
      sumar([m]);
    }
    onCambio();
  };

  // The message as edited, in its place; the list shows it too when it is the last one.
  const editado = (m) => {
    setEdicion(null);
    sumar([m]);
    onCambio();
  };

  const citar = (m) => {
    setEdicion(null);
    cambiarBorrador(chatId, { quote: m });
  };

  // A send that timed out may have gone out: the newest page again, so the user sees whether it is there.
  const releer = () => {
    api
      .get(`/whatsapp/chats/${chatId}/mensajes`, { params: { limit: POR_PAGINA } })
      .then(({ data }) => {
        irAlFondoYa();
        sumar(data.items);
      })
      .catch((e) => setError(motivo(e, 'No se pudieron traer los mensajes.')));
  };

  const botonVolver = esTelefono && (
    <button type="button" className={styles.volver} aria-label="Volver a los chats" onClick={onVolver}>
      <ArrowLeft size={18} aria-hidden="true" />
    </button>
  );

  if (error && !detalle) {
    return (
      <section className={styles.conversacion} aria-label="Conversación">
        {esTelefono && <header className={styles.convCabecera}>{botonVolver}</header>}
        <p className={styles.error} role="alert">
          {error}
        </p>
      </section>
    );
  }
  const chat = detalle?.chat;
  const estado = chat && (ESTADOS[chat.estado] || ESTADOS.pendiente);
  const puedeResponder = detalle?.puede_responder === true;
  const porOtraLinea = detalle?.prestamo?.otra_linea === true; // this chat's messages are not in that line: no edit, no quote
  const ultimoVisto = mensajes.length > 0 ? Math.max(...mensajes.map((m) => m.id)) : null;
  const infoMensaje = info != null && mensajes.find((m) => m.id === info); // the live one: its times arrive while open
  return (
    <>
      <section className={styles.conversacion} aria-label="Conversación">
        {(chat || esTelefono) && (
          <header className={styles.convCabecera}>
            {botonVolver}
            {chat && (
              <>
                <span className={styles.avatar} aria-hidden="true">
                  {iniciales(chat) || <User size={16} />}
                </span>
                <div className={styles.convDatos}>
                  <h2 className={styles.convTitulo}>
                    {chat.cliente && chat.nombre ? `${chat.nombre} · ${chat.cliente}` : titulo(chat)}
                  </h2>
                  <div className={styles.convSub}>
                    <span className={styles.numero}>{telefono(chat.telefono)}</span>
                    <span className={styles.chipLinea}>
                      <Smartphone size={12} aria-hidden="true" /> {chat.linea}
                    </span>
                    <span className={`${styles.chip} ${styles[`tono_${estado.tono}`]}`}>
                      {chat.volvio_a_escribir ? 'Volvió a escribir' : estado.texto}
                    </span>
                  </div>
                </div>
                <PasarAMiWhatsapp
                  chatId={chatId}
                  linea={chat.linea}
                  derivar={detalle.derivar}
                  esTelefono={esTelefono}
                  onDerivado={derivado}
                  onIncierto={recargar}
                />
                <button
                  type="button"
                  className={styles.noLeido}
                  aria-label="Marcar como no leído"
                  title="Marcar como no leído"
                  disabled={marcando}
                  onClick={noLeido}
                >
                  <CircleDot size={18} aria-hidden="true" />
                </button>
                {!esTelefono && (
                  <button
                    type="button"
                    className={styles.verCliente}
                    aria-label="Ver cliente"
                    aria-controls={panelId}
                    aria-expanded={panelAbierto}
                    onClick={() => setPanelAbierto(true)}
                  >
                    <PanelRightOpen size={18} aria-hidden="true" />
                  </button>
                )}
                {detalle.puede_responder && <CierreChat chat={chat} ultimoVisto={ultimoVisto} onCambio={recargar} />}
              </>
            )}
          </header>
        )}
        {chat && <BannerDerivacion derivacion={detalle.derivacion} ahora={ahora} />}
        {/* My folder and the flags of this chat (owner L6-L7), when folders are available. */}
        {chat && organizacion && (
          <OrganizarChat
            chatId={chatId}
            carpetas={organizacion.carpetas}
            etiquetas={organizacion.etiquetas}
            onCambio={onCambio}
            onEtiqueta={organizacion.onEtiqueta}
            onOrganizar={organizacion.onOrganizar}
          />
        )}
        {chat && esTelefono && (
          <button type="button" className={styles.barraCliente} aria-haspopup="dialog" aria-controls={panelId} onClick={() => setPanelAbierto(true)}>
            <Building2 size={14} aria-hidden="true" />
            <span className={styles.barraTexto}>
              {chat.cust_id
                ? [chat.cliente || `Cliente ${chat.cust_id}`, chat.vendedor?.nombre].filter(Boolean).join(' · ')
                : 'Sin cliente vinculado'}
            </span>
            <span className={`${styles.chip} ${styles[`tono_${estado.tono}`]}`}>{estado.texto}</span>
            <ChevronUp size={16} aria-hidden="true" />
          </button>
        )}
        <div
          className={styles.hilo}
          ref={hilo}
          aria-live="polite"
          onScroll={alDesplazar}
          // A photo that finishes loading grows the thread: whoever was at the bottom stays there.
          onLoadCapture={() => enElFondo.current && irAlFondo(hilo.current)}
        >
          {hayMas && (
            <button type="button" className={styles.anteriores} onClick={anteriores} disabled={cargando}>
              {cargando ? 'Cargando…' : 'Ver mensajes anteriores'}
            </button>
          )}
          {!cargando && mensajes.length === 0 && <p className={styles.vacio}>Este chat no tiene mensajes guardados</p>}
          {mensajes.map((m, i) => (
            <Fragment key={m.id}>
              {(i === 0 || claveDia(mensajes[i - 1].ts) !== claveDia(m.ts)) && (
                <div className={styles.dia}>
                  <span>{dia(m.ts, reloj)}</span>
                </div>
              )}
              <Burbuja
                m={m}
                entra={entrantes.has(m.id)}
                onEditar={puedeResponder && !porOtraLinea && !guardando && Date.parse(m.editable_hasta) > reloj.getTime() ? setEdicion : null}
                onCitar={puedeResponder && !porOtraLinea && !guardando ? citar : null}
                onReenviar={puedeResponder && !esTarjeta(m) ? setReenviar : null}
                onInfo={(elegido) => setInfo(elegido.id)}
              />
            </Fragment>
          ))}
          {error && detalle && (
            <p className={styles.error} role="alert">
              {error}
            </p>
          )}
        </div>
        {nuevos > 0 && (
          <div className={styles.nuevosAncla}>
            <button type="button" className={styles.nuevos} onClick={irAlFondoYa}>
              <ArrowDown size={14} aria-hidden="true" /> {nuevos === 1 ? '1 mensaje nuevo' : `${nuevos} mensajes nuevos`}
            </button>
          </div>
        )}
        {puedeResponder && edicion && (
          <EditarMensaje
            key={edicion.id}
            chatId={chatId}
            nombre={detalle?.chat?.nombre}
            cliente={detalle?.chat?.cliente}
            mensaje={edicion}
            esTelefono={!conTeclado}
            guardando={guardando}
            onGuardando={setGuardando}
            onCerrar={() => setEdicion(null)}
            onEditado={editado}
            onIncierto={releer}
          />
        )}
        {puedeResponder && detalle.prestamo && <CoverNote loan={detalle.prestamo} />}
        {detalle &&
          (puedeResponder ? (
            <Redactor
              key={chatId}
              chatId={chatId}
              cita={cita}
              esTelefono={!conTeclado}
              vendedorAjeno={detalle.cliente_de_otro_vendedor || null}
              nombre={detalle.chat?.nombre}
              cliente={detalle.chat?.cliente}
              maxMb={detalle.adjunto_max_mb ?? undefined}
              onQuitarCita={(id) => cambiarBorrador(chatId, ({ quote }) => (quote?.id === id ? { quote: null } : {}))}
              onEnviado={enviado}
              onIncierto={releer}
              enPausa={edicion != null}
            />
          ) : (
            <footer className={styles.redactor}>
              <p className={styles.redactorNota}>
                <Lock size={12} aria-hidden="true" /> {detalle.prestamo ? lentNote(detalle.prestamo) : 'No podés responder desde esta línea.'}
              </p>
            </footer>
          ))}
      </section>
      {infoMensaje && <InfoMensaje mensaje={infoMensaje} onCerrar={() => setInfo(null)} />}
      {reenviar && (
        <Reenviar
          mensaje={reenviar}
          onCerrar={(huboEnvios) => {
            setReenviar(null);
            if (huboEnvios) onCambio();
          }}
        />
      )}
      {esTelefono && panelAbierto && <div className={styles.fondo} aria-hidden="true" onClick={() => setPanelAbierto(false)} />}
      {detalle && (
        <ClientePanel
          id={panelId}
          hoja={esTelefono}
          detalle={detalle}
          abierto={panelAbierto}
          onCerrar={() => setPanelAbierto(false)}
          onCambio={recargar}
          onRevisar={recargarDetalle}
          onElegir={onElegir}
          ahora={ahora}
        />
      )}
    </>
  );
}
