import { useRef, useState } from 'react';
import { ArrowRight, FileText, History, Lock, Paperclip, Pencil, Trash2, X } from 'lucide-react';
import api from '../../services/api';
import { fechaHora, mensajeError } from '../ventasFueraPdf/formato';
import MentionTextarea from './MentionTextarea';
import { mentionedIds, splitMentions } from './mentions';
import { useDocumentMessages } from './useDocumentMessages';
import styles from './DocumentMessages.module.css';

// What the API takes (`services/document_messages`); it looks at the content again.
const EXTENSIONS = ['pdf', 'jpg', 'jpeg', 'png', 'webp', 'docx', 'xlsx', 'doc', 'xls'];
const MAX_FILES = 10;
const MAX_MB = 14; // all the files of a message together

const allowed = (file) => EXTENSIONS.includes(file.name.split('.').pop().toLowerCase());
const TOO_BIG = `Los archivos de un mensaje pesan hasta ${MAX_MB} MB en total.`;

const size = (bytes) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;

/** Images and PDFs open in a tab; the rest is downloaded. */
async function openAttachment({ id, filename, mime_type: type }) {
  const { data } = await api.get(`/document-messages/attachments/${id}`, { responseType: 'blob' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(data);
  if (type === 'application/pdf' || type.startsWith('image/')) link.target = '_blank';
  else link.download = filename;
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000); // the new tab is still reading it
}

/** An amount does not leave its `$` on another line. */
const together = (text) => text.replace(/\$ /g, '$\u00a0');

function Changes({ changes }) {
  return (
    <ul className={styles.changes}>
      {changes.map(({ label, before, after }) => (
        <li key={`${label}-${before}-${after}`}>
          <span className={styles.label}>{label}:</span> {before && <span className={styles.before}>{together(before)}</span>}
          {before && after && <ArrowRight size={12} role="img" aria-label="ahora" />}
          {after && <span className={styles.after}>{together(after)}</span>}
        </li>
      ))}
    </ul>
  );
}

function Event({ message }) {
  return (
    <li className={styles.event}>
      <History size={14} aria-hidden />
      <div className={styles.content}>
        <p className={styles.text}>{message.body}</p>
        {message.changes.length > 0 && <Changes changes={message.changes} />}
        <p className={styles.meta}>
          {message.author?.name ?? 'Pricing'} · {fechaHora(message.created_at)}
        </p>
      </div>
    </li>
  );
}

function Message({ message, chat }) {
  const [draft, setDraft] = useState(null); // text being edited
  const [deleting, setDeleting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const run = async (action, fallback) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(mensajeError(err, fallback));
    } finally {
      setBusy(false);
    }
  };
  const save = () =>
    run(async () => {
      const people = draft.includes('@') ? await chat.loadPeople() : [];
      await chat.edit(message.id, draft, mentionedIds(draft, people));
      setDraft(null);
    }, 'No se pudo guardar el mensaje.');
  const remove = () =>
    run(async () => {
      await chat.remove(message.id);
      setDeleting(false);
    }, 'No se pudo eliminar el mensaje.');

  return (
    <li className={styles.message}>
      <p className={styles.head}>
        <strong>{message.author?.name ?? 'Usuario eliminado'}</strong>
        <span className={styles.meta}>
          {fechaHora(message.created_at)}
          {message.edited_at && !message.deleted && <span title={fechaHora(message.edited_at)}> · editado</span>}
        </span>
        {message.mine && !message.deleted && draft === null && !deleting && (
          <span className={styles.actions}>
            <button type="button" className={styles.icon} onClick={() => setDraft(message.body)} aria-label="Editar mensaje">
              <Pencil size={14} aria-hidden />
            </button>
            <button type="button" className={styles.icon} onClick={() => setDeleting(true)} aria-label="Eliminar mensaje">
              <Trash2 size={14} aria-hidden />
            </button>
          </span>
        )}
      </p>
      {message.deleted && <p className={styles.deleted}>Mensaje eliminado</p>}
      {!message.deleted && draft === null && message.body && (
        <p className={styles.text}>
          {splitMentions(message.body, message.mentions).map(({ text, person }, index) =>
            person ? (
              <span key={index} className={styles.mention}>
                {text}
              </span>
            ) : (
              text
            ),
          )}
        </p>
      )}
      {draft !== null && (
        <>
          <MentionTextarea
            label="Editar el mensaje"
            value={draft}
            onChange={setDraft}
            people={chat.people}
            onNeedPeople={() => chat.loadPeople().catch(() => {})}
            onSubmit={save}
            disabled={busy}
            autoFocus
          />
          <div className={styles.buttons}>
            <button type="button" className="btn-tesla ghost sm" onClick={() => setDraft(null)} disabled={busy}>
              Cancelar
            </button>
            <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={save} disabled={busy}>
              Guardar
            </button>
          </div>
        </>
      )}
      {message.attachments.length > 0 && (
        <ul className={styles.files}>
          {message.attachments.map((file) => (
            <li key={file.id}>
              <button type="button" className={styles.file} onClick={() => run(() => openAttachment(file), 'No se pudo abrir el archivo.')}>
                <FileText size={14} aria-hidden />
                <span className={styles.filename}>{file.filename}</span>
                <span className={styles.meta}>{size(file.size_bytes)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {deleting && (
        <div className={styles.buttons} role="group" aria-label="Eliminar el mensaje">
          <span className={styles.ask}>¿Eliminar el mensaje{message.attachments.length > 0 ? ' y sus archivos' : ''}?</span>
          <button type="button" className="btn-tesla ghost sm" onClick={() => setDeleting(false)} disabled={busy}>
            No
          </button>
          <button
            type="button"
            className="btn-tesla outline-subtle-danger sm"
            onClick={remove}
            disabled={busy}
          >
            Eliminar
          </button>
        </div>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

function Composer({ chat }) {
  const [text, setText] = useState('');
  const [files, setFiles] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const picker = useRef(null);
  const empty = !text.trim() && files.length === 0;

  const add = (chosen) => {
    const wrong = chosen.filter((file) => !allowed(file));
    const next = [...files, ...chosen];
    if (wrong.length > 0) {
      setError(`${wrong.map((file) => `«${file.name}»`).join(', ')}: solo se adjuntan PDF, imágenes, Word o Excel.`);
    } else if (next.length > MAX_FILES) {
      setError(`Se adjuntan hasta ${MAX_FILES} archivos por mensaje.`);
    } else if (next.reduce((total, file) => total + file.size, 0) > MAX_MB * 1024 * 1024) {
      setError(TOO_BIG);
    } else {
      setError(null);
      setFiles(next);
    }
  };

  const send = async () => {
    if (empty || busy) return;
    setBusy(true);
    setError(null);
    try {
      const people = text.includes('@') ? await chat.loadPeople() : [];
      await chat.post(text, mentionedIds(text, people), files);
      setText('');
      setFiles([]);
    } catch (err) {
      const tooBig = err?.response?.status === 413; // the proxy's, which has no text of ours
      setError(tooBig ? TOO_BIG : mensajeError(err, 'No se pudo enviar el mensaje. Probá de nuevo.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={styles.composer}>
      <MentionTextarea
        label="Mensaje"
        value={text}
        onChange={setText}
        people={chat.people}
        onNeedPeople={() => chat.loadPeople().catch(() => {})}
        onSubmit={send}
        disabled={busy}
      />
      {files.length > 0 && (
        <ul className={styles.files} aria-label="Archivos para enviar">
          {files.map((file, index) => (
            <li key={`${file.name}-${index}`} className={styles.file}>
              <FileText size={14} aria-hidden />
              <span className={styles.filename}>{file.name}</span>
              <span className={styles.meta}>{size(file.size)}</span>
              <button
                type="button"
                className={styles.icon}
                onClick={() => setFiles(files.filter((_, i) => i !== index))}
                aria-label={`Quitar ${file.name}`}
                disabled={busy}
              >
                <X size={14} aria-hidden />
              </button>
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <div className={styles.buttons}>
        <button
          type="button"
          className="btn-tesla ghost sm"
          onClick={() => picker.current.click()}
          disabled={busy}
          title={`PDF, imágenes, Word o Excel · hasta ${MAX_FILES} archivos y ${MAX_MB} MB en total`}
        >
          <Paperclip size={14} aria-hidden /> Adjuntar
        </button>
        <input
          ref={picker}
          type="file"
          hidden
          multiple
          accept={EXTENSIONS.map((extension) => `.${extension}`).join(',')}
          aria-label="Archivos"
          onChange={(event) => {
            add([...event.target.files]);
            event.target.value = '';
          }}
        />
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={send} disabled={empty || busy}>
          {busy ? 'Enviando…' : 'Enviar'}
        </button>
      </div>
    </div>
  );
}

function Chat({ kind, documentId, version }) {
  const chat = useDocumentMessages(kind, documentId, version);
  const [older, setOlder] = useState({ busy: false, error: false });
  const { messages, hasMore, error } = chat;

  const loadOlder = async () => {
    setOlder({ busy: true, error: false });
    try {
      await chat.loadOlder();
      setOlder({ busy: false, error: false });
    } catch {
      setOlder({ busy: false, error: true });
    }
  };

  return (
    <section className={styles.chat} aria-label="Mensajes e historial">
      <h2>Mensajes e historial</h2>
      <p className={styles.internal}>
        <Lock size={12} aria-hidden /> Interno: no le llega al cliente ni se manda por mail.
      </p>
      <Composer chat={chat} />
      {error && (
        <p className={styles.error} role="alert">
          No se pudieron leer los mensajes.{' '}
          <button type="button" className="btn-tesla ghost sm" onClick={chat.refresh}>
            Reintentar
          </button>
        </p>
      )}
      {!messages && !error && <p className={styles.meta}>Cargando…</p>}
      {messages && (
        <ul className={styles.list} tabIndex={0} aria-label="Mensajes, del más nuevo al más viejo">
          {messages.map((message) =>
            message.kind === 'event' ? (
              <Event key={message.id} message={message} />
            ) : (
              <Message key={message.id} message={message} chat={chat} />
            ),
          )}
          {hasMore && (
            <li className={styles.more}>
              <button type="button" className="btn-tesla ghost sm" onClick={loadOlder} disabled={older.busy}>
                {older.busy ? 'Cargando…' : 'Ver anteriores'}
              </button>
              {older.error && <span className={styles.error}> No se pudieron leer.</span>}
            </li>
          )}
        </ul>
      )}
    </section>
  );
}

/**
 * The internal chat of a document with its automatic history, newest first (owner 23/12: "el chat que tiene odoo en cada
 * pedido"). Any screen can use it: `kind` is a document kind the API knows (`KINDS`, `services/document_messages`) and
 * `version` anything that changes when the document is saved.
 */
export default function DocumentMessages({ kind, documentId, version }) {
  return <Chat key={`${kind}-${documentId}`} kind={kind} documentId={documentId} version={version} />;
}
