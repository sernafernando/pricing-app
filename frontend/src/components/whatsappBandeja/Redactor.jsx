import { useRef, useState } from 'react';
import { Send, X } from 'lucide-react';
import api from '../../services/api';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { envioIncierto, motivo } from './formato';
import styles from './WhatsappBandeja.module.css';

const INCIERTO = 'Puede que se haya enviado. Revisá el chat antes de reintentar.';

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
 */
export default function Redactor({ chatId, cita, esTelefono, vendedorAjeno, onQuitarCita, onEnviado, onIncierto }) {
  const [texto, setTexto] = useState('');
  const [estado, setEstado] = useState(null); // null | enviando | enviado | error
  const [aviso, setAviso] = useState(null);
  const [reintentable, setReintentable] = useState(false);
  const [pregunta, setPregunta] = useState(null); // the other seller's name while asking
  const [confirmado, setConfirmado] = useState(false);
  const intento = useRef(null);
  const enCurso = useRef(false); // set synchronously: a second Enter before the re-render sends nothing
  const enviando = estado === 'enviando';
  const listo = texto.trim().length > 0 && !enviando;

  const otroIntento = () => {
    intento.current = null;
    if (estado !== 'enviando') {
      setEstado(null);
      setAviso(null);
    }
  };

  const enviar = (confirmar = confirmado) => {
    if (!listo || enCurso.current) return;
    const citaId = cita?.id ?? null;
    if (intento.current?.citaId !== citaId) intento.current = { id: nuevoId(), citaId };
    if (vendedorAjeno && !confirmar) {
      setPregunta(vendedorAjeno);
      return;
    }
    enCurso.current = true;
    const cuerpo = { texto: texto.trim(), client_id: intento.current.id };
    if (citaId != null) cuerpo.cita_id = citaId;
    if (confirmar) cuerpo.confirmar_cliente_ajeno = true;
    setEstado('enviando');
    setAviso(null);
    api
      .post(`/whatsapp/chats/${chatId}/mensajes`, cuerpo)
      .then(({ status, data }) => {
        // The box is read-only while sending, so clearing it never drops text typed after "Enviar".
        intento.current = null;
        setTexto('');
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

  return (
    <footer className={styles.redactor}>
      {cita && (
        <div className={styles.redactorCita} role="group" aria-label="Respondiendo a">
          <div className={styles.cita}>
            <span className={styles.citaQuien}>{cita.de_mi ? 'Vos' : 'Cliente'}</span>
            <span className={styles.citaTexto}>{cita.texto ?? (cita.tiene_media ? 'Archivo' : 'Mensaje')}</span>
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
      <div className={styles.redactorFila}>
        <textarea
          className={styles.caja}
          rows={2}
          maxLength={4096}
          aria-label="Responder"
          placeholder="Escribí una respuesta…"
          value={texto}
          readOnly={enviando}
          aria-busy={enviando}
          onChange={(e) => {
            otroIntento();
            setTexto(e.target.value);
          }}
          onKeyDown={teclas}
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
          {enviando ? 'Enviando…' : estado === 'enviado' ? aviso || 'Enviado' : ''}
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
