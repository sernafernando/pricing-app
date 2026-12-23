import { useRef, useState } from 'react';
import { FileText, Paperclip, Send, X } from 'lucide-react';
import api from '../../services/api';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { envioIncierto, motivo, nombreMedia } from './formato';
import styles from './WhatsappBandeja.module.css';

const INCIERTO = 'Puede que se haya enviado. Revisá el chat antes de reintentar.';
// The backend's limit when the chat does not say it (`adjunto_max_mb`, WHATSAPP_ADJUNTO_MAX_MB).
const MAX_MB = 14;
const grande = (mb) => `El archivo supera ${mb} MB y WhatsApp no lo envía desde acá.`;

const peso = (bytes) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);
const conArchivos = (dt) => dt?.types && [...dt.types].includes('Files');

// One id per attempt: a retry of the same text reuses it, so the backend (W1) never sends it twice.
function nuevoId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  const b = globalThis.crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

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
 */
export default function Redactor({ chatId, cita, esTelefono, vendedorAjeno, onQuitarCita, onEnviado, onIncierto, maxMb = MAX_MB }) {
  const [texto, setTexto] = useState('');
  const [estado, setEstado] = useState(null); // null | enviando | enviado | error
  const [aviso, setAviso] = useState(null);
  const [reintentable, setReintentable] = useState(false);
  const [pregunta, setPregunta] = useState(null); // the other seller's name while asking
  const [confirmado, setConfirmado] = useState(false);
  const [archivo, setArchivo] = useState(null);
  const [progreso, setProgreso] = useState(null);
  const [arrastrando, setArrastrando] = useState(false);
  const selector = useRef(null);
  const intento = useRef(null);
  const enCurso = useRef(false); // set synchronously: a second Enter before the re-render sends nothing
  const enviando = estado === 'enviando';
  const listo = (texto.trim().length > 0 || archivo != null) && !enviando;

  const otroIntento = () => {
    intento.current = null;
    if (estado !== 'enviando') {
      setEstado(null);
      setAviso(null);
    }
  };

  const adjuntar = (lista) => {
    const elegido = lista?.[0];
    if (!elegido || enviando) return;
    otroIntento();
    if (elegido.size > maxMb * 1024 * 1024) {
      setEstado('error');
      setReintentable(false);
      setAviso(grande(maxMb));
      return;
    }
    setArchivo(elegido);
  };

  const enviar = (confirmar = confirmado) => {
    if (!listo || enCurso.current) return;
    const citaId = cita?.id ?? null;
    if (intento.current?.citaId !== citaId || intento.current?.archivo !== archivo) {
      intento.current = { id: nuevoId(), citaId, archivo };
    }
    if (vendedorAjeno && !confirmar) {
      setPregunta(vendedorAjeno);
      return;
    }
    enCurso.current = true;
    let pedido;
    if (archivo) {
      const cuerpo = new FormData();
      cuerpo.append('archivo', archivo);
      cuerpo.append('texto', texto.trim());
      cuerpo.append('client_id', intento.current.id);
      if (citaId != null) cuerpo.append('cita_id', String(citaId));
      if (confirmar) cuerpo.append('confirmar_cliente_ajeno', 'true');
      setProgreso(0);
      pedido = api.post(`/whatsapp/chats/${chatId}/adjuntos`, cuerpo, {
        onUploadProgress: (e) => e.total && setProgreso(Math.round((e.loaded / e.total) * 100)),
      });
    } else {
      const cuerpo = { texto: texto.trim(), client_id: intento.current.id };
      if (citaId != null) cuerpo.cita_id = citaId;
      if (confirmar) cuerpo.confirmar_cliente_ajeno = true;
      pedido = api.post(`/whatsapp/chats/${chatId}/mensajes`, cuerpo);
    }
    setEstado('enviando');
    setAviso(null);
    pedido
      .then(({ status, data }) => {
        // The box is read-only while sending, so clearing it never drops text typed after "Enviar".
        intento.current = null;
        setTexto('');
        setArchivo(null);
        setEstado('enviado');
        // 202: WhatsApp took it but the copy is not stored yet; the 5-minute reconcile brings it.
        setAviso(status === 202 ? 'Enviado. Aparece en el chat en unos minutos.' : null);
        onQuitarCita(citaId);
        onEnviado(status === 202 ? null : data);
      })
      .catch((e) => {
        const status = e?.response?.status;
        // W1: `{codigo, vendedor, detail}` at the body's root.
        const info = e?.response?.data;
        if (status === 409 && info?.codigo === 'cliente_de_otro_vendedor') {
          setEstado(null); // nothing was sent and the client_id is still free
          setPregunta(info.vendedor || 'otro vendedor');
          return;
        }
        setEstado('error');
        if (status === 413) {
          // Ours, or the proxy's own HTML page above its body cap: either way the file is too large.
          setReintentable(false);
          setAviso(grande(maxMb));
          return;
        }
        if (envioIncierto(e)) {
          setReintentable(false);
          setAviso(INCIERTO);
          onIncierto();
          return;
        }
        setReintentable(status !== 409 && status !== 403 && status !== 404 && status !== 422);
        const detalle = motivo(e, 'No se pudo enviar el mensaje.');
        setAviso(status === 409 ? detalle : `No se envió: ${detalle}`);
      })
      .finally(() => {
        enCurso.current = false;
        setProgreso(null);
      });
  };

  const escribirIgual = () => {
    setPregunta(null);
    setConfirmado(true);
    enviar(true);
  };

  const teclas = (e) => {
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
              {cita.texto ?? (cita.tiene_media ? nombreMedia(cita.tipo, cita.media_tipo) : 'Mensaje')}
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
              setArchivo(null);
            }}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}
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
        <button
          type="button"
          className={styles.adjuntar}
          aria-label="Adjuntar foto o documento"
          title="Adjuntar foto o documento"
          disabled={enviando}
          onClick={() => selector.current?.click()}
        >
          <Paperclip size={18} aria-hidden="true" />
        </button>
        <textarea
          className={styles.caja}
          rows={2}
          maxLength={4096}
          aria-label="Responder"
          placeholder={archivo ? 'Agregá un texto (opcional)…' : 'Escribí una respuesta…'}
          value={texto}
          readOnly={enviando}
          aria-busy={enviando}
          onChange={(e) => {
            otroIntento();
            setTexto(e.target.value);
          }}
          onKeyDown={teclas}
          onPaste={pegar}
        />
        <button type="button" className={styles.enviar} aria-label="Enviar" disabled={!listo} onClick={() => enviar()}>
          <Send size={18} aria-hidden="true" />
        </button>
      </div>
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
      <ModalTesla
        isOpen={pregunta != null}
        onClose={() => setPregunta(null)}
        title="Cliente de otro vendedor"
        size="sm"
        closeOnOverlay={false}
        footer={
          <ModalFooterButtons
            onCancel={() => setPregunta(null)}
            onConfirm={escribirIgual}
            confirmText="Escribir igual"
          />
        }
      >
        <p className={styles.preguntaAjeno}>Este cliente es de {pregunta}. ¿Querés escribirle igual?</p>
      </ModalTesla>
    </footer>
  );
}
