import { useEffect, useId, useRef, useState } from 'react';
import { FileText, Send, X, Zap } from 'lucide-react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import { useAuthStore } from '../../store/authStore';
import { emptyDraft, useChatDrafts } from '../../store/whatsappDraftsStore';
import QuickReplyList from './quickReplies/QuickReplyList';
import QuickReplyManager from './quickReplies/QuickReplyManager';
import { search, slashQuery } from './quickReplies/quickReplies';
import quick from './quickReplies/QuickReplies.module.css';
import MissingData from '../textVariables/MissingData';
import NotRead from '../textVariables/NotRead';
import WithVariables from '../textVariables/WithVariables';
import useFilledText from '../textVariables/useFilledText';
import useVariables from '../textVariables/useVariables';
import { activeOption, allData, systemData, unanswered } from '../textVariables/variables';
import CompartirContacto from './CompartirContacto';
import MenuAdjuntar from './MenuAdjuntar';
import PreguntaAjeno from './PreguntaAjeno';
import { INCIERTO, envioIncierto, esTarjeta, motivo, nombreMedia, nuevoId } from './formato';
import styles from './WhatsappBandeja.module.css';

// The backend's limit when the chat does not say it (`adjunto_max_mb`, WHATSAPP_ADJUNTO_MAX_MB).
const MAX_MB = 14;
const grande = (mb) => `El archivo supera ${mb} MB y WhatsApp no lo envía desde acá.`;

const peso = (bytes) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);
const conArchivos = (dt) => dt?.types && [...dt.types].includes('Files');

/**
 * The reply box of a chat (W2): sends the text, and the quoted message if any, from the chat's own line through
 * `POST /whatsapp/chats/{id}/mensajes` (W1). It shows "Enviando…" / "Enviado" / the error; after an error the text
 * stays and "Reintentar" repeats the same attempt (same `client_id`). Editing the text or the quote starts a new
 * attempt. A send W1 calls uncertain (`envio_incierto`, or a 504) may have gone out: it says so and asks the thread again instead of offering a blind retry.
 * Enter sends on the computer (Shift+Enter: new line); on the phone Enter is a new line and the button sends.
 * A customer of another seller (owner L3): asks "¿Querés escribirle igual?" before the first send when the chat says
 * so (`vendedorAjeno`), or when W1 answers 409 `cliente_de_otro_vendedor`; "Escribir igual" sends the same
 * `client_id` with `confirmar_cliente_ajeno`, and later sends in this chat carry it without asking again.
 * A file (owner 22/12: "no se pueden adjuntar ni archivos ni documentos"): the clip, pasting or dropping it on the box
 * attaches one file; the text becomes its caption and it goes to `POST /whatsapp/chats/{id}/adjuntos` as multipart,
 * with the upload progress. Above `maxMb` (the backend's limit) it is refused before uploading.
 * The clip's menu also shares contacts of the line's phone (owner 28/12, `CompartirContacto`); what was being written
 * stays, and a quote goes with them.
 * Quick replies (owner 30/12): "/" at the start, or the button, puts one in the box; it never sends by itself. "{" offers
 * the variables, with or without a reply, and the panel beside the box changes them (`useFilledText`).
 * What is written stays with its chat (`whatsappDraftsStore`), and so does a send still on its way.
 * `enPausa`: a sent message is being edited in its place (`EditarMensaje`); hidden, it keeps what was being written.
 */
