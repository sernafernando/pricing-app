import { useEffect, useRef, useState } from 'react';
import { Check, X } from 'lucide-react';
import api from '../../services/api';
import { useAuthStore } from '../../store/authStore';
import MissingData from '../textVariables/MissingData';
import NotRead from '../textVariables/NotRead';
import WithVariables from '../textVariables/WithVariables';
import useFilledText from '../textVariables/useFilledText';
import useVariables from '../textVariables/useVariables';
import { systemData } from '../textVariables/variables';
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
 * quotes back until the answer arrives. "{" and the variables' panel work as in the reply box.
 */
export default function EditarMensaje({ chatId, nombre, cliente, mensaje, esTelefono, guardando, onGuardando, onCerrar, onEditado, onIncierto }) {
  const [aviso, setAviso] = useState(null);
  const [vendedor, setVendedor] = useState(null); // the other seller's name while asking
  const caja = useRef(null);
  const [asking, setAsking] = useState(false);
  const [held, setHeld] = useState(false); // saving with something that was not read
  const me = useAuthStore((st) => st.user?.nombre);
  const filled = useFilledText(useVariables(`/whatsapp/chats/${chatId}/text-values`, systemData({ contact: nombre, customer: cliente, me })), caja, {
    initial: mensaje.texto,
    onPanelChange: () => { setAviso(null); setHeld(false); },
    paused: guardando,
  });
  const texto = filled.text;
  const enCurso = useRef(false); // set synchronously: a second Enter before the re-render saves nothing
  const nuevo = texto.trim();
  const listo = nuevo.length > 0 && nuevo !== mensaje.texto.trim() && !guardando;

  useEffect(() => {
    caja.current.focus();
    caja.current.setSelectionRange(caja.current.value.length, caja.current.value.length);
  }, []);

  const guardar = (confirmar = false, unsure = confirmar) => {
    if (!listo || enCurso.current) return;
    if (filled.isUnsure && !unsure) {
      setHeld(true);
      return;
    }
    setHeld(false);
    if (filled.missing.length > 0) {
      setAsking(true);
      return;
    }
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
    if (filled.onKeyDown(e)) return;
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
      <WithVariables box={filled} disabled={guardando}>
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
              setAsking(false);
              setHeld(false);
              filled.onChange(e);
            }}
            onSelect={filled.onSelect}
            onKeyDown={teclas}
            {...filled.activeOption}
          />
          <button type="button" className={styles.enviar} aria-label="Guardar cambios" title="Guardar cambios" disabled={!listo} onClick={() => guardar()}>
            <Check size={18} aria-hidden="true" />
          </button>
        </div>
      </WithVariables>
      <NotRead box={filled} held={held} sendLabel="Guardar igual" onSend={() => guardar(false, true)} />
      {asking && <MissingData box={filled} onFill={() => setAsking(false)} />}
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
