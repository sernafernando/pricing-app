import ModalTesla from '../ModalTesla';
import { fechaHora } from './formato';
import styles from './WhatsappBandeja.module.css';

const SIN_HORA = 'Sí, sin hora registrada';
const TODAVIA_NO = 'Todavía no';

/**
 * "Info. del mensaje" (owner 23/12: "podemos traer si el cliente leyó el mensaje?"): when one of our messages was sent,
 * delivered and read. A tick whose time is not known (older messages) says so; no time is ever made up.
 */
export default function InfoMensaje({ mensaje, onCerrar }) {
  const ack = mensaje.ack ?? 0;
  const paso = (cuando, minimo) => (cuando ? fechaHora(cuando) : ack >= minimo ? SIN_HORA : TODAVIA_NO);
  const filas = [
    ['Enviado', fechaHora(mensaje.ts)],
    ['Entregado', paso(mensaje.delivered_at, 2)],
    ['Leído', paso(mensaje.read_at, 3)],
  ];
  return (
    <ModalTesla isOpen onClose={onCerrar} title="Info. del mensaje" size="xs">
      <dl className={styles.info}>
        {filas.map(([nombre, valor]) => (
          <div key={nombre} className={styles.infoFila}>
            <dt>{nombre}</dt>
            <dd>{valor}</dd>
          </div>
        ))}
      </dl>
      {ack === 2 && <p className={styles.infoNota}>Si el cliente tiene desactivada la confirmación de lectura, queda en Entregado.</p>}
    </ModalTesla>
  );
}