export default function Redactor({ chatId, cita, esTelefono, vendedorAjeno, onQuitarCita, onEnviado, onIncierto, maxMb = MAX_MB, enPausa = false, nombre, cliente }) {
  const borrador = useChatDrafts((s) => s.of(chatId));
  const { file: archivo, status: estado, notice: aviso, canRetry: reintentable, question: pregunta, progress: progreso } = borrador;
  const { of, change, report } = useChatDrafts.getState();
  const guardar = (cambio) => change(chatId, cambio);
  const [confirmado, setConfirmado] = useState(false); // until the chat is opened again
  const [arrastrando, setArrastrando] = useState(false);
  const [compartiendo, setCompartiendo] = useState(false);
  const selector = useRef(null);
  // Quick replies: "/" at the start of the box, or the button (which has its own search).
  const [replies, setReplies] = useState([]);
  const [unread, setUnread] = useState(false); // the replies could not be read
  const [fromButton, setFromButton] = useState(null); // its search, or null
  const [closed, setClosed] = useState(false); // Escape on a "/": closed until the text changes
  const [active, setActive] = useState(0);
  const [managing, setManaging] = useState(null); // null | 'new' | 'list' | 'paste'
  const [asking, setAsking] = useState(false); // "Enviar" with something still to fill in
  const [incomplete, setIncomplete] = useState(false); // "Enviar igual": this text goes without it
  const [held, setHeld] = useState(false); // "Enviar" with something that was not read
  const [asItReads, setAsItReads] = useState(false); // "Enviar igual" to that
  const box = useRef(null);
  const listId = useId();
  const myName = useAuthStore((st) => st.user?.nombre);
  const vars = useVariables(`/whatsapp/chats/${chatId}/text-values`, systemData({ contact: nombre, customer: cliente, me: myName }));
  const poner = (campo) => (valor) => guardar((b) => ({ [campo]: typeof valor === 'function' ? valor(b[campo]) : valor }));
  const filled = useFilledText(vars, box, {
    onPanelChange: () => otroIntento(), // another text, another attempt
    paused: estado === 'enviando',
    held: { draft: borrador.draft, setDraft: poner('draft'), typed: borrador.typed, setTyped: poner('typed') },
  });
  const texto = filled.text;
  const loadReplies = () => api.get('/whatsapp/quick-replies').then(({ data }) => { setReplies(Array.isArray(data) ? data : []); setUnread(false); }).catch(() => setUnread(true));
  useEffect(() => { loadReplies(); }, []);
  const query = fromButton ?? (closed ? null : slashQuery(texto));
  const found = query === null ? [] : search(replies, query);
  // Somebody else may have changed a value of this chat since it was opened.
  const choosing = query !== null || filled.options.length > 0;
  const { reload } = vars;
  useEffect(() => { if (choosing) reload(); }, [choosing, reload]);
  // "Enviado" was for who saw it leave.
  useEffect(() => {
    if (of(chatId).status === 'enviado') change(chatId, { status: null, notice: null });
  }, [chatId, of, change]);
  const enviando = estado === 'enviando';
  const listo = (texto.trim().length > 0 || archivo != null) && !enviando;

  const pick = (reply) => {
    otroIntento();
    // With "/", it takes its place; from the button, it goes where the cursor is and nothing written is lost.
    const at = box.current?.selectionStart ?? texto.length;
    const [start, end] = fromButton === null ? [0, texto.length] : [at, at];
    setAsking(false);
    setFromButton(null);
    setActive(0);
    filled.putText(start, end, reply.body, allData(vars.system, reply.variables)); // its author's variables
  };
  const listKeys = (e) => {
    if (query === null || e.nativeEvent.isComposing) return false;
    if (e.key === 'Escape') {
      setFromButton(null);
      setClosed(true);
      box.current?.focus();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (found.length) setActive((active + (e.key === 'ArrowDown' ? 1 : -1) + found.length) % found.length);
    } else if (e.key === 'Enter' && !e.shiftKey) {
      if (found[active]) pick(found[active]);
    } else return false;
    e.preventDefault();
    return true;
  };

  const otroIntento = () => {
    setIncomplete(false);
    setHeld(false);
    setAsItReads(false);
    guardar((b) => (b.sending ? {} : { attempt: null, status: null, notice: null }));
  };

  const adjuntar = (lista) => {
    const elegido = lista?.[0];
    if (!elegido || enviando) return;
    otroIntento();
    if (elegido.size > maxMb * 1024 * 1024) {
      guardar({ status: 'error', canRetry: false, notice: grande(maxMb) });
      return;
    }
    guardar({ file: elegido });
  };

  const enviar = (confirmar = confirmado, asItIs = incomplete, unsure = asItReads) => {
    if (!listo || of(chatId).sending) return; // read now: a second Enter before the re-render sends nothing
    if (filled.isUnsure && !unsure) {
      setHeld(true);
      return;
    }
    if (filled.missing.some((d) => !d.asked || !asItIs)) {
      setAsking(true);
      return;
    }
    setAsking(false);
    const citaId = cita?.id ?? null;
    let intento = of(chatId).attempt;
    if (intento?.citaId !== citaId || intento?.archivo !== archivo) intento = { id: nuevoId(), citaId, archivo };
    guardar({ attempt: intento });
    if (vendedorAjeno && !confirmar) {
      guardar({ question: vendedorAjeno });
      return;
    }
    guardar({ sending: intento.id, status: 'enviando', notice: null, progress: archivo ? 0 : null });
    const contar = (cambio) => report(chatId, intento.id, cambio);
    let pedido;
    if (archivo) {
      const cuerpo = new FormData();
      cuerpo.append('archivo', archivo);
      cuerpo.append('texto', texto.trim());
      cuerpo.append('client_id', intento.id);
      if (citaId != null) cuerpo.append('cita_id', String(citaId));
      if (confirmar) cuerpo.append('confirmar_cliente_ajeno', 'true');
      pedido = api.post(`/whatsapp/chats/${chatId}/adjuntos`, cuerpo, {
        onUploadProgress: (e) => e.total && contar({ progress: Math.round((e.loaded / e.total) * 100) }),
      });
    } else {
      const cuerpo = { texto: texto.trim(), client_id: intento.id };
      if (citaId != null) cuerpo.cita_id = citaId;
      if (confirmar) cuerpo.confirmar_cliente_ajeno = true;
      pedido = api.post(`/whatsapp/chats/${chatId}/mensajes`, cuerpo);
    }
    pedido
      .then(({ status, data }) => {
        // The box is read-only while sending, so clearing it never drops text typed after "Enviar".
        // 202: WhatsApp took it but the copy is not stored yet; the 5-minute reconcile brings it.
        const nota = status === 202 ? 'Enviado. Aparece en el chat en unos minutos.' : null;
        if (!contar((b) => ({ ...emptyDraft, quote: b.quote, status: 'enviado', notice: nota }))) return;
        setIncomplete(false);
        filled.clear();
        onQuitarCita(citaId);
        onEnviado(status === 202 ? null : data);
      })
      .catch((e) => {
        const status = e?.response?.status;
        // W1: `{codigo, vendedor, detail}` at the body's root.
        const info = e?.response?.data;
        if (status === 409 && info?.codigo === 'cliente_de_otro_vendedor') {
          // Nothing was sent and the client_id is still free. Asked on coming back if the chat was left.
          contar({ sending: null, progress: null, status: null, question: info.vendedor || 'otro vendedor' });
          return;
        }
        const fallo = (notice, canRetry = false) => contar({ sending: null, progress: null, status: 'error', notice, canRetry });
        if (status === 413) {
          fallo(grande(maxMb)); // ours, or the proxy's own HTML page above its body cap: either way the file is too large
          return;
        }
        if (envioIncierto(e)) {
          if (fallo(INCIERTO)) onIncierto();
          return;
        }
        const detalle = motivo(e, 'No se pudo enviar el mensaje.');
        fallo(status === 409 ? detalle : `No se envió: ${detalle}`, ![409, 403, 404, 422].includes(status));
      });
  };

  const escribirIgual = () => {
    guardar({ question: null });
    setConfirmado(true);
    enviar(true);
  };

  const teclas = (e) => {
    if (listKeys(e) || filled.onKeyDown(e)) return;
    if (e.key === 'Enter' && !e.shiftKey && !esTelefono && !e.nativeEvent.isComposing) {
      e.preventDefault();
      enviar();
    }
  };

  const pegar = (e) => {
    const lista = e.clipboardData?.files;
    if (lista?.length) {
      e.preventDefault();
      adjuntar(lista);
    }
  };

  return (
    <footer
      className={`${styles.redactor} ${arrastrando ? styles.redactorArrastrando : ''}`}
      hidden={enPausa}
      onDragOver={(e) => {
        if (!conArchivos(e.dataTransfer)) return;
        e.preventDefault();
        setArrastrando(true);
      }}
      onDragLeave={() => setArrastrando(false)}
      onDrop={(e) => {
        if (!conArchivos(e.dataTransfer)) return;
        e.preventDefault();
        setArrastrando(false);
        adjuntar(e.dataTransfer.files);
      }}
    >
      {cita && (
        <div className={styles.redactorCita} role="group" aria-label="Respondiendo a">
          <div className={styles.cita}>
            <span className={styles.citaQuien}>{cita.de_mi ? 'Vos' : 'Cliente'}</span>
            <span className={styles.citaTexto}>
              {cita.texto ?? (cita.tiene_media || esTarjeta(cita) ? nombreMedia(cita.tipo, cita.media_tipo) : 'Mensaje')}
            </span>
          </div>
          <button
            type="button"
            className={styles.quitarCita}
            aria-label="Quitar cita"
            disabled={enviando}
            onClick={() => {
              otroIntento();
              onQuitarCita(cita.id);
            }}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}
      {archivo && (
        <div className={styles.adjunto} role="group" aria-label="Archivo adjunto">
          <FileText size={16} aria-hidden="true" />
          <span className={styles.adjuntoNombre}>{archivo.name}</span>
          <span className={styles.adjuntoPeso}>{peso(archivo.size)}</span>
          <button
            type="button"
            className={styles.quitarCita}
            aria-label="Quitar archivo"
            disabled={enviando}
            onClick={() => {
              otroIntento();
              guardar({ file: null });
            }}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}
      {query !== null && (
        <QuickReplyList
          id={listId}
          replies={found}
          query={query}
          onQuery={fromButton === null ? null : (q) => { setFromButton(q); setActive(0); }}
          focusSearch={!esTelefono}
          active={active}
          onActive={setActive}
          onPick={pick}
          onNew={() => setManaging('new')}
          onManage={() => setManaging('list')}
          pending={replies.reduce((n, r) => n + unanswered(r).length, 0)}
          onPaste={replies.length === 0 && !unread ? () => setManaging('paste') : null}
          onKeyDown={listKeys}
          onRetry={unread && replies.length === 0 ? loadReplies : null}
        />
      )}
      <WithVariables box={filled} disabled={enviando}>
        <div className={styles.redactorFila}>
          <input
            ref={selector}
            type="file"
            className={styles.selectorArchivo}
            aria-label="Adjuntar archivo"
            tabIndex={-1}
            onChange={(e) => {
              adjuntar(e.target.files);
              e.target.value = '';
            }}
          />
          <MenuAdjuntar disabled={enviando} onArchivo={() => selector.current?.click()} onContacto={() => setCompartiendo(true)} />
          <button
            type="button"
            className={styles.adjuntar}
            aria-label="Respuestas rápidas"
            title="Respuestas rápidas (/)"
            aria-expanded={query !== null}
            disabled={enviando}
            onClick={() => { setFromButton(fromButton === null ? '' : null); setActive(0); }}
          >
            <Zap size={18} aria-hidden="true" />
          </button>
          <textarea
            ref={box}
            className={`${styles.caja} ${quick.grows}`}
            rows={2}
            maxLength={4096}
            aria-label="Responder"
            placeholder={archivo ? 'Agregá un texto (opcional)…' : 'Escribí una respuesta o / para elegir una…'}
            value={texto}
            readOnly={enviando}
            aria-busy={enviando}
            onChange={(e) => {
              otroIntento();
              filled.onChange(e);
              setClosed(false);
              setFromButton(null);
              setActive(0);
              setAsking(false);
            }}
            onSelect={filled.onSelect}
            onKeyDown={teclas}
            onPaste={pegar}
            {...(query !== null && fromButton === null ? activeOption(listId, found[active]?.id) : filled.activeOption)}
          />
          <button type="button" className={styles.enviar} aria-label="Enviar" disabled={!listo} onClick={() => enviar()}>
            <Send size={18} aria-hidden="true" />
          </button>
        </div>
      </WithVariables>
      <NotRead box={filled} held={held} onSend={() => { setHeld(false); setAsItReads(true); enviar(confirmado, incomplete, true); }} />
      {asking && <MissingData box={filled} onFill={() => setAsking(false)} onSend={() => { setIncomplete(true); enviar(confirmado, true); }} />}
      {estado === 'error' ? (
        <div className={styles.redactorError} role="alert">
          <span>{aviso}</span>
          {reintentable && (
            <button type="button" className={styles.reintentar} onClick={() => enviar()}>
              Reintentar
            </button>
          )}
        </div>
      ) : (
        <p className={styles.redactorEstado} role="status">
          {enviando
            ? progreso != null && progreso < 100
              ? `Subiendo… ${progreso} %`
              : 'Enviando…'
            : estado === 'enviado'
              ? aviso || 'Enviado'
              : ''}
        </p>
      )}
      <PreguntaAjeno vendedor={pregunta} onCancelar={() => guardar({ question: null })} onEscribir={escribirIgual} />
      <ModalTesla
        isOpen={managing !== null}
        onClose={() => setManaging(null)}
        title="Respuestas rápidas"
        subtitle="Escribí / en el chat para usarlas"
        size="lg"
        closeOnOverlay={false}
        closeOnEsc={false}
      >
        <QuickReplyManager replies={replies} start={managing} vars={vars} onChange={() => { loadReplies(); vars.reload(); }} />
      </ModalTesla>
      {compartiendo && (
        <CompartirContacto
          chatId={chatId}
          citaId={cita?.id ?? null}
          vendedorAjeno={confirmado ? null : vendedorAjeno}
          confirmado={confirmado}
          onConfirmado={() => setConfirmado(true)}
          onIncierto={onIncierto}
          onCerrar={() => setCompartiendo(false)}
          onEnviado={(mensaje) => {
            setCompartiendo(false);
            guardar({ status: 'enviado', notice: mensaje ? null : 'Enviado. Aparece en el chat en unos minutos.' });
            onQuitarCita(cita?.id ?? null);
            onEnviado(mensaje);
          }}
        />
      )}
    </footer>
  );
}
