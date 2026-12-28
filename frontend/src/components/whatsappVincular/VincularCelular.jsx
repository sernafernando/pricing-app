import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, KeyRound, LoaderCircle, QrCode, RotateCw } from 'lucide-react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import { motivo } from '../whatsappBandeja/formato';
import styles from './VincularCelular.module.css';

const CADA_MS = 3000; // WAHA renews the QR every 20 s
const FALLAS = 3; // steps in a row without an answer before giving up
const SIN_QR = 60; // steps in a row without a QR (3 minutes) before giving up: the line is not held forever
const SIGUE = ['iniciando', 'qr', 'passkey'];

function Centro({ icono, tono, titulo, children }) {
  const Icono = icono;
  return (
    <div className={styles.centro}>
      <Icono size={48} className={styles[tono]} aria-hidden="true" />
      <p className={styles.titulo}>{titulo}</p>
      {children}
    </div>
  );
}

/**
 * Links a line's phone with WAHA's QR (owner 28/12). Opening it asks to link; then it asks for the next step every few
 * seconds until the phone is linked, the QR expires or another number is scanned (the backend logs that one out). An
 * expired QR never starts again by itself. The QR lives only in this component's state: it is never saved.
 */
export default function VincularCelular({ linea, onCerrar, onCambio }) {
  const url = `/whatsapp/lineas/${linea.phone_id}/vinculacion`;
  const [paso, setPaso] = useState({ paso: 'iniciando' });
  const [error, setError] = useState(null);
  // One attempt at a time: an answer of an earlier one, or that comes after closing, is dropped.
  const intento = useRef(0);
  const reloj = useRef(null);
  const abierto = useRef(false);
  const montado = useRef(true);

  const empezar = useCallback(() => {
    clearTimeout(reloj.current);
    intento.current += 1;
    const este = intento.current;
    let fallas = 0;
    let sinQr = 0;
    setError(null);
    setPaso({ paso: 'iniciando' });
    const pedir = async (ruta) => {
      try {
        const { data } = await api.post(ruta);
        if (este !== intento.current || !montado.current) return;
        fallas = 0;
        setPaso(data);
        if (!SIGUE.includes(data.paso)) {
          onCambio?.();
          return;
        }
        sinQr = data.paso === 'qr' ? 0 : sinQr + 1;
        if (sinQr >= SIN_QR) {
          setError('WhatsApp tarda demasiado. Probá de nuevo en unos minutos.');
          return;
        }
      } catch (e) {
        if (este !== intento.current || !montado.current) return;
        fallas += 1;
        // The first request, or a refusal (4xx), is final; WhatsApp not answering a step is tried again.
        if (ruta === url || (e?.response?.status ?? 500) < 500 || fallas >= FALLAS) {
          setError(motivo(e, 'No se pudo vincular el celular. Probá de nuevo.'));
          return;
        }
      }
      reloj.current = setTimeout(() => pedir(`${url}/paso`), CADA_MS);
    };
    pedir(url);
  }, [url, onCambio]);

  useEffect(() => {
    if (abierto.current) return; // once per window, also when React mounts it twice in development
    abierto.current = true;
    empezar();
  }, [empezar]);
  useEffect(() => {
    montado.current = true;
    return () => {
      montado.current = false;
      clearTimeout(reloj.current);
    };
  }, []);

  const cerrar = () => {
    clearTimeout(reloj.current);
    intento.current += 1;
    // Frees the line for somebody else, and settles a phone scanned in the last seconds.
    if (error || SIGUE.includes(paso.paso)) api.delete(url).catch(() => {}).finally(() => onCambio?.());
    onCerrar();
  };

  const estado = error ? 'error' : paso.paso;
  const ultimos4 = paso.ultimos4 ?? linea.ultimos4;
  const reintento = { vencido: 'Generar otro código', otro_numero: 'Probar con otro celular', error: 'Probar de nuevo' }[estado];

  return (
    <ModalTesla
      isOpen
      onClose={cerrar}
      title="Vincular celular"
      subtitle={ultimos4 ? `${linea.linea} · termina en ${ultimos4}` : linea.linea}
      size="sm"
      closeOnOverlay={false}
      footer={
        <div className="btn-group-tesla right">
          {estado === 'vinculada' ? (
            <button type="button" className="btn-tesla outline-subtle-primary" onClick={cerrar}>
              Listo
            </button>
          ) : (
            <button type="button" className="btn-tesla ghost" onClick={cerrar}>
              {estado === 'otro_numero' ? 'Cerrar' : 'Cancelar'}
            </button>
          )}
          {reintento && (
            <button type="button" className="btn-tesla outline-subtle-primary" onClick={empezar}>
              {estado !== 'otro_numero' && <RotateCw size={14} aria-hidden="true" />} {reintento}
            </button>
          )}
        </div>
      }
    >
      <div role="status">
        {estado === 'iniciando' && (
          <Centro icono={LoaderCircle} tono="gira" titulo="Conectando con WhatsApp">
            <p className={styles.nota}>Tarda unos segundos.</p>
          </Centro>
        )}
        {estado === 'qr' && <p className={`${styles.nota} ${styles.espera}`}>Esperando que lo escanees. El código se renueva solo.</p>}
        {estado === 'passkey' && (
          <Centro icono={KeyRound} tono="alerta" titulo="WhatsApp pide una clave de acceso">
            <p className={styles.nota}>Ese paso no se puede hacer desde Pricing. Avisale a quien configura WhatsApp.</p>
          </Centro>
        )}
        {estado === 'vencido' && (
          <Centro icono={QrCode} tono="apagado" titulo="El código venció">
            <p className={styles.nota}>Pasaron unos minutos sin que nadie lo escaneara. Generá otro cuando tengas el celular a mano.</p>
          </Centro>
        )}
        {estado === 'vinculada' && (
          <Centro icono={CheckCircle2} tono="bien" titulo="Celular vinculado">
            <p className={styles.nota}>Los mensajes que llegaron mientras estaba desvinculado van a ir apareciendo en unos minutos.</p>
          </Centro>
        )}
        {estado === 'otro_numero' && (
          <Centro icono={AlertTriangle} tono="mal" titulo="Ese celular tiene otro número">
            <p className={styles.nota}>
              Escaneaste con un número que termina en <b>{paso.escaneado4}</b> y esta línea es la que termina en <b>{ultimos4}</b>.
            </p>
            <p className={styles.nota}>Lo desvinculamos y no guardamos ninguno de sus chats. La línea sigue sin celular.</p>
            <p className={styles.nota}>Si la línea cambió de número, pedile a quien configura WhatsApp que lo actualice.</p>
          </Centro>
        )}
        {estado === 'error' && (
          <Centro icono={AlertTriangle} tono="mal" titulo="No se pudo vincular">
            <p className={styles.nota}>{error}</p>
          </Centro>
        )}
      </div>
      {estado === 'qr' && (
        <div className={styles.qr}>
          <img src={`data:image/png;base64,${paso.qr}`} alt="Código QR para vincular el celular" />
          <ol className={styles.nota}>
            <li>Abrí WhatsApp en el celular de esta línea.</li>
            <li>
              Entrá en <b>Dispositivos vinculados</b> y tocá <b>Vincular dispositivo</b>.
            </li>
            <li>Apuntá la cámara a este código.</li>
          </ol>
          <p className={styles.nota}>No le saques foto ni lo compartas: quien lo escanea conecta su WhatsApp a esta línea.</p>
        </div>
      )}
    </ModalTesla>
  );
}
