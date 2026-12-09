import { Building2, Clock, FileText, Image, Link2, MapPin, Search, User, UserCheck, Volume2 } from 'lucide-react';
import { ESTADOS, FUENTES, cuando, espera, iniciales, nombreMedia, telefono, titulo } from './formato';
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
  const Icono = ultimo.tiene_media ? ICONOS_MEDIA[ultimo.tipo] || FileText : null;
  return (
    <>
      {ultimo.de_mi && <span className={styles.vistaYo}>Vos: </span>}
      {Icono && <Icono size={14} aria-hidden="true" className={styles.vistaIcono} />}
      {ultimo.texto || (ultimo.tiene_media ? nombreMedia(ultimo.tipo) : '')}
    </>
  );
}

function Fila({ chat, elegido, onElegir, ahora, conLinea }) {
  const estado = ESTADOS[chat.estado] || ESTADOS.pendiente;
  const subtitulo = [chat.cliente && chat.nombre, telefono(chat.telefono)].filter(Boolean).join(' · ');
  const ini = iniciales(chat);
  return (
    <li>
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
          <span className={styles.vista}>
            <Vista ultimo={chat.ultimo} />
          </span>
          <span className={styles.chips}>
            <span className={`${styles.chip} ${styles[`tono_${estado.tono}`]}`}>
              {chat.volvio_a_escribir ? 'Volvió a escribir' : estado.texto}
            </span>
            {chat.sin_responder_desde && (
              <span className={`${styles.chip} ${styles.tono_peligro}`} title="Esperando respuesta">
                {espera(chat.sin_responder_desde, ahora)}
              </span>
            )}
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
    </li>
  );
}

/**
 * The chat list of the WhatsApp inbox (artboard 01, left pane): line tabs, search, filters with their counts and one
 * row per chat (customer or WhatsApp name, last message, state, waiting time, effective vendedor).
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
        </div>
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
            <Fila key={c.chat_id} chat={c} elegido={c.chat_id === elegido} onElegir={onElegir} ahora={ahora} conLinea={lineas.length > 1 && linea == null} />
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
