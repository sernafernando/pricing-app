import { Building2, Clock, FileText, Image, Link2, MapPin, Search, User, UserCheck, Volume2 } from 'lucide-react';
import { EtiquetaChip } from './Carpetas';
import { ESTADOS, FUENTES, cuando, esTarjeta, espera, etiquetaCierre, iniciales, nombreMedia, telefono, titulo } from './formato';
import { LentButton } from './lend/LendChats';
import { lentChip } from './lend/texts';
import styles from './WhatsappBandeja.module.css';

const FILTROS = [
  { key: 'mios', label: 'Míos', icono: UserCheck },
  { key: 'sin_responder', label: 'Sin responder', icono: Clock },
  { key: 'por_vincular', label: 'Por vincular', icono: Link2 },
  { key: 'internos', label: 'Internos', icono: Building2 },
];

const ICONOS_MEDIA = { image: Image, video: Image, sticker: Image, audio: Volume2, ptt: Volume2, voice: Volume2, location: MapPin };

function Vista({ ultimo }) {
  if (!ultimo) return <span className={styles.vistaVacia}>Sin mensajes guardados</span>;
  if (ultimo.eliminado) return <span className={styles.vistaVacia}>Mensaje eliminado</span>;
  const tarjeta = esTarjeta(ultimo);
  const Icono = tarjeta ? User : ultimo.tiene_media ? ICONOS_MEDIA[ultimo.tipo] || FileText : null;
  return (
    <>
      {ultimo.de_mi && <span className={styles.vistaYo}>Vos: </span>}
      {Icono && <Icono size={14} aria-hidden="true" className={styles.vistaIcono} />}
      {ultimo.texto || (ultimo.tiene_media || tarjeta ? nombreMedia(ultimo.tipo) : '')}
    </>
  );
}

/** My unread messages on a chat, or my "marcar como no leído" mark. The open chat shows none: it is being read. */
function SinLeer({ chat }) {
  const n = chat.unread ?? 0;
  if (!n && !chat.marked_unread) return null;
  const texto = !n
    ? 'Marcado como no leído'
    : n > 99
      ? 'Más de 99 mensajes sin leer'
      : n === 1
        ? '1 mensaje sin leer'
        : `${n} mensajes sin leer`;
  return (
    <span role="img" aria-label={texto} title={texto} className={`${styles.sinLeer} ${n ? '' : styles.sinLeerPunto}`}>
      {n > 99 ? '99+' : n || null}
    </span>
  );
}

function Fila({ chat, elegido, onElegir, ahora, conLinea, etiqueta, onEtiqueta }) {
  const estado = ESTADOS[chat.estado] || ESTADOS.pendiente;
  const subtitulo = [chat.cliente && chat.nombre, telefono(chat.telefono)].filter(Boolean).join(' · ');
  const ini = iniciales(chat);
  const etiquetas = chat.etiquetas ?? [];
  return (
    <li className={`${styles.filaItem} ${elegido ? styles.filaItemOn : ''}`}>
      <button
        type="button"
        className={`${styles.fila} ${elegido ? styles.filaOn : ''}`}
        aria-current={elegido ? 'true' : undefined}
        onClick={() => onElegir(chat.chat_id)}
      >
        <span className={styles.avatar} aria-hidden="true">
          {ini || <User size={16} />}
        </span>
        <span className={styles.filaCuerpo}>
          <span className={styles.filaArriba}>
            <span className={styles.filaTitulo}>{titulo(chat)}</span>
            <span className={styles.filaHora}>{cuando(chat.ultimo_mensaje, ahora)}</span>
          </span>
          <span className={styles.filaSub}>{chat.cliente || chat.nombre ? subtitulo : 'Sin nombre de contacto'}</span>
          <span className={styles.filaAbajo}>
            <span className={styles.vista}>
              <Vista ultimo={chat.ultimo} />
            </span>
            {!elegido && <SinLeer chat={chat} />}
          </span>
          <span className={styles.chips}>
            <span className={`${styles.chip} ${styles[`tono_${estado.tono}`]}`}>
              {chat.volvio_a_escribir ? 'Volvió a escribir' : estado.texto}
            </span>
            {chat.cierre && (
              <span className={`${styles.chip} ${styles.tono_neutro}`} title="Cerrado sin responder por WhatsApp">
                {etiquetaCierre(chat.cierre, chat.closed_by_system)}
              </span>
            )}
            {chat.sin_responder_desde && (
              <span className={`${styles.chip} ${styles.tono_peligro}`} title="Esperando respuesta">
                {espera(chat.sin_responder_desde, ahora)}
              </span>
            )}
            {chat.prestado && <span className={`${styles.chip} ${styles.tono_info}`}>{lentChip(chat)}</span>}
            {conLinea && <span className={styles.chipLinea}>{chat.linea}</span>}
          </span>
          <span className={styles.vendedor}>
            <User size={13} aria-hidden="true" />
            {chat.vendedor?.nombre ? (
              <>
                {chat.vendedor.nombre}
                {chat.vendedor.fuente && <span className={styles.fuente}>{FUENTES[chat.vendedor.fuente]}</span>}
              </>
            ) : (
              'Sin asignar'
            )}
          </span>
        </span>
      </button>
      {/* The chat's flags sit under the row, outside its button: each one filters the list by that flag (owner L7.2). */}
      {etiquetas.length > 0 && (
        <div className={styles.filaEtiquetas} role="group" aria-label={`Etiquetas de ${titulo(chat)}`}>
          {etiquetas.map((e) => (
            <EtiquetaChip
              key={e.id}
              etiqueta={e}
              activa={etiqueta === e.id}
              titulo={etiqueta === e.id ? 'Quitar el filtro' : `Ver los chats con ${e.nombre}`}
              onClick={() => onEtiqueta(etiqueta === e.id ? null : e.id)}
            />
          ))}
        </div>
      )}
    </li>
  );
}

