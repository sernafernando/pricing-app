import { useEffect, useState } from 'react';
import { FileText, Inbox, Reply, Send, X } from 'lucide-react';
import { sanitizeHtml } from '../../utils/sanitizeHtml';
import VincularMail from './VincularMail';
import CuentaTag from './CuentaTag';
import { fechaMail } from './formato';
import styles from './Mail.module.css';

// Mail layout tags on top of the shared allowlist; images stay out (remote images track the reader).
const TAGS_MAIL = ['div', 'span', 'table', 'thead', 'tbody', 'tr', 'td', 'th', 'h1', 'h2', 'h3', 'h4', 'blockquote', 'pre', 'code', 'hr'];

const iniciales = (texto) =>
  (texto || '?')
    .replace(/<.*>/, '')
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join('');

const tamano = (bytes) => (bytes ? `${Math.max(1, Math.round(bytes / 1024))} KB` : null);

// One open mail: header with its actions, the new text first (or the sanitized original), attachments and thread.
// Reusable outside the Mail page (the floating dock): the caller owns fetching and decides what reply/close do.
export default function MailLector({ mensaje, puedeResponder, onResponder, onCerrar, onVinculado, onAbrir, onBajar }) {
  const [original, setOriginal] = useState(false);
  useEffect(() => setOriginal(false), [mensaje.id]);

  const de = mensaje.de_nombre || mensaje.de;
  return (
    <article className={styles.lector} aria-label={mensaje.asunto || '(sin asunto)'}>
      <header className={styles.lectorCabecera}>
        <div className={styles.lectorTitulo}>
          <h2 className={styles.lectorAsunto}>{mensaje.asunto || '(sin asunto)'}</h2>
          <div className={styles.lectorAcciones}>
            {mensaje.vinculo ? <CuentaTag vinculo={mensaje.vinculo} /> : <VincularMail mensaje={mensaje} onVinculado={onVinculado} />}
            {puedeResponder && (
              <button type="button" className={styles.boton} onClick={onResponder}>
                <Reply size={14} /> Responder
              </button>
            )}
            {onCerrar && (
              <button type="button" className={styles.botonIconoFantasma} aria-label="Cerrar mail" onClick={onCerrar}>
                <X size={16} />
              </button>
            )}
          </div>
        </div>
        <div className={styles.remite}>
          <span className={styles.avatar} aria-hidden="true">
            {iniciales(de)}
          </span>
          <div className={styles.remiteTexto}>
            <div className={styles.remiteLinea}>
              De: <span className={styles.remiteNombre}>{de}</span>
              {mensaje.de_nombre && ` <${mensaje.de}>`}
            </div>
            <div className={styles.remiteLinea}>
              Para: {(mensaje.para || []).join(', ')}
              {mensaje.cc?.length > 0 && ` · CC: ${mensaje.cc.join(', ')}`} · {fechaMail(mensaje.fecha)}
            </div>
            {mensaje.bcc?.length > 0 && <div className={styles.remiteOcultos}>CCO: {mensaje.bcc.join(', ')}</div>}
          </div>
        </div>
      </header>

      <div className={styles.lectorCuerpo}>
        {original && mensaje.html ? (
          <div
            data-testid="mail-html"
            className={styles.html}
            // Third-party HTML: DOMPurify allowlist, no scripts, styles or images.
            dangerouslySetInnerHTML={{ __html: sanitizeHtml(mensaje.html, { extraTags: TAGS_MAIL }) }}
          />
        ) : (
          <pre className={styles.texto}>{mensaje.texto_visible || mensaje.texto || ''}</pre>
        )}
        {(mensaje.html || mensaje.texto !== mensaje.texto_visible) && (
          <button type="button" className={styles.botonFantasma} onClick={() => setOriginal(!original)}>
            {original ? 'Ver solo el texto nuevo' : 'Ver original'}
          </button>
        )}
        {mensaje.adjuntos?.length > 0 && (
          <div className={styles.adjuntos}>
            {mensaje.adjuntos.map((a) => (
              <button key={a.indice} type="button" className={styles.adjunto} onClick={() => onBajar(a)}>
                <FileText size={16} /> {a.nombre || `adjunto ${a.indice + 1}`}
                {tamano(a.tamano) && <span className={styles.fecha}>{tamano(a.tamano)}</span>}
              </button>
            ))}
          </div>
        )}
      </div>

      {mensaje.hilo?.length > 1 && (
        <div className={styles.hilo}>
          <h3 className={styles.hiloTitulo}>Conversación · {mensaje.hilo.length}</h3>
          {mensaje.hilo.map((h) => (
            <button
              key={h.id}
              type="button"
              className={`${styles.hiloFila} ${h.id === mensaje.id ? styles.hiloActual : ''}`}
              onClick={() => onAbrir(h.id)}
            >
              {h.entrante ? <Inbox size={14} /> : <Send size={14} />}
              <span className={styles.hiloAsunto}>{h.asunto || '(sin asunto)'}</span>
              <span className={styles.fecha}>{fechaMail(h.fecha)}</span>
            </button>
          ))}
        </div>
      )}
    </article>
  );
}
