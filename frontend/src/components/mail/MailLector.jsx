import { Inbox, Reply, Send, X } from 'lucide-react';
import MailCuerpo from './MailCuerpo';
import VincularMail from './VincularMail';
import CuentaTag from './CuentaTag';
import { fechaMail, iniciales } from './formato';
import styles from './Mail.module.css';

// One open mail: header with its actions, the new text first (or the sanitized original), attachments and thread.
// Reusable outside the Mail page (the floating dock): the caller owns fetching and decides what reply/close do.
export default function MailLector({ mensaje, puedeResponder, onResponder, onCerrar, onVinculado, onAbrir, onBajar }) {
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

      <MailCuerpo mensaje={mensaje} onBajar={onBajar} />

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
