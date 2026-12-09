import { useId, useRef, useState } from 'react';
import { ArrowRightLeft, Smartphone } from 'lucide-react';
import api from '../../services/api';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { cuando, hora, motivo } from './formato';
import styles from './WhatsappBandeja.module.css';

const INCIERTO = 'Puede que se haya enviado. Revisá el chat antes de reintentar.';

// One id per hand-off: a retry reuses it, so W4 never sends the message twice.
function nuevoId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  const b = globalThis.crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** The chat's latest hand-off (W4 `derivacion`): "Derivado a {vendedor} · {day} {HH:MM}" (just the time today). */
export function BannerDerivacion({ derivacion, ahora }) {
  if (!derivacion) return null;
  const dia = cuando(derivacion.fecha, ahora);
  const horaDerivacion = hora(derivacion.fecha);
  return (
    <p className={styles.derivado} role="status" aria-label="Derivación">
      <ArrowRightLeft size={14} aria-hidden="true" />
      <span>
        Derivado a {derivacion.vendedor} · {dia === horaDerivacion ? dia : `${dia} ${horaDerivacion}`}
      </span>
    </p>
  );
}

/**
 * "Pasar a mi WhatsApp" (W5, plan Design §2): tells the customer, from the chat's own line, that the seller continues
 * from his own WhatsApp. `derivar` comes with the chat (W4): `{puede, motivo}`; without it (W4 not deployed) there is
 * no button, and with `puede` false the button is disabled with `motivo` as its hint. The click opens a preview of
 * exactly what the customer gets (`GET …/derivar/vista-previa`); "Enviar y derivar" posts once per hand-off
 * (`client_id` reused by "Reintentar"). A timeout may have gone out: it says so, asks the chat again and offers no
 * retry. Another seller's customer (409 `cliente_de_otro_vendedor`) asks first and resends with the confirmation.
 */
export default function PasarAMiWhatsapp({ chatId, linea, derivar, esTelefono, onDerivado, onIncierto }) {
  const pistaId = useId();
  const [abierto, setAbierto] = useState(false);
  const [vista, setVista] = useState(null); // { texto } | { error }
  const [estado, setEstado] = useState(null); // null | enviando | error | incierto
  const [aviso, setAviso] = useState(null);
  const [reintentable, setReintentable] = useState(false);
  const [ajeno, setAjeno] = useState(null); // the other seller's name while asking
  const intento = useRef(null);
  const confirmado = useRef(false); // "Derivar igual" given: retries of this hand-off keep it
  const enCurso = useRef(false);

  if (!derivar) return null;

  const abrir = () => {
    intento.current = null;
    confirmado.current = false;
    setAbierto(true);
    setVista(null);
    setEstado(null);
    setAviso(null);
    setAjeno(null);
    api
      .get(`/whatsapp/chats/${chatId}/derivar/vista-previa`)
      .then(({ data }) => setVista({ texto: data.texto }))
      .catch((e) => setVista({ error: motivo(e, 'No se pudo preparar el mensaje.') }));
  };

  const cerrar = () => {
    if (estado === 'enviando') return;
    setAbierto(false);
  };

  const enviar = (confirmar = false) => {
    if (enCurso.current || !vista?.texto || estado === 'incierto') return;
    enCurso.current = true;
    intento.current ??= nuevoId();
    if (confirmar) confirmado.current = true;
    const cuerpo = { client_id: intento.current };
    if (confirmado.current) cuerpo.confirmar_cliente_ajeno = true;
    setEstado('enviando');
    setAviso(null);
    setAjeno(null);
    api
      .post(`/whatsapp/chats/${chatId}/derivar`, cuerpo)
      .then(({ data }) => {
        setAbierto(false);
        setEstado(null);
        onDerivado(data);
      })
      .catch((e) => {
        const status = e?.response?.status;
        const data = e?.response?.data;
        if (status === 409 && data?.codigo === 'cliente_de_otro_vendedor') {
          setEstado(null); // nothing was sent and the client_id is still free
          setAjeno(data.vendedor || 'otro vendedor');
          return;
        }
        if (status === 504) {
          setEstado('incierto');
          setAviso(INCIERTO);
          onIncierto();
          return;
        }
        setEstado('error');
        setReintentable(![403, 404, 409, 422].includes(status));
        const detalle = motivo(e, 'No se pudo derivar el chat.');
        setAviso(status === 409 ? detalle : `No se envió: ${detalle}`);
      })
      .finally(() => {
        enCurso.current = false;
      });
  };

  const enviando = estado === 'enviando';
  return (
    <>
      <div className={styles.derivarCaja}>
        <button
          type="button"
          className={`btn-tesla outline-subtle-primary sm ${esTelefono ? 'icon-only' : ''} ${styles.derivar}`}
          aria-label="Pasar a mi WhatsApp"
          aria-describedby={derivar.puede ? undefined : pistaId}
          disabled={!derivar.puede}
          title={derivar.puede ? undefined : derivar.motivo || undefined}
          onClick={abrir}
        >
          <Smartphone size={16} aria-hidden="true" />
          {!esTelefono && <span>Pasar a mi WhatsApp</span>}
        </button>
        {!derivar.puede && derivar.motivo && (
          <span id={pistaId} className={esTelefono ? styles.oculto : styles.derivarPista}>
            {derivar.motivo}
          </span>
        )}
      </div>
      <ModalTesla
        isOpen={abierto}
        onClose={cerrar}
        title="Pasar a mi WhatsApp"
        size="sm"
        closeOnOverlay={false}
        footer={
          <ModalFooterButtons
            onCancel={cerrar}
            onConfirm={() => enviar(ajeno != null)}
            confirmText={ajeno != null ? 'Derivar igual' : 'Enviar y derivar'}
            confirmLoading={enviando}
            confirmDisabled={!vista?.texto || estado === 'incierto'}
          />
        }
      >
        {ajeno != null ? (
          <p className={styles.derivarTexto}>Este cliente es de {ajeno}. ¿Querés derivarlo igual?</p>
        ) : (
          <>
            <p className={styles.derivarTexto}>
              El cliente recibe este mensaje desde la línea <strong>{linea}</strong> y sigue la conversación con vos en
              tu WhatsApp.
            </p>
            {vista == null && <p className={styles.derivarTexto}>Preparando el mensaje…</p>}
            {vista?.texto && <blockquote className={styles.derivarVista}>{vista.texto}</blockquote>}
          </>
        )}
        {(vista?.error || aviso) && (
          <div className={styles.derivarError} role="alert">
            <span>{vista?.error || aviso}</span>
            {estado === 'error' && reintentable && (
              <button type="button" className={styles.derivarReintentar} onClick={() => enviar(false)}>
                Reintentar
              </button>
            )}
          </div>
        )}
      </ModalTesla>
    </>
  );
}
