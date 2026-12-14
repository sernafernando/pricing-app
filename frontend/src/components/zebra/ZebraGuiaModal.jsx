import { ExternalLink } from 'lucide-react';
import ModalTesla from '../ModalTesla';
import { ZEBRA_DESCARGA_URL, ZEBRA_SSL_URL } from '../../services/zebraPrint';
import styles from './ZebraGuiaModal.module.css';

/**
 * Short install guide of Zebra Browser Print, only for a new packing PC (etiquetas-presets-mensajeria S8). The packing
 * PCs that already print from MercadoLibre have it: ML uses the same agent. Shown from Etiquetas ML when the agent is
 * not found, the way the ML Side Panel guide is shown from Publicaciones ML.
 */
export default function ZebraGuiaModal({ onClose }) {
  const sitio = window.location.host;
  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title="Zebra Browser Print"
      subtitle="Para imprimir las etiquetas directo en la Zebra, sin bajar el archivo"
      size="md"
      closeOnOverlay={false}
    >
      <div className={styles.contenido}>
        <p className={styles.nota}>
          Las PCs de empaque que ya imprimen desde MercadoLibre lo tienen instalado: solo hace falta el paso 4. Esta
          guía es para una PC nueva.
        </p>
        <ol className={styles.pasos}>
          <li>
            Descargá el instalador para Windows desde el sitio oficial de Zebra:{' '}
            <a href={ZEBRA_DESCARGA_URL} target="_blank" rel="noopener noreferrer">
              Descargar Zebra Browser Print <ExternalLink size={12} aria-hidden="true" />
            </a>
            . Instalalo con las opciones que trae. Queda corriendo con un ícono al lado del reloj.
          </li>
          <li>
            Conectá la Zebra por USB y prendela. En el ícono de Browser Print, <strong>Settings</strong>, revisá que
            aparezca como <strong>Default Device</strong>.
          </li>
          <li>
            En Chrome o Edge abrí{' '}
            <a href={ZEBRA_SSL_URL} target="_blank" rel="noopener noreferrer">
              {ZEBRA_SSL_URL}
            </a>
            . Si dice que la conexión no es privada, tocá <strong>Configuración avanzada</strong> y después{' '}
            <strong>Continuar</strong>. Se hace una sola vez por PC.
          </li>
          <li>
            Volvé a <strong>Etiquetas ML</strong> y tocá <strong>Buscar impresora de nuevo</strong>. La primera vez
            Browser Print pregunta si dejás que <code>{sitio}</code> use la impresora: tocá <strong>Yes</strong>.
          </li>
          <li>Probá imprimiendo un envío suelto con el botón de impresora de la fila.</li>
        </ol>
      </div>
    </ModalTesla>
  );
}
