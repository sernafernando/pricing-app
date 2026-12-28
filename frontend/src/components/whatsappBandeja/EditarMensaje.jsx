import { useEffect, useRef, useState } from 'react';
import { Check, X } from 'lucide-react';
import api from '../../services/api';
import PreguntaAjeno from './PreguntaAjeno';
import { motivo } from './formato';
import styles from './WhatsappBandeja.module.css';

// Wider than the reply box's `envioIncierto`: no answer at all, or one that is not ours (a proxy's page), counts too.
// Here saying "maybe" costs nothing, since saving the same text again is harmless.
const incierto = (error) => {
  const { status, data } = error?.response ?? {};
  return status == null || data?.codigo === 'envio_incierto' || (status >= 500 && typeof data?.detail !== 'string');
};

/**
 * The box that changes a text we sent (owner 28/12), in place of the reply box while it is open: the check or Enter
 * (on the computer) saves it through `PUT /whatsapp/mensajes/{id}`; the X or Escape leave it as it was. When WhatsApp
 * refuses it says why; without a clear answer it says it may have been edited and asks the thread again. Saving the
 * same text twice is harmless, so it can be tried again. `guardando` lives in the chat, which holds the other edits and
 * quotes back until the answer arrives.
 */
export default function EditarMensaje({ mensaje, esTelefono, guardando, onGuardando, onCerrar, onEditado, onIncierto }) {
  const [texto, setTexto] = useState(mensaje.texto);
  const [aviso, setAviso] = useState(null);
  const [vendedor, setVendedor] = useState(null); // the other seller's name while asking
  const caja = useRef(null);
  const enCurso = useRef(false); // set synchronously: a second Enter before the re-render saves nothing
  const nuevo = texto.trim();
  const listo = nuevo.length > 0 && nuevo !== mensaje.texto.trim() && !guardando;

  useEffect(() => {
    caja.current.focus();
    caja.current.setSelectionRange(caja.current.value.length, caja.current.value.length);
  }, []);

  const guardar = (confirmar = false) => {
    if (!listo || enCurso.current) return;
    enCurso.current = true;
    onGuardando(true);
    setAviso(null);
    api
      .put(`/whatsapp/mensajes/${mensaje.id}`, { texto: nuevo, ...(confirmar ? { confirmar_cliente_ajeno: true } : {}) })
      .then(({ data }) => onEditado(data))
      .catch((e) => {
        const info = e?.response?.data;
        if (info?.codigo === 'cliente_de_otro_vendedor') {
          setVendedor(info.vendedor || 'otro vendedor');
        } else if (incierto(e)) {
          setAviso('Puede que se haya editado. Revisá el chat antes de reintentar.');
          onIncierto();
        } else {
          setAviso(`No se editó: ${motivo(e, 'probá de nuevo.')}`);
        }
      })
      .finally(() => {
        enCurso.current = false;
        onGuardando(false);
      });
  };

  const teclas = (e) => {
    if (e.key === 'Escape' && !guardando) {
      e.stopPropagation();
      onCerrar();
    } else if (e.key === 'Enter' && !e.shiftKey && !esTelefono && !e.nativeEvent.isComposing) {
      e.preventDefault();
      guardar();
    }
  };

  return (
    <footer className={styles.redactor}>
      <div className={styles.redactorCita} role="group" aria-label="Editando tu mensaje">
        <div className={styles.cita}>
          <span className={styles.citaQuien}>Editando tu mensaje</span>
          <span className={styles.citaTexto}>{mensaje.texto}</span>
        </div>
        <button type="button" className={styles.quitarCita} aria-label="Cancelar la edición" disabled={guardando} onClick={onCerrar}>
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      <div className={styles.redactorFila}>
        <textarea
          ref={caja}
          className={styles.caja}
          rows={2}
          maxLength={4096}
          aria-label="Editar mensaje"
          value={texto}
          readOnly={guardando}
          aria-busy={guardando}
          onChange={(e) => {
            setAviso(null);
            setTexto(e.target.value);
          }}
          onKeyDown={teclas}
        />
        <button type="button" className={styles.enviar} aria-label="Guardar cambios" title="Guardar cambios" disabled={!listo} onClick={() => guardar()}>
          <Check size={18} aria-hidden="true" />
        </button>
      </div>
      {aviso ? (
        <div className={styles.redactorError} role="alert">
          {aviso}
        </div>
      ) : (
        <p className={styles.redactorEstado} role="status">
          {guardando ? 'Guardando…' : 'Se puede editar hasta 15 minutos después de enviarlo.'}
        </p>
      )}
      <PreguntaAjeno
        vendedor={vendedor}
        onCancelar={() => setVendedor(null)}
        onEscribir={() => {
          setVendedor(null);
          guardar(true);
        }}
      />
    </footer>
  );
}
