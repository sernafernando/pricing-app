import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Download, ExternalLink, FileText, Image, MapPin, Maximize2, Minimize2, Play, Volume2, X } from 'lucide-react';
import api from '../../services/api';
import { nombreMedia, tamano } from './formato';
import styles from './WhatsappBandeja.module.css';

// A thumbnail that fails for these reasons has no way to come back: the card says why instead of offering a download.
const SIN_ARCHIVO = new Set([410, 413]);
const ICONOS = { image: Image, video: Play, sticker: Image, audio: Volume2, ptt: Volume2, voice: Volume2, location: MapPin };
// What the endpoint answers when the file cannot be brought (its body is a Blob here, so the reason goes by status).
const MOTIVOS = {
  410: 'Ya no disponible en WhatsApp',
  413: 'Archivo demasiado grande para Pricing',
  404: 'Archivo no encontrado',
};

const esImagen = (m) => m.tipo === 'image' || m.tipo === 'sticker' || (m.media_tipo ?? '').startsWith('image/');
const esVideo = (m) => m.tipo === 'video' || (m.media_tipo ?? '').startsWith('video/');
const esAudio = (m) => ['audio', 'ptt', 'voice'].includes(m.tipo) || (m.media_tipo ?? '').startsWith('audio/');
// Opened in a new tab only when the browser shows it; anything else is a download.
const seAbre = (m) => esImagen(m) || esVideo(m) || (m.media_tipo ?? '').split(';')[0] === 'application/pdf';

/** The download name the server gives (Content-Disposition), the same extension rules as the backend. */
function nombreDe(headers, id) {
  const disposicion = headers?.['content-disposition'] ?? '';
  const m = disposicion.match(/filename\*=utf-8''([^;]+)/i) || disposicion.match(/filename="?([^";]+)"?/i);
  return m ? decodeURIComponent(m[1]) : `whatsapp-${id}`;
}

/** The file (or its thumbnail) of message `id` as an object URL, fetched with the session (`GET .../media`). */
function useArchivo(id, { miniatura = false, activo = true } = {}) {
  const [estado, setEstado] = useState({ url: null, nombre: null, error: null, status: null, cargando: activo });
  useEffect(() => {
    if (!activo) return undefined;
    let vigente = true;
    let url = null;
    setEstado({ url: null, nombre: null, error: null, status: null, cargando: true });
    api
      .get(`/whatsapp/mensajes/${id}/media`, { params: miniatura ? { miniatura: true } : undefined, responseType: 'blob' })
      .then(({ data, headers }) => {
        url = URL.createObjectURL(data);
        if (vigente) setEstado({ url, nombre: nombreDe(headers, id), error: null, status: null, cargando: false });
        else URL.revokeObjectURL(url);
      })
      .catch((e) => {
        const status = e?.response?.status ?? null;
        if (vigente) setEstado({ url: null, nombre: null, error: MOTIVOS[status] ?? 'No se pudo cargar el archivo', status, cargando: false });
      });
    return () => {
      vigente = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [id, miniatura, activo]);
  return estado;
}

/** Keep Tab inside the dialog: from the last control back to the first, and the reverse with Shift+Tab. */
function atrapar(e, caja) {
  const controles = [...caja.querySelectorAll('button:not([disabled]), a[href]')];
  if (!controles.length) return;
  const primero = controles[0];
  const ultimo = controles.at(-1);
  if (e.shiftKey && (document.activeElement === primero || document.activeElement === caja)) {
    e.preventDefault();
    ultimo.focus();
  } else if (!e.shiftKey && document.activeElement === ultimo) {
    e.preventDefault();
    primero.focus();
  }
}

/** The full photo over the page: zoom, download, open in a new tab; Escape or the X closes it. */
function Visor({ m, onCerrar }) {
  const { url, nombre, error, cargando } = useArchivo(m.id);
  const [zoom, setZoom] = useState(false);
  const caja = useRef(null);
  useEffect(() => {
    caja.current?.focus();
  }, []);
  // On document.body: an ancestor of the thread (transform/overflow) would otherwise trap a fixed overlay.
  return createPortal(
    <div
      className={styles.visor}
      role="dialog"
      aria-modal="true"
      aria-label="Imagen"
      tabIndex={-1}
      ref={caja}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          onCerrar();
        } else if (e.key === 'Tab') {
          atrapar(e, caja.current);
        }
      }}
    >
      <div className={styles.visorBarra}>
        <button type="button" aria-label={zoom ? 'Ajustar a la pantalla' : 'Ver en tamaño real'} onClick={() => setZoom((z) => !z)} disabled={!url}>
          {zoom ? <Minimize2 size={18} aria-hidden="true" /> : <Maximize2 size={18} aria-hidden="true" />}
        </button>
        {url && (
          <>
            <a href={url} download={nombre} aria-label="Descargar">
              <Download size={18} aria-hidden="true" />
            </a>
            <a href={url} target="_blank" rel="noopener noreferrer" aria-label="Abrir en otra pestaña">
              <ExternalLink size={18} aria-hidden="true" />
            </a>
          </>
        )}
        <button type="button" aria-label="Cerrar imagen" onClick={onCerrar}>
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <div className={`${styles.visorLienzo} ${zoom ? styles.visorZoom : ''}`} onClick={(e) => e.target === e.currentTarget && onCerrar()}>
        {cargando && <p className={styles.visorNota}>Cargando…</p>}
        {error && (
          <p className={styles.visorNota} role="alert">
            {error}
          </p>
        )}
        {url && <img src={url} alt={m.texto || 'Imagen del chat'} onClick={() => setZoom((z) => !z)} />}
      </div>
    </div>,
    document.body,
  );
}

