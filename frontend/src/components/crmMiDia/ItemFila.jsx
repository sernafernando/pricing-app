import { MessageCircle, PhoneIncoming, PhoneOutgoing } from 'lucide-react';
import { CLASES, NO_CORRESPONDIA, hora, sinResponder } from './formato';
import styles from './MiDia.module.css';

const DIRECCION = { IN: 'Entrante', OUT: 'Saliente' };

/** What the item says about itself next to its contact: answered or not, and how fast for a chat. */
function Estado({ item }) {
  if (sinResponder(item)) return <span className={styles.alerta}>Sin responder</span>;
  if (item.tipo === NO_CORRESPONDIA) return <span className={styles.apagado}>No correspondía responder</span>;
  if (!item.atendida && item.origen === 'llamada') return <span className={styles.apagado}>No atendida</span>;
  if (item.origen === 'whatsapp' && item.requiere_respuesta === false) return <span className={styles.apagado}>Iniciado por vos</span>;
  if (item.minutos_respuesta != null) return <span className={styles.apagado}>Respondió en {item.minutos_respuesta} min</span>;
  return null;
}

/**
 * One call or conversation of the day: its classes as toggle buttons (key 1..5) when it got an answer, the
 * "no correspondía responder" mark (key 0) on an unanswered chat, nothing on an unanswered call.
 */
export default function ItemFila({ item, actual, editable, guardando, onElegir, onMarcar }) {
  const Icono = item.origen === 'whatsapp' ? MessageCircle : item.direccion === 'OUT' ? PhoneOutgoing : PhoneIncoming;
  const marcable = item.origen === 'whatsapp' && (sinResponder(item) || item.tipo === NO_CORRESPONDIA);
  const clases = [styles.fila, actual && styles.actual, item.pendiente && styles.pendiente, sinResponder(item) && styles.urgente];
  return (
    <li className={clases.filter(Boolean).join(' ')} aria-current={actual ? 'true' : undefined} onClick={onElegir}>
      <Icono size={16} className={styles.icono} aria-label={item.origen === 'whatsapp' ? 'WhatsApp' : `Llamada ${DIRECCION[item.direccion] ?? ''}`} />
      <span className={styles.hora}>{hora(item.hora)}</span>
      <span className={styles.contacto}>{item.contacto || 'Sin nombre'}</span>
      <Estado item={item} />
      <span className={styles.clases}>
        {item.clasificable &&
          CLASES.map((c) => (
            <button
              key={c.tipo}
              type="button"
              className={item.tipo === c.tipo ? styles.claseActiva : styles.clase}
              aria-pressed={item.tipo === c.tipo}
              disabled={!editable || guardando}
              onClick={() => onMarcar(item.tipo === c.tipo ? null : c.tipo)}
            >
              <kbd>{c.tecla}</kbd> {c.label}
            </button>
          ))}
        {marcable && (
          <button
            type="button"
            className={item.tipo === NO_CORRESPONDIA ? styles.claseActiva : styles.clase}
            aria-pressed={item.tipo === NO_CORRESPONDIA}
            disabled={!editable || guardando}
            onClick={() => onMarcar(item.tipo === NO_CORRESPONDIA ? null : NO_CORRESPONDIA)}
          >
            <kbd>0</kbd> No correspondía responder
          </button>
        )}
      </span>
    </li>
  );
}
