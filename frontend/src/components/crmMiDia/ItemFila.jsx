import { Mail, MessageCircle, PhoneIncoming, PhoneOutgoing, Reply } from 'lucide-react';
import { CIERRES, CLASES, esCierre, hora, sinResponder } from './formato';
import styles from './MiDia.module.css';

const DIRECCION = { IN: 'Entrante', OUT: 'Saliente' };

/** What the item says about itself next to its contact: answered or not, and how fast for a chat. */
function Estado({ item }) {
  if (sinResponder(item)) return <span className={styles.alerta}>Sin responder</span>;
  const cierre = CIERRES.find((c) => c.tipo === item.tipo);
  if (cierre) return <span className={styles.apagado}>{cierre.label}</span>;
  if (!item.atendida && item.origen === 'llamada') return <span className={styles.apagado}>No atendida</span>;
  if (item.origen === 'whatsapp' && item.requiere_respuesta === false) return <span className={styles.apagado}>Iniciado por vos</span>;
  if (item.minutos_respuesta != null) return <span className={styles.apagado}>Respondió en {item.minutos_respuesta} min</span>;
  return null;
}

/**
 * One call or conversation of the day: its classes as toggle buttons (key 1..5) when it got an answer, the
 * closing marks "Contactado por mail" (key 9) and "Listo (no requiere respuesta)" (key 0) on an unanswered chat, shared
 * with the WhatsApp inbox (pressing the active one again is Deshacer), nothing on an unanswered call.
 */
export default function ItemFila({ item, actual, editable, guardando, onElegir, onMarcar }) {
  const Icono =
    item.origen === 'mail' ? Mail : item.origen === 'whatsapp' ? MessageCircle : item.direccion === 'OUT' ? PhoneOutgoing : PhoneIncoming;
  // "Contactado por mail" by itself (the customer got a mail after the chat) is not a mark to undo.
  const marcable = item.origen === 'whatsapp' && !item.cierre_automatico && (sinResponder(item) || esCierre(item.tipo));
  const etiqueta = item.origen === 'mail' ? 'Mail' : item.origen === 'whatsapp' ? 'WhatsApp' : `Llamada ${DIRECCION[item.direccion] ?? ''}`;
  const clases = [styles.fila, actual && styles.actual, item.pendiente && styles.pendiente, sinResponder(item) && styles.urgente];
  return (
    <li className={clases.filter(Boolean).join(' ')} aria-current={actual ? 'true' : undefined} onClick={onElegir}>
      <Icono size={16} className={styles.icono} aria-label={etiqueta} />
      <span className={styles.hora}>{hora(item.hora)}</span>
      <span className={styles.contacto}>{item.contacto || 'Sin nombre'}</span>
      <Estado item={item} />
      <span className={styles.clases}>
        {item.origen === 'mail' && (
          <a className={styles.clase} href={`/mail?mensaje=${item.id}`} onClick={(e) => e.stopPropagation()}>
            <Reply size={12} /> Responder
          </a>
        )}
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
        {marcable &&
          CIERRES.map((c) => (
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
      </span>
    </li>
  );
}
