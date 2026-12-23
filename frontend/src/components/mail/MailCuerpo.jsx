import { useEffect, useState } from 'react';
import { FileText } from 'lucide-react';
import { sanitizeHtml } from '../../utils/sanitizeHtml';
import styles from './Mail.module.css';

// Mail layout tags on top of the shared allowlist; images stay out (remote images track the reader).
const TAGS_MAIL = ['div', 'span', 'table', 'thead', 'tbody', 'tr', 'td', 'th', 'h1', 'h2', 'h3', 'h4', 'blockquote', 'pre', 'code', 'hr'];

const tamano = (bytes) => (bytes ? `${Math.max(1, Math.round(bytes / 1024))} KB` : null);

// What a mail says: the new text first (the quoted text or the sanitized original behind a button) and its attachments.
// `conCitado`: a text-only mail shows its quoted text too on "Ver original"; the plain reader never did.
export default function MailCuerpo({ mensaje, onBajar, conCitado = false }) {
  const [original, setOriginal] = useState(false);
  useEffect(() => setOriginal(false), [mensaje.id]);
  return (
    <div className={styles.lectorCuerpo}>
      {original && mensaje.html ? (
        <div
          data-testid="mail-html"
          className={styles.html}
          // Third-party HTML: DOMPurify allowlist, no scripts, styles or images.
          dangerouslySetInnerHTML={{ __html: sanitizeHtml(mensaje.html, { extraTags: TAGS_MAIL }) }}
        />
      ) : (
        <pre className={styles.texto}>{(!(original && conCitado) && mensaje.texto_visible) || mensaje.texto || ''}</pre>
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
  );
}