/**
 * The chat list of the WhatsApp inbox (artboard 01, left pane): line tabs, search, filters with their counts, the flags
 * filter and one row per chat (customer or WhatsApp name, last message, state, waiting time, effective vendedor, its
 * flags). Below the desktop width `carpetaSelect` puts the folder select on top.
 */
export default function ChatLista({
  lineas,
  linea,
  onLinea,
  q,
  onQ,
  filtro,
  onFiltro,
  datos,
  cargando,
  error,
  elegido,
  onElegir,
  onMas,
  ahora,
  acciones = null,
  carpetaSelect = null,
  etiquetas = [],
  etiqueta = null,
  onEtiqueta,
}) {
  const conteos = datos?.conteos;
  const items = datos?.items ?? [];
  return (
    <section className={styles.lista} aria-label="Chats">
      <div className={styles.listaCabecera}>
        {lineas.length > 1 && (
          <div className={styles.lineas} role="tablist" aria-label="Líneas de WhatsApp">
            {[...lineas, { phone_id: null, linea: 'Todas' }].map((l) => (
              <button
                key={l.phone_id ?? 'todas'}
                type="button"
                role="tab"
                aria-selected={linea === l.phone_id}
                className={`${styles.linea} ${linea === l.phone_id ? styles.lineaOn : ''}`}
                onClick={() => onLinea(l.phone_id)}
              >
                {l.linea}
              </button>
            ))}
          </div>
        )}
        {carpetaSelect}
        <div className={styles.buscarFila}>
          <label className={styles.buscar}>
            <Search size={16} aria-hidden="true" />
            <input
              type="search"
              aria-label="Buscar por nombre, número, cliente o CUIT"
              placeholder="Nombre, número, cliente, CUIT"
              value={q}
              maxLength={100}
              onChange={(e) => onQ(e.target.value)}
            />
          </label>
          {acciones}
        </div>
        <div className={styles.filtros} role="group" aria-label="Filtros">
          {FILTROS.filter((f) => f.key !== 'mios' || conteos?.mios != null).map(({ key, label, icono }) => {
            const Icono = icono;
            return (
            <button
              key={key}
              type="button"
              aria-pressed={filtro === key}
              className={`${styles.filtro} ${filtro === key ? styles.filtroOn : ''}`}
              onClick={() => onFiltro(filtro === key ? null : key)}
            >
              <Icono size={14} aria-hidden="true" />
              {label}
              {conteos && <span className={styles.conteo}>{conteos[key] ?? 0}</span>}
            </button>
            );
          })}
          <LentButton />
        </div>
        {/* Flags filter the list whether or not a folder is chosen (owner L7.2); global flags first. */}
        {etiquetas.length > 0 && (
          <div className={styles.filtroEtiquetas} role="group" aria-label="Etiquetas">
            {etiquetas.map((e) => (
              <EtiquetaChip
                key={e.id}
                etiqueta={e}
                activa={etiqueta === e.id}
                titulo={e.global ? 'Etiqueta global: la ven todos' : 'Etiqueta personal: solo la ves vos'}
                onClick={() => onEtiqueta(etiqueta === e.id ? null : e.id)}
              />
            ))}
          </div>
        )}
      </div>
      <div className={styles.listaCuerpo}>
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
        {!error && datos && items.length === 0 && <p className={styles.vacio}>Ningún chat coincide</p>}
        <ul className={styles.filas}>
          {items.map((c) => (
            <Fila key={c.chat_id} chat={c} elegido={c.chat_id === elegido} onElegir={onElegir} ahora={ahora} conLinea={lineas.length > 1 && linea == null} etiqueta={etiqueta} onEtiqueta={onEtiqueta} />
          ))}
        </ul>
        {datos && items.length < datos.total && (
          <button type="button" className={styles.mas} onClick={onMas} disabled={cargando}>
            {cargando ? 'Cargando…' : `Ver más (${items.length} de ${datos.total})`}
          </button>
        )}
        {!datos && cargando && <p className={styles.vacio}>Cargando chats…</p>}
      </div>
      <p className={styles.nota}>
        Sin responder: el último mensaje es del cliente y pasó más de 1 h. Internos y descartados no cuentan.
      </p>
    </section>
  );
}