function Miniatura({ m }) {
  const { url, error, status } = useArchivo(m.id, { miniatura: true });
  const [abierta, setAbierta] = useState(false);
  const boton = useRef(null);
  const cerrar = () => {
    setAbierta(false);
    boton.current?.focus(); // back to the thumbnail that opened it
  };
  if (error && SIN_ARCHIVO.has(status)) return <Tarjeta m={m} error={error} />;
  if (error) return <Documento m={m} />; // no thumbnail for this image type (or it failed): it can still be downloaded
  return (
    <>
      <button ref={boton} type="button" className={styles.miniatura} aria-label={`Ver ${nombreMedia(m.tipo, m.media_tipo).toLowerCase()}`} onClick={() => setAbierta(true)}>
        {url ? <img src={url} alt="" /> : <Image size={28} aria-hidden="true" />}
      </button>
      {abierta && <Visor m={m} onCerrar={cerrar} />}
    </>
  );
}

/** Video and audio play in place once asked (the file is brought then, not with the thread). */
function Reproductor({ m }) {
  const [pedido, setPedido] = useState(false);
  const { url, error, cargando } = useArchivo(m.id, { activo: pedido });
  if (!pedido || error) {
    return (
      <Tarjeta m={m} error={error}>
        {!error && (
          <button type="button" className={styles.mediaBoton} onClick={() => setPedido(true)}>
            <Play size={14} aria-hidden="true" /> Reproducir
          </button>
        )}
      </Tarjeta>
    );
  }
  if (cargando || !url) return <Tarjeta m={m} nota="Cargando…" />;
  return esVideo(m) ? (
    <video className={styles.video} src={url} controls autoPlay aria-label="Video del chat" />
  ) : (
    <audio className={styles.audio} src={url} controls autoPlay aria-label="Audio del chat" />
  );
}

/** A document: open (PDF, in a new tab) or download; the file is brought on the first click. */
function Documento({ m }) {
  const [pedido, setPedido] = useState(false); // once asked, the file stays loaded (and its URL alive)
  const [accion, setAccion] = useState(null); // what to do when it arrives: 'abrir' | 'descargar'
  const { url, nombre, error } = useArchivo(m.id, { activo: pedido });
  const pedir = (que) => {
    setAccion(que);
    setPedido(true);
  };
  const enlace = useRef(null);
  useEffect(() => {
    if (!url || !accion) return;
    if (accion === 'abrir') window.open(url, '_blank', 'noopener,noreferrer');
    else enlace.current?.click();
    setAccion(null);
  }, [url, accion]);
  return (
    <Tarjeta m={m} error={error} nota={accion && !url ? 'Cargando…' : null}>
      {!error && (
        <span className={styles.mediaAcciones}>
          {seAbre(m) && (
            <button type="button" className={styles.mediaBoton} onClick={() => (url ? window.open(url, '_blank', 'noopener,noreferrer') : pedir('abrir'))}>
              <ExternalLink size={14} aria-hidden="true" /> Abrir
            </button>
          )}
          <button type="button" className={styles.mediaBoton} onClick={() => (url ? enlace.current?.click() : pedir('descargar'))}>
            <Download size={14} aria-hidden="true" /> Descargar
          </button>
          {url && <a ref={enlace} href={url} download={nombre} hidden aria-hidden="true" tabIndex={-1} />}
        </span>
      )}
    </Tarjeta>
  );
}

function Tarjeta({ m, error, nota, children }) {
  const Icono = ICONOS[m.tipo] || FileText;
  const detalle = error || nota || tamano(m.media_bytes);
  return (
    <span className={styles.media}>
      <span className={styles.mediaIcono} aria-hidden="true">
        <Icono size={18} />
      </span>
      <span className={styles.mediaCuerpo}>
        <span className={styles.mediaNombre}>{nombreMedia(m.tipo, m.media_tipo)}</span>
        {detalle && <span className={error ? styles.mediaError : styles.mediaDetalle}>{detalle}</span>}
        {children}
      </span>
    </span>
  );
}

/**
 * A message's photo, video, audio or document (WAHA bandeja B3b, owner L-owner-0412-1): photos and stickers show a
 * thumbnail that opens the full image; video and audio play in place; documents open (PDF) or download. When
 * WhatsApp no longer has the file, the card says so.
 */
export default function MediaMensaje({ m }) {
  if (m.tipo === 'location' || m.tipo === 'vcard') return <Tarjeta m={m} />;
  if (esImagen(m)) return <Miniatura m={m} />;
  if (esVideo(m) || esAudio(m)) return <Reproductor m={m} />;
  return <Documento m={m} />;
}
