import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import styles from './WhatsappBandeja.module.css';

/** Asks before writing to another seller's customer (owner L3); `vendedor` null = closed. */
export default function PreguntaAjeno({ vendedor, onCancelar, onEscribir }) {
  return (
    <ModalTesla
      isOpen={vendedor != null}
      onClose={onCancelar}
      title="Cliente de otro vendedor"
      size="sm"
      closeOnOverlay={false}
      footer={<ModalFooterButtons onCancel={onCancelar} onConfirm={onEscribir} confirmText="Escribir igual" />}
    >
      <p className={styles.preguntaAjeno}>Este cliente es de {vendedor}. ¿Querés escribirle igual?</p>
    </ModalTesla>
  );
}
