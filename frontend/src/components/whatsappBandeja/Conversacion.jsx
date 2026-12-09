import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { ArrowLeft, Ban, Building2, Check, CheckCheck, ChevronUp, Clock, Lock, PanelRightOpen, Paperclip, Pencil, Send, Smartphone, User } from 'lucide-react';
import api from '../../services/api';
import useIsPhone from '../../hooks/useIsPhone';
import ClientePanel from './ClientePanel';
import TextoConEnlaces from './TextoConEnlaces';
import MediaMensaje from './MediaMensaje';
import PasarAMiWhatsapp, { BannerDerivacion } from './Derivar';
import { ESTADOS, claveDia, dia, hora, iniciales, motivo, telefono, titulo } from './formato';
import styles from './WhatsappBandeja.module.css';

const POR_PAGINA = 50;

function Tilde({ ack }) {
  // WAHA ack of our messages: 0 pending, 1 sent, 2 delivered, 3 read, 4 played.
  if (ack == null) return null;
  if (ack <= 0) return <Clock size={13} aria-label="Pendiente" className={styles.tilde} />;
  if (ack === 1) return <Check size={14} aria-label="Enviado" className={styles.tilde} />;
  return <CheckCheck size={14} aria-label={ack >= 3 ? 'Leído' : 'Entregado'} className={`${styles.tilde} ${ack >= 3 ? styles.tildeLeido : ''}`} />;
}

function Burbuja({ m }) {
  return (
    <div className={`${styles.burbuja} ${m.de_mi ? styles.burbujaYo : ''}`}>
      {m.cita && (
        <div className={styles.cita}>
          <span className={styles.citaQuien}>{m.cita.de_mi == null ? 'Mensaje citado' : m.cita.de_mi ? 'Vos' : 'Cliente'}</span>
          <span className={styles.citaTexto}>{m.cita.texto ?? 'Mensaje no disponible'}</span>
        </div>
      )}
      {m.eliminado ? (
        <p className={styles.eliminado}>
          <Ban size={14} aria-hidden="true" /> Mensaje eliminado
        </p>
      ) : (
        <>
          {m.tiene_media && <MediaMensaje m={m} />}
          {m.texto && (
            <p className={styles.texto}>
              <TextoConEnlaces texto={m.texto} />
            </p>
          )}
        </>
      )}
      <span className={styles.pie}>
        {m.editado && !m.eliminado && (
          <span className={styles.editado}>
            <Pencil size={11} aria-hidden="true" /> editado
          </span>
        )}
        <time dateTime={m.ts}>{hora(m.ts)}</time>
        {m.de_mi && <Tilde ack={m.ack} />}
      </span>
    </div>
  );
}

/**
 * One chat of the WhatsApp inbox (artboard 01, center pane): header, the stored messages oldest first with day rules,
 * quotes, media cards, edited and deleted marks and our ticks, older pages on demand, and the reply box shown disabled
 * until sending from Pricing ships.
 */
export default function Conversacion({ chatId, ahora, onCambio, onElegir, onVolver }) {
  const esTelefono = useIsPhone();
  const [detalle, setDetalle] = useState(null);
  const [panelAbierto, setPanelAbierto] = useState(false);
  const panelId = useId();
  const [mensajes, setMensajes] = useState([]);
  const [hayMas, setHayMas] = useState(false);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState(null);
  const hilo = useRef(null);
  const ancla = useRef(null); // the scroll height before prepending older messages

  useEffect(() => {
    let vigente = true;
    setCargando(true);
    setError(null);
    setDetalle(null);
    setMensajes([]);
    Promise.all([
      api.get(`/whatsapp/chats/${chatId}`),
      api.get(`/whatsapp/chats/${chatId}/mensajes`, { params: { limit: POR_PAGINA } }),
    ])
      .then(([d, m]) => {
        if (!vigente) return;
        ancla.current = null;
        setDetalle(d.data);
        setMensajes(m.data.items);
        setHayMas(m.data.hay_mas);
      })
      .catch((e) => vigente && setError(motivo(e, 'No se pudo abrir el chat.')))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [chatId]);

  useLayoutEffect(() => {
    const el = hilo.current;
    if (!el) return;
    // First page: to the newest message. Older pages: keep the message that was on top in place.
    el.scrollTop = ancla.current == null ? el.scrollHeight : el.scrollHeight - ancla.current;
  }, [mensajes]);

  // After a link, unlink, state or contact change in the panel: the chat again (state, customer, contacts) and the list.
  const recargar = () => {
    api
      .get(`/whatsapp/chats/${chatId}`)
      .then(({ data }) => setDetalle(data))
      .catch((e) => setError(motivo(e, 'No se pudo actualizar el chat.')));
    onCambio();
  };

  // A hand-off (W5): the banner now, its message at the end of the thread when stored, then the list again.
  const derivado = ({ derivacion, mensaje }) => {
    setDetalle((actual) => (actual ? { ...actual, derivacion } : actual));
    if (mensaje) {
      ancla.current = null;
      setMensajes((actuales) => [...actuales.filter((x) => x.id !== mensaje.id), mensaje]);
    }
    onCambio();
  };

  const anteriores = () => {
    setCargando(true);
    api
      .get(`/whatsapp/chats/${chatId}/mensajes`, { params: { limit: POR_PAGINA, antes_de: mensajes[0].id } })
      .then(({ data }) => {
        ancla.current = hilo.current ? hilo.current.scrollHeight - hilo.current.scrollTop : 0;
        setMensajes((actuales) => [...data.items, ...actuales]);
        setHayMas(data.hay_mas);
      })
      .catch((e) => setError(motivo(e, 'No se pudieron traer los mensajes anteriores.')))
      .finally(() => setCargando(false));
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
              </>
            )}
          </header>
        )}
        {chat && <BannerDerivacion derivacion={detalle.derivacion} ahora={ahora} />}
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
        <div className={styles.hilo} ref={hilo} aria-live="polite">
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
                  <span>{dia(m.ts, ahora)}</span>
                </div>
              )}
              <Burbuja m={m} />
            </Fragment>
          ))}
          {error && detalle && (
            <p className={styles.error} role="alert">
              {error}
            </p>
          )}
        </div>
        <footer className={styles.redactor}>
          <div className={styles.redactorFila}>
            <button type="button" className={styles.adjuntar} disabled aria-label="Adjuntar archivo">
              <Paperclip size={18} aria-hidden="true" />
            </button>
            <textarea
              className={styles.caja}
              rows={2}
              disabled
              aria-label="Responder"
              placeholder="Escribí una respuesta…"
            />
            <button type="button" className={styles.enviar} disabled aria-label="Enviar">
              <Send size={18} aria-hidden="true" />
            </button>
          </div>
          <p className={styles.redactorNota}>
            <Lock size={12} aria-hidden="true" /> Responder desde Pricing se habilita en la próxima entrega. Por ahora la
            conversación es de solo lectura.
          </p>
        </footer>
      </section>
      {esTelefono && panelAbierto && <div className={styles.fondo} aria-hidden="true" onClick={() => setPanelAbierto(false)} />}
      {detalle && (
        <ClientePanel
          id={panelId}
          hoja={esTelefono}
          detalle={detalle}
          abierto={panelAbierto}
          onCerrar={() => setPanelAbierto(false)}
          onCambio={recargar}
          onElegir={onElegir}
          ahora={ahora}
        />
      )}
    </>
  );
}
